"""Observed price/volume around a news item's publication time. These are ASSOCIATIONS in time, never evidence of cause:
other news, the market and ordinary noise move prices too. Anything that cannot be measured is 'insufficient data', never zero.

Bars come from Alpaca's market-data API (read-only GET, same allow-listed host and keys as the quotes already used). The bars
endpoint shape (/v2/stocks/{symbol}/bars with t,o,h,l,c,v) is taken from Alpaca's public documentation and was NOT verified
against a live response in this session; the volume is IEX-only, so a volume ratio is a rough indicator, not total volume.
"""
from __future__ import annotations

import urllib.parse
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Callable, Dict, List, Optional, Sequence

from .alpaca_paper import Transport, _urllib_transport
from .clock import Clock
from .config import Settings, assert_host_allowed
from .news_intel_store import NewsIntelRepo
from .store import Store

D = Decimal
DATA = "https://data.alpaca.markets"
BENCH = "SPY"
MAX_GAP = timedelta(minutes=10)  # a reference price older than this is not "the price at the time of the news"


@dataclass(frozen=True)
class Bar:
    t: datetime
    o: Decimal
    h: Decimal
    l: Decimal
    c: Decimal
    v: int


@dataclass(frozen=True)
class Reaction:
    status: str                      # ok | pending | insufficient_data
    ref_price: Optional[Decimal] = None
    pre_pct: Optional[Decimal] = None        # move in the hour BEFORE the news (was it already moving?)
    after_15m_pct: Optional[Decimal] = None
    after_60m_pct: Optional[Decimal] = None
    volume_ratio: Optional[Decimal] = None   # IEX volume in the hour after / hour before
    bench_after_60m_pct: Optional[Decimal] = None
    excess_60m_pct: Optional[Decimal] = None
    reaction_minutes: Optional[int] = None   # first minute whose close moved >= 0.5% from the reference
    pattern: Optional[str] = None
    bars_used: int = 0
    note: str = ""


def parse_bars(payload: Any) -> Optional[List[Bar]]:
    """None = the response was unusable (do not conclude anything); [] = the API answered with no bars."""
    if not isinstance(payload, dict) or not isinstance(payload.get("bars", []), (list, type(None))):
        return None
    out: List[Bar] = []
    for r in payload.get("bars") or []:
        try:
            t = datetime.fromisoformat(str(r["t"]).replace("Z", "+00:00"))
            if t.tzinfo is None:
                continue
            out.append(Bar(t.astimezone(timezone.utc), D(str(r["o"])), D(str(r["h"])), D(str(r["l"])), D(str(r["c"])), int(r.get("v", 0))))
        except (KeyError, TypeError, ValueError, ArithmeticError):
            continue
    return sorted(out, key=lambda b: b.t)


def _pct(a: Decimal, b: Decimal) -> Optional[Decimal]:
    return None if a <= 0 else ((b / a - 1) * 100).quantize(D("0.01"))


def _close_at(bars: Sequence[Bar], when: datetime) -> Optional[Bar]:
    """Last bar that had OPENED strictly before `when`, if it is recent enough."""
    best = None
    for b in bars:
        if b.t < when:
            best = b
        else:
            break
    return best if best is not None and when - best.t <= MAX_GAP else None


