"""Worker jobs for the news path: poll EDGAR -> ingest -> evaluate signals. NO ENTRIES are made here.
Entering positions needs live quotes and market context (PENDING: Alpaca market-data adapter), so until that exists
`market` returns None and every positive candidate ends as rejected/no_market_data. That is deliberate and visible."""
from __future__ import annotations

from typing import Callable, Optional

from .clock import Clock
from .edgar import SOURCE_ID, EdgarSource
from .news import Ingestor, TickerMapper
from .news_store import NewsRepo
from .pipeline import SignalEngine
from .store import Store


def make_news_poll(store: Store, clock: Clock, source: EdgarSource) -> Callable[[], str]:
    repo = NewsRepo(store)
    repo.upsert_source(SOURCE_ID, "SEC EDGAR", "sec_filing")
    ingestor = Ingestor(store, clock, TickerMapper(source.assets()))

    def job() -> str:
        items = source.poll()
        res = ingestor.ingest(items)
        return "polled=%d accepted=%d rejected=%d duplicates=%d" % (len(items), res.get("accepted", 0), res.get("rejected", 0), res.get("duplicates", 0))
    return job


def make_signal_job(engine: SignalEngine) -> Callable[[], str]:
    def job() -> str:
        return "signals=%d" % len(engine.evaluate_pending())
    return job
