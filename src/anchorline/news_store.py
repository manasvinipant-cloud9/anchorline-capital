"""Schema and repository for news, clusters, signals (the written reason) and exit requests."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS source (
  id TEXT PRIMARY KEY, name TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('sec_filing','issuer_ir','official_macro','licensed_news','other')),
  enabled INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS news_event (
  id INTEGER PRIMARY KEY AUTOINCREMENT, source_id TEXT NOT NULL, provider_id TEXT NOT NULL,
  canonical_url TEXT NOT NULL, original_url TEXT NOT NULL, title TEXT NOT NULL, publisher TEXT NOT NULL,
  original_publisher TEXT, published_at TEXT, first_seen_at TEXT NOT NULL, fetched_at TEXT NOT NULL,
  content_hash TEXT NOT NULL, body TEXT NOT NULL, symbol TEXT, cluster_id INTEGER,
  status TEXT NOT NULL CHECK (status IN ('accepted','rejected')), reject_reason TEXT,
  syndicated INTEGER NOT NULL DEFAULT 0, injection_flag INTEGER NOT NULL DEFAULT 0,
  UNIQUE (source_id, provider_id)
);
CREATE INDEX IF NOT EXISTS ix_event_cluster ON news_event(cluster_id);
CREATE INDEX IF NOT EXISTS ix_event_hash ON news_event(content_hash);
CREATE TABLE IF NOT EXISTS event_cluster (
  id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT NOT NULL, first_seen_at TEXT NOT NULL, last_seen_at TEXT NOT NULL,
  title_tokens TEXT NOT NULL, n_events INTEGER NOT NULL DEFAULT 1, n_independent INTEGER NOT NULL DEFAULT 1,
  evaluated INTEGER NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS signal (
  id INTEGER PRIMARY KEY AUTOINCREMENT, cluster_id INTEGER NOT NULL UNIQUE, event_id INTEGER NOT NULL,
  symbol TEXT NOT NULL, event_type TEXT, direction TEXT, claim TEXT, evidence_excerpt TEXT, url TEXT NOT NULL,
  published_at TEXT, thesis TEXT, counter_thesis TEXT, horizon_days INTEGER, expiry_at TEXT,
  components TEXT, score TEXT, threshold TEXT, scoring_version TEXT, source_kind TEXT, source_multiplier TEXT,
  model TEXT, prompt_version TEXT, input_tokens INTEGER, output_tokens INTEGER,
  decision TEXT NOT NULL CHECK (decision IN ('candidate','rejected','entered','expired','skipped')),
  reject_reason TEXT, last_gate TEXT, url_probe TEXT, trade_id INTEGER, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS exit_request (
  trade_id INTEGER PRIMARY KEY, reason TEXT NOT NULL, signal_id INTEGER, created_at TEXT NOT NULL
);
"""


def _s(v: Any) -> Any:
    return v.isoformat() if hasattr(v, "isoformat") else (str(v) if v.__class__.__name__ == "Decimal" else v)