def compute_reaction(news_at: datetime, bars: Sequence[Bar], bench: Optional[Sequence[Bar]], now: datetime) -> Reaction:
    ref = _close_at(bars, news_at)
    if ref is None:
        return Reaction("insufficient_data", note="no price bar within %d minutes before the news (market closed or thin trading)" % (MAX_GAP.seconds // 60))
    base = ref.c
    horizons = {}
    for m in (15, 60):
        end = news_at + timedelta(minutes=m)
        if now < end + timedelta(minutes=1):
            horizons[m] = "pending"
            continue
        b = _close_at(bars, end)
        horizons[m] = _pct(base, b.c) if b is not None and b.t >= news_at else None
    pre_bar = _close_at(bars, news_at - timedelta(minutes=60))
    pre = _pct(pre_bar.c, base) if pre_bar is not None else None
    vol_after = sum(b.v for b in bars if news_at <= b.t < news_at + timedelta(minutes=60))
    vol_before = sum(b.v for b in bars if news_at - timedelta(minutes=60) <= b.t < news_at)
    vr = (D(vol_after) / D(vol_before)).quantize(D("0.01")) if horizons[60] not in ("pending", None) and vol_before >= 1000 and vol_after > 0 else None
    bench_pct = excess = None
    a60 = horizons[60] if isinstance(horizons[60], Decimal) else None
    if a60 is not None and bench:
        bref, bend = _close_at(bench, news_at), _close_at(bench, news_at + timedelta(minutes=60))
        if bref is not None and bend is not None and bend.t >= news_at:
            bench_pct = _pct(bref.c, bend.c)
            excess = (a60 - bench_pct) if bench_pct is not None else None
    rt = None
    for b in bars:
        if b.t >= news_at and abs(_pct(base, b.c) or D(0)) >= D("0.5"):
            rt = max(0, int((b.t - news_at).total_seconds() // 60))
            break
    pattern = None
    if a60 is not None:
        if pre is not None and abs(pre) >= D(1) and abs(pre) >= abs(a60):
            pattern = "moved_before_news"       # possibly already priced in / news followed the move
        elif abs(a60) >= D(1):
            pattern = "moved_after_news"
        else:
            pattern = "no_notable_move"
    status = "pending" if horizons[60] == "pending" else ("ok" if a60 is not None else "insufficient_data")
    note = "" if status == "ok" else ("hour after the news is not complete yet" if status == "pending" else "no bar near 60 minutes after the news")
    return Reaction(status, base, pre, horizons[15] if isinstance(horizons[15], Decimal) else None, a60, vr, bench_pct, excess, rt, pattern,
                    len(bars), note)


class AlpacaBars:
    """Read-only minute bars. Returns None on any failure so the caller records nothing and tries again later."""

    def __init__(self, settings: Settings, transport: Optional[Transport] = None, feed: str = "iex", timeout: float = 10.0) -> None:
        self._h = {"APCA-API-KEY-ID": settings.alpaca_key_id or "", "APCA-API-SECRET-KEY": settings.alpaca_secret_key or "",
                   "Accept": "application/json", "User-Agent": "anchorline-pilot/0.2"}
        self._t, self.feed, self._timeout = transport or _urllib_transport, feed, timeout
        self.calls = 0

    def bars(self, symbol: str, start: datetime, end: datetime) -> Optional[List[Bar]]:
        q = {"timeframe": "1Min", "start": start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
             "end": end.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "limit": "1000", "feed": self.feed, "adjustment": "raw"}
        url = "%s/v2/stocks/%s/bars?%s" % (DATA, urllib.parse.quote(symbol.upper(), safe=""), urllib.parse.urlencode(q))
        try:
            assert_host_allowed(url)
            self.calls += 1
            status, payload = self._t("GET", url, self._h, None, self._timeout)
        except Exception:
            return None
        return parse_bars(payload) if status == 200 else None


def make_reaction_job(store: Store, clock: Clock, source: Any, per_run: int = 8) -> Callable[[], str]:
    """For accepted, ticker-mapped events: measure the move around publication. Pending rows are revisited; a failed fetch is retried."""
    intel = NewsIntelRepo(store)

    def job() -> str:
        done = pend = skipped = 0
        now = clock.now()
        for ev in intel.events_needing_reaction()[:per_run]:
            try:
                at = datetime.fromisoformat(ev["published_at"])
            except (TypeError, ValueError):
                continue
            if now < at + timedelta(minutes=2):
                continue
            window = (at - timedelta(minutes=75), min(now, at + timedelta(minutes=75)))
            bars = source.bars(ev["symbol"], *window)
            if bars is None:
                skipped += 1
                continue
            bench = source.bars(BENCH, *window) if bars else None
            r = compute_reaction(at, bars, bench, now)
            intel.put_reaction(ev["id"], ev["symbol"], r.status, now, ref_ts=at, ref_price=r.ref_price, pre_pct=r.pre_pct,
                               after_15m_pct=r.after_15m_pct, after_60m_pct=r.after_60m_pct, volume_ratio=r.volume_ratio,
                               bench_symbol=BENCH if r.bench_after_60m_pct is not None else None, bench_after_60m_pct=r.bench_after_60m_pct,
                               excess_60m_pct=r.excess_60m_pct, reaction_min=r.reaction_minutes, pattern=r.pattern, bars_used=r.bars_used, note=r.note)
            pend += r.status == "pending"
            done += r.status != "pending"
        return "reactions=%d pending=%d skipped=%d" % (done, pend, skipped)
    return job
