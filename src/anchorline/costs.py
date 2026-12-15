"""Cost ledger. Every cost is MEASURED (provider-reported usage x a published price), ESTIMATED (a documented method),
or UNKNOWN (no amount). Unknown is never shown as zero and no bill is invented. Free tiers count as $0 only when the
operator has recorded that the free tier was verified."""
from __future__ import annotations

import calendar
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional

from . import calendar_xnys as cal
from .clock import Clock
from .phasec_store import PhaseCRepo
from .store import Store

D = Decimal


class PriceTable:
    """USD per million tokens, with a version label. Empty/missing => cost is UNKNOWN (tokens are still recorded)."""

    def __init__(self, version: str = "unset", in_per_mtok: Optional[Decimal] = None, out_per_mtok: Optional[Decimal] = None) -> None:
        self.version, self.i, self.o = version, in_per_mtok, out_per_mtok

    @classmethod
    def from_env(cls, env: Dict[str, str]) -> "PriceTable":
        def d(k: str) -> Optional[Decimal]:
            try:
                return D(env[k]) if env.get(k) else None
            except Exception:
                return None
        return cls(env.get("LLM_PRICE_VERSION", "unset"), d("LLM_PRICE_IN_PER_MTOK"), d("LLM_PRICE_OUT_PER_MTOK"))


class CostLedger:
    def __init__(self, store: Store, clock: Clock) -> None:
        self.store, self.clock = store, clock
        self.repo = PhaseCRepo(store)

    def _day(self, ts: datetime) -> str:
        return ts.astimezone(cal.NY).date().isoformat()

    def record(self, provider: str, category: str, kind: str, amount_usd: Optional[Decimal] = None, units: Optional[Decimal] = None,
               unit: Optional[str] = None, price_version: Optional[str] = None, note: str = "", ref: Optional[str] = None,
               when: Optional[datetime] = None) -> bool:
        if kind == "unknown":
            amount_usd = None
        elif amount_usd is None:
            raise ValueError("a measured/estimated cost needs an amount; use kind='unknown' otherwise")
        ts = when or self.clock.now()
        return self.repo.add_cost(ts=ts, day=self._day(ts), provider=provider, category=category, units=None if units is None else str(units),
                                  unit=unit, amount_usd=None if amount_usd is None else str(amount_usd), kind=kind, price_version=price_version,
                                  note=note, ref=ref)

    def record_llm(self, model: str, in_tok: Optional[int], out_tok: Optional[int], prices: PriceTable, ref: Optional[str] = None) -> bool:
        if in_tok is None or out_tok is None:
            return self.record("llm:" + model, "llm", "unknown", note="provider returned no token usage", ref=ref)
        if prices.i is None or prices.o is None:
            return self.record("llm:" + model, "llm", "unknown", units=D(in_tok + out_tok), unit="tokens", price_version=prices.version,
                               note="tokens recorded (%d in, %d out) but no price configured" % (in_tok, out_tok), ref=ref)
        amt = (D(in_tok) * prices.i + D(out_tok) * prices.o) / D(1_000_000)
        return self.record("llm:" + model, "llm", "measured", amt, D(in_tok + out_tok), "tokens", prices.version,
                           "%d in + %d out tokens at published price" % (in_tok, out_tok), ref)

    def record_hosting_day(self, day: date, provider: str, monthly_usd: Optional[Decimal], free_tier_verified: bool = False) -> bool:
        """Documented method: monthly price / calendar days in that month, booked as ESTIMATED. Unknown unless the price is given
        or the free tier is explicitly verified."""
        ref = "hosting:%s:%s" % (provider, day.isoformat())
        when = datetime.combine(day, datetime.min.time()).replace(tzinfo=cal.NY)
        if monthly_usd is not None:
            amt = monthly_usd / D(calendar.monthrange(day.year, day.month)[1])
            return self.record(provider, "hosting", "estimated", amt.quantize(D("0.0001")), D(1), "day", "monthly/days-in-month", "allocated evenly by calendar day", ref, when)
        if free_tier_verified:
            return self.record(provider, "hosting", "measured", D(0), D(1), "day", "free-tier-verified", "operator verified the free tier", ref, when)
        return self.record(provider, "hosting", "unknown", note="price not recorded", ref=ref, when=when)

    def daily(self, days: List[date]) -> List[Dict[str, Any]]:
        return daily_costs(self.store, days)


def daily_costs(store: Store, days: List[date]) -> List[Dict[str, Any]]:
    rows = PhaseCRepo(store).costs()
    out = []
    for d in days:
        ev = [r for r in rows if r["day"] == d.isoformat()]
        meas = sum((D(r["amount_usd"]) for r in ev if r["kind"] == "measured"), D(0))
        est = sum((D(r["amount_usd"]) for r in ev if r["kind"] == "estimated"), D(0))
        unk = sum(1 for r in ev if r["kind"] == "unknown")
        out.append({"day": d, "measured": meas, "estimated": est, "unknown_items": unk, "events": len(ev),
                    "status": "no_events" if not ev else ("partial" if unk else "complete")})
    return out



def describe_day(r: Dict[str, Any]) -> str:
    """Plain text, never implies zero when anything is unknown."""
    if r["status"] == "no_events":
        return "UNKNOWN (no cost events recorded for this day)"
    base = "$%s measured + $%s estimated" % (r["measured"].quantize(D("0.0001")), r["estimated"].quantize(D("0.0001")))
    return base + (" + %d item(s) UNKNOWN (total is a lower bound)" % r["unknown_items"] if r["unknown_items"] else "")
