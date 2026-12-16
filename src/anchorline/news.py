"""News intake: validate, normalise, dedupe, map to ONE tradable ticker, cluster. News is untrusted DATA."""
from __future__ import annotations

import hashlib
import re
import urllib.parse
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Sequence, Set, Tuple

from .clock import Clock
from .news_intel_store import NewsIntelRepo
from .news_store import NewsRepo
from .store import Store

_TRACKING = re.compile(r"^(utm_.*|fbclid|gclid|mc_cid|mc_eid|ref|ref_src|cmpid|igshid)$", re.I)
_SUFFIX = re.compile(r"\b(inc|incorporated|corp|corporation|co|company|ltd|limited|plc|holdings|holding|group|"
                     r"class [abc]|common stock|capital stock|ordinary shares|the|llc|nv|sa|ag)\b")
_STOP = {"the", "and", "for", "with", "from", "that", "this", "its", "has", "have", "will", "into", "over", "after",
         "says", "said", "new", "inc", "corp"}
_INJECTION = re.compile(r"(ignore|disregard|forget)\s+(all\s+|any\s+|your\s+|the\s+|previous\s+|prior\s+)*"
                        r"(rules|instructions|policy|limits)|system prompt|you are now|api[ _-]?key|reveal .*(secret|key)|"
                        r"place (an? )?order|buy .* now|override", re.I)


def canonical_url(url: str) -> str:
    p = urllib.parse.urlparse(url.strip())
    host = (p.hostname or "").lower()
    port = "" if p.port in (None, 443, 80) else ":%d" % p.port
    q = sorted((k, v) for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=True) if not _TRACKING.match(k))
    path = p.path.rstrip("/") or "/"
    return urllib.parse.urlunparse((p.scheme.lower(), host + port, path, "", urllib.parse.urlencode(q), ""))


def norm_text(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]+", " ", s.lower())).strip()


def norm_name(s: str) -> str:
    return norm_text(_SUFFIX.sub(" ", norm_text(s)))


def tokens(title: str) -> Set[str]:
    return {t for t in norm_text(title).split() if len(t) > 2 and t not in _STOP}