class NewsRepo:
    def __init__(self, store) -> None:
        self.s = store

    def _ins(self, table: str, **f: Any) -> int:
        cur = self.s._x("INSERT INTO %s(%s) VALUES (%s)" % (table, ",".join(f), ",".join("?" * len(f))),
                        [_s(v) for v in f.values()])
        return int(cur.lastrowid)

    def _upd(self, table: str, key: str, kv: Any, **f: Any) -> None:
        self.s._x("UPDATE %s SET %s WHERE %s=?" % (table, ",".join("%s=?" % k for k in f), key),
                  [_s(v) for v in f.values()] + [kv])

    # sources
    def upsert_source(self, sid: str, name: str, kind: str, enabled: bool = True) -> None:
        self.s._x("INSERT OR REPLACE INTO source VALUES (?,?,?,?)", (sid, name, kind, 1 if enabled else 0))

    def get_source(self, sid: str) -> Optional[Dict[str, Any]]:
        r = self.s._q("SELECT * FROM source WHERE id=?", (sid,))
        return r[0] if r else None

    # events
    def event_exists(self, source_id: str, provider_id: str) -> bool:
        return bool(self.s._q("SELECT 1 FROM news_event WHERE source_id=? AND provider_id=?", (source_id, provider_id)))

    def event_by_canonical(self, url: str) -> Optional[Dict[str, Any]]:
        r = self.s._q("SELECT * FROM news_event WHERE canonical_url=? AND status='accepted' ORDER BY id LIMIT 1", (url,))
        return r[0] if r else None

    def event_by_hash(self, h: str) -> Optional[Dict[str, Any]]:
        r = self.s._q("SELECT * FROM news_event WHERE content_hash=? AND status='accepted' ORDER BY id LIMIT 1", (h,))
        return r[0] if r else None

    def insert_event(self, **f: Any) -> int:
        return self._ins("news_event", **f)

    def update_event(self, eid: int, **f: Any) -> None:
        self._upd("news_event", "id", eid, **f)

    def get_event(self, eid: int) -> Dict[str, Any]:
        return self.s._q("SELECT * FROM news_event WHERE id=?", (eid,))[0]

    def events_for_cluster(self, cid: int) -> List[Dict[str, Any]]:
        return self.s._q("SELECT * FROM news_event WHERE cluster_id=? AND status='accepted' ORDER BY id", (cid,))

    def all_events(self) -> List[Dict[str, Any]]:
        return self.s._q("SELECT * FROM news_event ORDER BY id")

    # clusters
    def recent_clusters(self, symbol: str, since: datetime) -> List[Dict[str, Any]]:
        return [c for c in self.s._q("SELECT * FROM event_cluster WHERE symbol=? ORDER BY id", (symbol,))
                if datetime.fromisoformat(c["last_seen_at"]) >= since]

    def insert_cluster(self, **f: Any) -> int:
        return self._ins("event_cluster", **f)

    def update_cluster(self, cid: int, **f: Any) -> None:
        self._upd("event_cluster", "id", cid, **f)

    def get_cluster(self, cid: int) -> Dict[str, Any]:
        return self.s._q("SELECT * FROM event_cluster WHERE id=?", (cid,))[0]

    def unevaluated_clusters(self) -> List[Dict[str, Any]]:
        return self.s._q("SELECT * FROM event_cluster WHERE evaluated=0 ORDER BY id")

    def all_clusters(self) -> List[Dict[str, Any]]:
        return self.s._q("SELECT * FROM event_cluster ORDER BY id")

    # signals
    def insert_signal(self, **f: Any) -> int:
        return self._ins("signal", **f)

    def update_signal(self, sid: int, **f: Any) -> None:
        self._upd("signal", "id", sid, **f)

    def get_signal(self, sid: int) -> Dict[str, Any]:
        return self.s._q("SELECT * FROM signal WHERE id=?", (sid,))[0]

    def signals(self, decision: Optional[str] = None) -> List[Dict[str, Any]]:
        if decision:
            return self.s._q("SELECT * FROM signal WHERE decision=? ORDER BY id", (decision,))
        return self.s._q("SELECT * FROM signal ORDER BY id")

    def signal_for_trade(self, trade_id: int) -> Optional[Dict[str, Any]]:
        r = self.s._q("SELECT * FROM signal WHERE trade_id=?", (trade_id,))
        return r[0] if r else None

    # exit requests (thesis invalidation)
    def exit_request_add(self, ts: datetime, trade_id: int, reason: str, signal_id: Optional[int]) -> bool:
        cur = self.s._x("INSERT OR IGNORE INTO exit_request VALUES (?,?,?,?)", (trade_id, reason, signal_id, _s(ts)))
        return cur.rowcount == 1

    def exit_request(self, trade_id: int) -> Optional[Dict[str, Any]]:
        r = self.s._q("SELECT * FROM exit_request WHERE trade_id=?", (trade_id,))
        return r[0] if r else None

    # funnel
    def funnel(self, since: Optional[datetime]) -> Dict[str, Any]:
        def after(ts: str) -> bool:
            return since is None or datetime.fromisoformat(ts) > since
        ev = [e for e in self.all_events() if after(e["first_seen_at"])]
        sg = [x for x in self.signals() if after(x["created_at"])]
        rej: Dict[str, int] = {}
        for e in ev:
            if e["status"] == "rejected":
                rej[e["reject_reason"]] = rej.get(e["reject_reason"], 0) + 1
        srej: Dict[str, int] = {}
        for x in sg:
            if x["decision"] in ("rejected", "skipped", "expired"):
                key = (x["reject_reason"] or x["last_gate"] or x["decision"]).split(":")[0]
                srej[key] = srej.get(key, 0) + 1
        return {"ingested": len(ev), "accepted": sum(1 for e in ev if e["status"] == "accepted"),
                "intake_rejections": rej, "signals": len(sg),
                "candidates": sum(1 for x in sg if x["decision"] in ("candidate", "entered")),
                "entered": sum(1 for x in sg if x["decision"] == "entered"), "signal_rejections": srej}
