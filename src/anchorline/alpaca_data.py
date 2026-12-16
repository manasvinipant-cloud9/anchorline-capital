"""Alpaca market data (read-only) -> Quote / MarketContext, plus an asset tradability check.

Field names were VERIFIED against live responses on 15 Dec 2026 (snapshot: latestQuote ap/bp/t, latestTrade p,
prevDailyBar c/v/vw; assets: status, tradable, class). Known limits, stated plainly:
- feed=iex is a single exchange: quotes can be thinner/staler than the consolidated tape, and volume is IEX-only, so
  dollar_volume understates real liquidity (conservative for the liquidity gate). The risk engine still enforces quote
  age and spread limits, so a stale or wide quote means NO entry, never a guess.
- volume_ratio is left unknown (None); sector/market moves are not fetched.
Only GET requests to the allow-listed hosts; credentials come from Settings and are never logged.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Callable, Dict, Optional, Tuple

from . import calendar_xnys as cal
from .alpaca_paper import Transport, _dt, _urllib_transport
from .clock import Clock
from .config import Settings, assert_host_allowed
from .risk import Quote
from .scoring import MarketContext
from .store import Store

D = Decimal
DATA = "https://data.alpaca.markets"
PAPER = "https://paper-api.alpaca.markets"


class AlpacaMarketData:
    def __init__(self, settings: Settings, transport: Optional[Transport] = None, feed: str = "iex",
                 cache_s: float = 5.0, now: Callable[[], float] = time.monotonic, timeout: float = 10.0) -> None:
        self._h = {"APCA-API-KEY-ID": settings.alpaca_key_id or "", "APCA-API-SECRET-KEY": settings.alpaca_secret_key or "",
                   "Accept": "application/json", "User-Agent": "anchorline-pilot/0.1"}
        self._t, self.feed, self._ttl, self._now, self._timeout = transport or _urllib_transport, feed, cache_s, now, timeout
        self._cache: Dict[str, Tuple[float, Optional[dict]]] = {}

    def _get(self, url: str) -> Optional[dict]:
        assert_host_allowed(url)
        status, payload = self._t("GET", url, self._h, None, self._timeout)
        return payload if status == 200 and isinstance(payload, (dict, list)) else None

    def snapshot(self, symbol: str) -> Optional[dict]:
        t = self._now()
        hit = self._cache.get(symbol)
        if hit and t - hit[0] < self._ttl:
            return hit[1]
        try:
            snap = self._get("%s/v2/stocks/%s/snapshot?feed=%s" % (DATA, symbol.upper(), self.feed))
        except Exception:  # broker/network trouble => no quote => no entry
            snap = None
        self._cache[symbol] = (t, snap)
        return snap

    def quote(self, symbol: str) -> Optional[Quote]:
        s = self.snapshot(symbol)
        try:
            q = s["latestQuote"]
            bid, ask = D(str(q["bp"])), D(str(q["ap"]))
            if bid <= 0 or ask <= 0 or ask < bid:
                return None
            return Quote(bid, ask, _dt(q["t"]))
        except (TypeError, KeyError, ValueError, ArithmeticError):
            return None

    def context(self, symbol: str) -> Optional[MarketContext]:
        s = self.snapshot(symbol)
        try:
            px, prev = float(s["latestTrade"]["p"]), float(s["prevDailyBar"]["c"])
            bar = s["prevDailyBar"]
            dollar_vol = float(bar["v"]) * float(bar.get("vw") or prev)
            q = self.quote(symbol)
            spread = float((q.ask - q.bid) / ((q.ask + q.bid) / 2) * 100) if q else 100.0
            return MarketContext(price=px, prev_close=prev, volume_ratio=None, dollar_volume=dollar_vol, spread_pct=spread)
        except (TypeError, KeyError, ValueError, ArithmeticError):
            return None

    def asset_tradable(self, symbol: str) -> bool:
        try:
            a = self._get("%s/v2/assets/%s" % (PAPER, symbol.upper()))
        except Exception:
            return False
        return bool(isinstance(a, dict) and a.get("tradable") and a.get("status") == "active" and a.get("class") == "us_equity")


def tradable_universe(md: "AlpacaMarketData", exchanges: Tuple[str, ...] = ("NASDAQ", "NYSE")) -> list:
    """Active, tradable US equities on the given exchanges (one call). Used to map issuer names to tickers."""
    from .news import Asset
    try:
        rows = md._get("%s/v2/assets?status=active&asset_class=us_equity" % PAPER)
    except Exception:
        return []
    rows = rows if isinstance(rows, list) else []
    return [Asset(r["symbol"], r["name"], True) for r in rows if isinstance(r, dict) and r.get("tradable") and r.get("exchange") in exchanges and r.get("symbol") and r.get("name")]


def day_start_equity(store: Store, clock: Clock) -> Callable[[], Optional[Decimal]]:
    """First account snapshot taken today (New York day). None if none yet."""
    def f() -> Optional[Decimal]:
        start = datetime.combine(clock.now().astimezone(cal.NY).date(), datetime.min.time(), tzinfo=cal.NY)
        rows = store._q("SELECT equity FROM snapshot WHERE ts>=? ORDER BY id LIMIT 1", (start.astimezone(clock.now().tzinfo).isoformat(),))
        return D(rows[0]["equity"]) if rows else None
    return f
