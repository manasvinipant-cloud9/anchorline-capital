"""Source-reliability learning from closed trades. Conservative, bounded, idempotent, fully logged.

Predeclared outcome metric (declared before any data): net return on deployed capital from actual fills.
  success = 1  if return >= +0.10%   (above slippage noise)
  success = 0  if return <= -0.10%
  success = 0.5 otherwise            (indistinguishable from noise: counts as half a success and half a failure)
A benchmark-adjusted metric needs market data the system does not have yet, so it is NOT used; every outcome is
flagged `benchmark: unavailable` and raw return is stored. Broad-market moves and execution problems are not proof a
source was wrong, so with five trading days these weights are weak evidence and the multiplier stays near neutral.

Attribution: the earliest original (non-syndicated) event's source is PRIMARY (weight 0.7); other independent sources
that reported the same event share 0.3 equally (if none, primary carries 1.0). Syndicated copies earn nothing.
Reliability = alpha/(alpha+beta), prior Beta(3,3). Multiplier is neutral (1.0) until 3 effective observations, then
maps reliability 0..1 to [0.7, 1.2] with 0.5 -> 1.0. No retroactive rescoring: a signal keeps the multiplier it used.
"""
from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from .clock import Clock
from .news_store import NewsRepo
from .phasec_store import PhaseCRepo
from .store import Store

D = Decimal
LEARNING_VERSION = "learn-v1"
PRIOR = D(3)
MIN_OBS = D(3)
NOISE_BAND_PCT = D("0.10")
PRIMARY_SHARE = D("0.7")


def multiplier(alpha: Decimal, beta: Decimal, n_obs: Decimal) -> Decimal:
    if n_obs < MIN_OBS:
        return D("1.0")
    rel = alpha / (alpha + beta)
    m = D("1.0") + (rel - D("0.5")) * (D("0.4") if rel >= D("0.5") else D("0.6"))
    return max(D("0.7"), min(D("1.2"), m))


def success_value(ret_pct: Decimal) -> Decimal:
    if ret_pct >= NOISE_BAND_PCT:
        return D(1)
    if ret_pct <= -NOISE_BAND_PCT:
        return D(0)
    return D("0.5")


class LearningUpdater:
    def __init__(self, store: Store, clock: Clock) -> None:
        self.store, self.clock = store, clock
        self.repo, self.news = PhaseCRepo(store), NewsRepo(store)

    def _state(self, source_id: str) -> Tuple[Decimal, Decimal, Decimal, int]:
        r = self.repo.get_stats(source_id)
        if r is None:
            return PRIOR, PRIOR, D(0), 0
        return D(r["alpha"]), D(r["beta"]), D(r["n_obs"]), int(r["n_trades"])

    def multiplier_for(self, source_id: str) -> float:
        a, b, n, _ = self._state(source_id)
        return float(multiplier(a, b, n))

    def attribution(self, signal: dict) -> List[Tuple[str, Decimal, str]]:
        events = self.news.events_for_cluster(signal["cluster_id"])
        originals = [e for e in events if not e["syndicated"]] or events
        if not originals:
            return []
        primary = min(originals, key=lambda e: (e["published_at"], e["id"]))
        others = sorted({e["source_id"] for e in originals if e["source_id"] != primary["source_id"]})
        if not others:
            return [(primary["source_id"], D(1), "primary")]
        out = [(primary["source_id"], PRIMARY_SHARE, "primary")]
        share = (D(1) - PRIMARY_SHARE) / D(len(others))
        return out + [(s, share, "corroborating") for s in others]

    def update_closed(self) -> List[int]:
        """Process every closed trade that has no outcome row yet. Safe to run repeatedly and after replays."""
        done: List[int] = []
        for t in self.store.all_trades():
            if t["state"] != "closed" or self.repo.outcome(t["id"]) is not None:
                continue
            if self._one(t):
                done.append(t["id"])
        return done

    def _one(self, t: dict) -> bool:
        now = self.clock.now()
        fills = self.store.fills_for_trade(t["id"])
        buys = [f for f in fills if f["side"] == "buy"]
        sells = [f for f in fills if f["side"] == "sell"]
        deployed = sum((D(f["qty"]) * D(f["price"]) for f in buys), D(0))
        proceeds = sum((D(f["qty"]) * D(f["price"]) for f in sells), D(0))
        sig = self.news.signal_for_trade(t["id"])
        base = dict(trade_id=t["id"], signal_id=sig["id"] if sig else None, benchmark="unavailable", created_at=now)
        excluded = None
        if not buys or not sells or deployed <= 0:
            excluded = "no_complete_fills"
        elif sig is None:
            excluded = "no_signal_recorded"
        elif self.store.incidents("deadline_breach") and any(i["trade_id"] == t["id"] for i in self.store.incidents("deadline_breach")):
            excluded = "execution_failure_deadline_breach"  # an execution problem is not evidence about the source
        if excluded:
            self.repo.insert_outcome(net_pnl=None, deployed=str(deployed), ret_pct=None, hold_hours=None, success=None,
                                     attribution="[]", excluded_reason=excluded, **base)
            self.store.audit(now, "learning_skipped", t["id"], reason=excluded)
            return True
        pnl = proceeds - deployed
        ret = pnl / deployed * 100
        succ = success_value(ret)
        hold = (datetime.fromisoformat(sells[-1]["time"]) - datetime.fromisoformat(buys[0]["time"])).total_seconds() / 3600
        attrib = self.attribution(sig)
        with self.store.tx():
            if not self.repo.insert_outcome(net_pnl=str(pnl), deployed=str(deployed), ret_pct="%.4f" % ret, hold_hours="%.2f" % hold,
                                            success=str(succ), attribution=json.dumps([(s, str(w), r) for s, w, r in attrib]),
                                            excluded_reason=None, **base):
                return False  # replay: exactly one learning update per closed lifecycle
            for src, w, role in attrib:
                a, b, n, nt = self._state(src)
                m0 = multiplier(a, b, n)
                a2, b2, n2 = a + w * succ, b + w * (D(1) - succ), n + w
                m1 = multiplier(a2, b2, n2)
                self.repo.put_stats(src, a2, b2, n2, nt + 1, LEARNING_VERSION, now)
                reason = ("%s source; return %.2f%% (%s); %s" % (
                    role, ret, "success" if succ == 1 else "failure" if succ == 0 else "noise band",
                    "multiplier held neutral until %s effective observations" % MIN_OBS if n2 < MIN_OBS else "multiplier active"))
                self.repo.add_history(source_id=src, trade_id=t["id"], ts=now, weight=str(w), role=role, before_alpha=str(a), before_beta=str(b),
                                      before_mult=str(m0), after_alpha=str(a2), after_beta=str(b2), after_mult=str(m1), n_obs=str(n2), reason=reason)
            self.store.audit(now, "learning_updated", t["id"], ret_pct="%.4f" % ret, sources=[s for s, _, _ in attrib])
        return True
