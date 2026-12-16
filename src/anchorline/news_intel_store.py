"""Schema and repository for the news-intelligence layer (additive tables only; existing tables are never altered).

- news_meta      provider-side facts about an article (summary, language, related tickers, sector, provider category/sentiment)
- provider_run   one row per poll of one provider: counts, latency, error class (never a message that could hold a secret)
- news_class     deterministic event classification with the phrases that triggered it (auditable, no model involved)
- event_reaction observed price/volume around an article's publication time (an association, never proof of cause)
- signal_evidence every article (primary and corroborating) behind a decision, for traceability
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Dict, List, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS news_meta (
  event_id INTEGER PRIMARY KEY, provider TEXT NOT NULL, provider_ref TEXT, language TEXT, summary TEXT,
  related_tickers TEXT, sector TEXT, provider_category TEXT, provider_sentiment TEXT, quality TEXT NOT NULL DEFAULT 'ok'
);
CREATE TABLE IF NOT EXISTS provider_run (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, source_id TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('ok','failed','not_configured','disabled','rate_limited')),
  polled INTEGER NOT NULL DEFAULT 0, accepted INTEGER NOT NULL DEFAULT 0, rejected INTEGER NOT NULL DEFAULT 0,
  duplicates INTEGER NOT NULL DEFAULT 0, latency_ms INTEGER, calls INTEGER NOT NULL DEFAULT 0, error TEXT
);
CREATE INDEX IF NOT EXISTS ix_provider_run_src ON provider_run(source_id, id);
CREATE TABLE IF NOT EXISTS news_class (
  event_id INTEGER PRIMARY KEY, category TEXT NOT NULL, importance TEXT NOT NULL, scope TEXT NOT NULL,
  matched TEXT NOT NULL, version TEXT NOT NULL, classified_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS event_reaction (
  event_id INTEGER PRIMARY KEY, symbol TEXT NOT NULL, status TEXT NOT NULL, ref_ts TEXT, ref_price TEXT,
  pre_pct TEXT, after_15m_pct TEXT, after_60m_pct TEXT, volume_ratio TEXT,
  bench_symbol TEXT, bench_after_60m_pct TEXT, excess_60m_pct TEXT, reaction_min INTEGER, pattern TEXT, bars_used INTEGER, note TEXT, computed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS signal_evidence (
  signal_id INTEGER NOT NULL, event_id INTEGER NOT NULL, role TEXT NOT NULL CHECK (role IN ('primary','corroborating','context')),
  PRIMARY KEY (signal_id, event_id)
);
"""


def _s(v: Any) -> Any:
    return v.isoformat() if hasattr(v, "isoformat") else (str(v) if v.__class__.__name__ == "Decimal" else v)


class NewsIntelRepo:
    def __init__(self, store) -> None:
        self.s = store

    def _ins(self, table: str, replace: bool = False, **f: Any) -> None:
        self.s._x("INSERT OR %s INTO %s(%s) VALUES (%s)" % ("REPLACE" if replace else "IGNORE", table, ",".join(f), ",".join("?" * len(f))),
                  [_s(v) for v in f.values()])

    # ---- meta -----------------------------------------------------------------------------
    def put_meta(self, event_id: int, provider: str, provider_ref: Optional[str], language: Optional[str], summary: Optional[str],
                 related: List[str], sector: Optional[str], category: Optional[str], sentiment: Optional[str], quality: str = "ok") -> None:
        self._ins("news_meta", True, event_id=event_id, provider=provider, provider_ref=provider_ref, language=language,
                  summary=(summary or None) and summary[:1200], related_tickers=json.dumps(sorted(set(related))), sector=sector,
                  provider_category=category, provider_sentiment=sentiment, quality=quality)

    def meta(self, event_id: int) -> Optional[Dict[str, Any]]:
        r = self.s._q("SELECT * FROM news_meta WHERE event_id=?", (event_id,))
        return r[0] if r else None

    def all_meta(self) -> Dict[int, Dict[str, Any]]:
        return {r["event_id"]: r for r in self.s._q("SELECT * FROM news_meta")}

    # ---- provider runs --------------------------------------------------------------------
    def add_run(self, ts: datetime, source_id: str, status: str, polled: int = 0, accepted: int = 0, rejected: int = 0,
                duplicates: int = 0, latency_ms: Optional[int] = None, calls: int = 0, error: Optional[str] = None) -> None:
        self._ins("provider_run", ts=ts, source_id=source_id, status=status, polled=polled, accepted=accepted, rejected=rejected,
                  duplicates=duplicates, latency_ms=latency_ms, calls=calls, error=(error or None) and error[:80])

    def last_run(self, source_id: str) -> Optional[Dict[str, Any]]:
        r = self.s._q("SELECT * FROM provider_run WHERE source_id=? ORDER BY id DESC LIMIT 1", (source_id,))
        return r[0] if r else None

    def runs(self) -> List[Dict[str, Any]]:
        return self.s._q("SELECT * FROM provider_run ORDER BY id")

    # ---- classification -------------------------------------------------------------------
    def put_class(self, event_id: int, category: str, importance: str, scope: str, matched: List[str], version: str, when: datetime) -> None:
        self._ins("news_class", True, event_id=event_id, category=category, importance=importance, scope=scope,
                  matched=json.dumps(matched), version=version, classified_at=when)

    def classes(self) -> Dict[int, Dict[str, Any]]:
        return {r["event_id"]: r for r in self.s._q("SELECT * FROM news_class")}

    def unclassified_events(self) -> List[Dict[str, Any]]:
        return self.s._q("SELECT e.* FROM news_event e LEFT JOIN news_class c ON c.event_id=e.id WHERE c.event_id IS NULL AND e.status='accepted' ORDER BY e.id")

    # ---- reactions ------------------------------------------------------------------------
    def put_reaction(self, event_id: int, symbol: str, status: str, when: datetime, **f: Any) -> None:
        self._ins("event_reaction", True, event_id=event_id, symbol=symbol, status=status, computed_at=when, **f)

    def reaction(self, event_id: int) -> Optional[Dict[str, Any]]:
        r = self.s._q("SELECT * FROM event_reaction WHERE event_id=?", (event_id,))
        return r[0] if r else None

    def reactions(self) -> Dict[int, Dict[str, Any]]:
        return {r["event_id"]: r for r in self.s._q("SELECT * FROM event_reaction")}

    def events_needing_reaction(self) -> List[Dict[str, Any]]:
        """Accepted events with a ticker and no final reaction row. 'pending' rows are re-tried as more bars become available."""
        return self.s._q("SELECT e.* FROM news_event e LEFT JOIN event_reaction r ON r.event_id=e.id WHERE e.status='accepted' AND e.symbol IS NOT NULL "
                         "AND (r.event_id IS NULL OR r.status='pending') ORDER BY e.id")

    # ---- decision evidence ----------------------------------------------------------------
    def add_evidence(self, signal_id: int, event_id: int, role: str) -> None:
        self._ins("signal_evidence", signal_id=signal_id, event_id=event_id, role=role)

    def evidence(self, signal_id: int) -> List[Dict[str, Any]]:
        return self.s._q("SELECT * FROM signal_evidence WHERE signal_id=? ORDER BY role='primary' DESC, event_id", (signal_id,))
