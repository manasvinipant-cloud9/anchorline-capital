"""Worker jobs for the news path: poll sources -> ingest -> evaluate signals. Entries are a separate job (EntryEngine)."""
from __future__ import annotations

from decimal import Decimal
from typing import Callable, Dict, List, Optional, Sequence

from .clock import Clock
from .costs import CostLedger
from .news import Asset, Ingestor, TickerMapper
from .news_classify import CLASS_VERSION, classify
from .news_intel_store import NewsIntelRepo
from .news_providers import NewsProvider
from .news_store import NewsRepo
from .pipeline import SignalEngine
from .store import Store

SOURCES = {"sec_edgar": ("SEC EDGAR", "sec_filing"), "prnewswire": ("PR Newswire (issuer releases)", "issuer_ir")}


def make_news_poll(store: Store, clock: Clock, sources, assets: Optional[Sequence[Asset]] = None) -> Callable[[], str]:
    srcs: List = list(sources) if isinstance(sources, (list, tuple)) else [sources]
    repo = NewsRepo(store)
    for sid, (name, kind) in SOURCES.items():
        repo.upsert_source(sid, name, kind)
    universe: Dict[str, Asset] = {}
    for s in srcs:
        for a in (s.assets() if hasattr(s, "assets") else []):
            universe[a.symbol] = a
    for a in assets or []:
        universe.setdefault(a.symbol, a)
    ingestor = Ingestor(store, clock, TickerMapper(list(universe.values())))

    intel = NewsIntelRepo(store)
    kinds = {sid: k for sid, (_n, k) in SOURCES.items()}
    for s in srcs:
        if isinstance(s, NewsProvider):
            repo.upsert_source(s.source_id, s.display_name, s.kind)
            kinds[s.source_id] = s.kind

    def classify_new() -> int:
        n = 0
        for ev in intel.unclassified_events():
            meta = intel.meta(ev["id"]) or {}
            c = classify(ev["title"], (meta.get("summary") or ev.get("body") or ""), kinds.get(ev["source_id"], "other"), bool(ev["symbol"]))
            intel.put_class(ev["id"], c["category"], c["importance"], c["scope"], list(c["matched"]) + ([c["status"]] if c["status"] else []),
                            CLASS_VERSION, clock.now())
            n += 1
        return n

    def job() -> str:
        parts = []
        for s in srcs:
            now = clock.now()
            name = type(s).__name__
            try:
                items = s.poll()
            except Exception as e:  # one failing source must not stop the others
                store.audit(now, "news_source_failed", None, source=name, error=type(e).__name__)
                parts.append("%s=FAILED" % name)
                if isinstance(s, NewsProvider):
                    intel.add_run(now, s.source_id, "failed", error=type(e).__name__)
                continue
            if isinstance(s, NewsProvider) and s.run.status in ("disabled", "not_configured"):
                last = intel.last_run(s.source_id)
                if not last or last["status"] != s.run.status:  # no call was made; record only when the state changes
                    intel.add_run(now, s.source_id, s.run.status, error=s.run.error)
                parts.append("%s=%s" % (name, s.run.status.upper()))
                continue
            res = ingestor.ingest(items)
            if isinstance(s, NewsProvider):
                r = s.run
                intel.add_run(now, s.source_id, r.status, len(items), res.get("accepted", 0), res.get("rejected", 0),
                              res.get("duplicates", 0) + res.get("duplicate", 0), r.latency_ms, r.calls, r.error)
                if r.calls:  # usage is measured; the price of a call is NOT assumed, so cost stays 'unknown'
                    CostLedger(store, clock).record("news:" + s.source_id, "news_api", "unknown", None, Decimal(r.calls), "calls",
                                                    note="API calls counted; plan price not recorded (%s)" % s.cost_note,
                                                    ref="newscalls:%s:%s" % (s.source_id, now.isoformat()))
                if r.status != "ok":
                    store.audit(now, "news_source_failed", None, source=name, error=r.error or r.status)
            parts.append("%s polled=%d accepted=%d rejected=%d dup=%d" % (name, len(items), res.get("accepted", 0),
                                                                          res.get("rejected", 0), res.get("duplicates", 0)))
        classify_new()
        return "; ".join(parts)
    return job


def make_signal_job(engine: SignalEngine) -> Callable[[], str]:
    def job() -> str:
        return "signals=%d" % len(engine.evaluate_pending())
    return job
