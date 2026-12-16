"""Worker jobs for the news path: poll sources -> ingest -> evaluate signals. Entries are a separate job (EntryEngine)."""
from __future__ import annotations

from typing import Callable, Dict, List, Optional, Sequence

from .clock import Clock
from .news import Asset, Ingestor, TickerMapper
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

    def job() -> str:
        parts = []
        for s in srcs:
            try:
                items = s.poll()
            except Exception as e:  # one failing source must not stop the others
                store.audit(clock.now(), "news_source_failed", None, source=type(s).__name__, error=type(e).__name__)
                parts.append("%s=FAILED" % type(s).__name__)
                continue
            res = ingestor.ingest(items)
            parts.append("%s polled=%d accepted=%d rejected=%d dup=%d" % (type(s).__name__, len(items), res.get("accepted", 0),
                                                                          res.get("rejected", 0), res.get("duplicates", 0)))
        return "; ".join(parts)
    return job


def make_signal_job(engine: SignalEngine) -> Callable[[], str]:
    def job() -> str:
        return "signals=%d" % len(engine.evaluate_pending())
    return job