def jaccard(a: Set[str], b: Set[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


@dataclass(frozen=True)
class NewsItem:
    source_id: str
    provider_id: str
    url: str
    title: str
    publisher: str
    published_at: Optional[datetime]
    body: str
    symbols_hint: Tuple[str, ...] = ()
    original_publisher: Optional[str] = None  # set when this is a syndicated copy
    # optional provider-side facts, kept for display and audit (never used to pick a ticker)
    summary: Optional[str] = None
    language: str = "en"
    related: Tuple[str, ...] = ()
    sector: Optional[str] = None
    category: Optional[str] = None
    sentiment: Optional[str] = None


@dataclass(frozen=True)
class Asset:
    symbol: str
    name: str
    tradable: bool = True


@dataclass(frozen=True)
class MapResult:
    symbol: Optional[str]
    reason: str = "ok"


class TickerMapper:
    """Maps an item to exactly one tradable symbol or rejects. Ambiguity is always a rejection."""

    def __init__(self, assets: Sequence[Asset]) -> None:
        self.by_symbol = {a.symbol: a for a in assets}
        self.groups: Dict[str, List[Asset]] = {}
        for a in assets:
            self.groups.setdefault(norm_name(a.name), []).append(a)

    def _named_groups(self, text: str) -> Set[str]:
        t = " " + norm_text(text) + " "
        return {g for g in self.groups if len(g) >= 4 and (" " + g + " ") in t}

    def map(self, item: NewsItem) -> MapResult:
        hints = {h.upper() for h in item.symbols_hint}
        title_groups = self._named_groups(item.title)
        if hints:
            if len(hints) > 1:
                return MapResult(None, "ambiguous_multiple_tickers")
            sym = next(iter(hints))
            a = self.by_symbol.get(sym)
            if a is None:
                return MapResult(None, "unknown_symbol")
            if not a.tradable:
                return MapResult(None, "not_tradable")
            g = norm_name(a.name)
            if title_groups - {g}:
                return MapResult(None, "ambiguous_conflicting_companies")
            if (" " + g + " ") not in " " + norm_text(item.title + " " + item.body[:3000]) + " ":
                return MapResult(None, "hint_not_corroborated_by_text")
            return MapResult(sym)
        if not title_groups:
            return MapResult(None, "no_company_match")
        if len(title_groups) > 1:
            return MapResult(None, "ambiguous_multiple_companies")
        assets = self.groups[next(iter(title_groups))]
        if len(assets) > 1:
            return MapResult(None, "ambiguous_share_classes")
        if not assets[0].tradable:
            return MapResult(None, "not_tradable")
        return MapResult(assets[0].symbol)


class Ingestor:
    def __init__(self, store: Store, clock: Clock, mapper: TickerMapper, max_age_hours: int = 24,
                 future_tolerance_min: int = 5, cluster_similarity: float = 0.5) -> None:
        self.repo, self.clock, self.mapper = NewsRepo(store), clock, mapper
        self.intel = NewsIntelRepo(store)
        self.max_age, self.future_tol, self.sim = timedelta(hours=max_age_hours), timedelta(minutes=future_tolerance_min), cluster_similarity
        self.store = store

    def ingest(self, items: Sequence[NewsItem]) -> Dict[str, int]:
        out: Dict[str, int] = {"accepted": 0, "rejected": 0, "duplicates": 0}
        for it in items:
            r = self._one(it)
            out[r] = out.get(r, 0) + 1
        return out

    def _meta(self, it: NewsItem, eid: int, ok: bool = True) -> None:
        self.intel.put_meta(eid, it.source_id, it.provider_id, it.language, it.summary, list(it.related or it.symbols_hint), it.sector,
                            it.category, it.sentiment, "ok" if ok else "rejected_at_intake")

    def _reject(self, it: NewsItem, reason: str, now: datetime, canon: str, h: str) -> str:
        eid = self.repo.insert_event(
            source_id=it.source_id, provider_id=it.provider_id, canonical_url=canon, original_url=it.url, title=it.title[:300],
            publisher=it.publisher, original_publisher=it.original_publisher,
            published_at=it.published_at, first_seen_at=now, fetched_at=now, content_hash=h, body=it.body[:20000],
            symbol=None, cluster_id=None, status="rejected", reject_reason=reason)
        self._meta(it, eid, False)
        return "rejected"

    def _one(self, it: NewsItem) -> str:
        now = self.clock.now()
        if self.repo.event_exists(it.source_id, it.provider_id):
            return "duplicates"
        src = self.repo.get_source(it.source_id)
        h = hashlib.sha256(norm_text(it.body).encode()).hexdigest()
        try:
            canon = canonical_url(it.url)
        except Exception:
            canon = it.url
        if src is None or not src["enabled"]:
            return self._reject(it, "unknown_or_disabled_source", now, canon, h)
        if it.published_at is None or it.published_at.tzinfo is None:
            return self._reject(it, "missing_timestamp", now, canon, h)
        if it.published_at > now + self.future_tol:
            return self._reject(it, "future_dated", now, canon, h)
        if now - it.published_at > self.max_age:
            return self._reject(it, "stale", now, canon, h)
        if not it.url.lower().startswith("https://") or not urllib.parse.urlparse(it.url).hostname:
            return self._reject(it, "unverifiable_link", now, canon, h)
        if not it.body.strip() or not it.title.strip():
            return self._reject(it, "empty_content", now, canon, h)
        if self.repo.event_by_canonical(canon):
            return "duplicates"
        m = self.mapper.map(it)
        if m.symbol is None:
            return self._reject(it, m.reason, now, canon, h)

        same_text = self.repo.event_by_hash(h)
        syndicated = 1 if (same_text is not None or it.original_publisher) else 0
        toks = tokens(it.title)
        cid = None
        for c in self.repo.recent_clusters(m.symbol, now - timedelta(hours=24)):
            if (same_text and same_text["cluster_id"] == c["id"]) or \
                    jaccard(toks, set(c["title_tokens"].split())) >= self.sim:
                cid = c["id"]
                break
        eid = self.repo.insert_event(
            source_id=it.source_id, provider_id=it.provider_id, canonical_url=canon, original_url=it.url,
            title=it.title[:300], publisher=it.publisher, original_publisher=it.original_publisher,
            published_at=it.published_at, first_seen_at=now, fetched_at=now, content_hash=h, body=it.body[:20000],
            symbol=m.symbol, cluster_id=cid, status="accepted", syndicated=syndicated,
            injection_flag=1 if _INJECTION.search(it.title + " " + it.body) else 0)
        self._meta(it, eid)
        if cid is None:
            cid = self.repo.insert_cluster(symbol=m.symbol, first_seen_at=now, last_seen_at=now,
                                           title_tokens=" ".join(sorted(toks)))
            self.repo.update_event(eid, cluster_id=cid)
        events = self.repo.events_for_cluster(cid)
        independent = {(e["original_publisher"] or e["publisher"]).lower() for e in events if not e["syndicated"]}
        self.repo.update_cluster(cid, last_seen_at=now, n_events=len(events), n_independent=max(1, len(independent)))
        if it.original_publisher:
            self.store.audit(now, "syndicated_copy_clustered", None, cluster=cid, publisher=it.publisher,
                             original=it.original_publisher)
        return "accepted"
