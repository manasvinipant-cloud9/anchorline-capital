"""Exit scheduler: deadline liquidation, escalation ladder, over-cap rebalances, stops.

Exits are never blocked by the circuit breaker, a paused policy or entries_enabled=false.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import ROUND_DOWN, Decimal
from typing import Callable, List, Optional, Tuple

from . import calendar_xnys as cal
from .broker import BrokerError
from .lifecycle import TradeManager, _dt
from .news_store import NewsRepo
from .pilot import PILOT_END
from .risk import Quote
from .store import TERMINAL_ORDER

D = Decimal
QuoteFn = Callable[[str], Optional[Quote]]


class ExitManager:
    def __init__(self, tm: TradeManager, ladder: Tuple[float, ...] = (0, 0.2, 0.5, 1.5),
                 interval_s: int = 120, final_window_min: int = 10) -> None:
        self.tm = tm
        self.ladder = ladder  # percent below bid for each escalation stage
        self.interval = timedelta(seconds=interval_s)
        self.final_window = timedelta(minutes=final_window_min)

    @property
    def store(self):
        return self.tm.store

    def effective_deadline(self, t: dict) -> date:
        stored = date.fromisoformat(t["deadline_session"])
        if not t["entry_session"]:
            return stored
        recomputed = cal.holding_deadline_session(date.fromisoformat(t["entry_session"]), self.tm.risk.policy.max_hold_days)
        return min(stored, recomputed)  # a shortened max hold applies to existing positions too

    def _reason(self, t: dict, pos, today: date, now: datetime) -> Optional[str]:
        dl = self.effective_deadline(t)
        if today > dl:
            return "deadline_overdue"
        if cal.is_session(today) and now >= cal.liquidation_start(today):
            if today == dl:
                return "deadline"
            if today == PILOT_END:
                return "pilot_end"
        if NewsRepo(self.store).exit_request(t["id"]):
            return "thesis_invalidated"
        p = self.tm.risk.policy
        if p.stop_loss_pct > 0 and pos.current_price <= pos.avg_entry_price * (1 - p.stop_loss_pct / 100):
            return "stop_loss"
        if p.take_profit_pct > 0 and pos.current_price >= pos.avg_entry_price * (1 + p.take_profit_pct / 100):
            return "take_profit"
        return None

    def run(self, quotes: QuoteFn) -> List[Tuple[int, str, str]]:
        """One exit cycle. Returns (trade_id, reason, outcome) per action considered."""
        tm = self.tm
        tm.reconcile()
        now = tm.clock.now()
        today = now.astimezone(cal.NY).date()
        positions = {p.symbol: p for p in tm.broker.get_positions()}
        results: List[Tuple[int, str, str]] = []
        handled = set()
        for t in self.store.trades_in_states(("open", "exit_pending")):
            pos = positions.get(t["symbol"])
            if pos is None or pos.qty <= 0:
                continue
            reason = self._reason(t, pos, today, now)
            if reason:
                self._breach_check(t, today, now)
                results.append((t["id"], reason, self._exit(t, reason, None, quotes)))
                handled.add(t["id"])
        account, open_orders = tm.broker.get_account(), tm.broker.list_open_orders()
        for ex in tm.risk.check_exposure(account, list(positions.values()), open_orders):
            t = next((x for x in self.store.trades_in_states(("open",)) if x["symbol"] == ex.symbol), None)
            if t is None:
                self.store.incident_add(now, "quarantined_over_cap:%s" % ex.symbol, "quarantined_over_cap", None,
                                        symbol=ex.symbol, exposure_pct=ex.exposure_pct)
            elif t["id"] not in handled:
                results.append((t["id"], "over_cap", self._exit(t, "over_cap", ex.qty, quotes)))
        return results

    def _breach_check(self, t: dict, today: date, now: datetime) -> None:
        dl = self.effective_deadline(t)
        missed = today > dl or (today == dl and cal.is_session(today) and now >= cal.session_close(today))
        if missed and self.store.incident_add(now, "deadline_missed:%d" % t["id"], "deadline_breach", t["id"],
                                              deadline=dl, detected=now):
            self.store.audit(now, "deadline_breach", t["id"], deadline=dl)

    def _exit(self, t: dict, reason: str, want_qty: Optional[Decimal], quotes: QuoteFn) -> str:
        tm, now = self.tm, self.tm.clock.now()
        today = now.astimezone(cal.NY).date()
        tid, sym = t["id"], t["symbol"]

        canceled_any = False
        for o in self.store.orders_for_trade(tid, "entry"):  # stop adding exposure first
            if o["status"] not in TERMINAL_ORDER and o["broker_order_id"]:
                try:
                    tm.broker.cancel_order(o["broker_order_id"])
                    canceled_any = True
                    self.store.audit(now, "entry_canceled_for_exit", tid, client_order_id=o["client_order_id"])
                except BrokerError as e:
                    self.store.audit(now, "cancel_failed", tid, error=str(e))
        if canceled_any:
            tm.reconcile()  # refresh local state and catch fills that raced with the cancel

        if not cal.is_market_open(now):
            if self.store.incident_add(now, "exit_deferred:%d:%s" % (tid, today), "exit_deferred", tid, reason=reason):
                self.store.audit(now, "exit_deferred_market_closed", tid, reason=reason)
            return "deferred"

        exits = self.store.orders_for_trade(tid, "exit")
        live = [o for o in exits if o["status"] not in TERMINAL_ORDER]
        if live:
            o = live[-1]
            if now - _dt(o["created_at"]) < self.interval:
                return "waiting"
            try:
                if o["broker_order_id"]:
                    tm.broker.cancel_order(o["broker_order_id"])
            except BrokerError as e:
                self.store.audit(now, "cancel_failed", tid, error=str(e))
                return "cancel_failed"
            tm.reconcile()  # capture any fill that raced with the cancel before sizing the next order

        positions = {p.symbol: p for p in tm.broker.get_positions()}
        pos = positions.get(sym)
        if pos is None or pos.qty <= 0:
            return "no_position"
        open_orders = tm.broker.list_open_orders()
        pending = sum((o.qty - o.filled_qty for o in open_orders if o.symbol == sym and o.side == "sell"), D(0))
        available = pos.qty - pending
        if available <= 0:
            return "waiting"
        qty = min(want_qty if want_qty else pos.qty, available)
        dec = tm.risk.evaluate_sell(sym, qty, list(positions.values()), open_orders)
        if not dec.approved:
            return "rejected:" + dec.reason

        open_at = cal.session_open(today)
        recent = [o for o in exits if _dt(o["created_at"]) >= open_at]
        stage = min(len(recent), len(self.ladder) - 1)
        if now >= cal.session_close(today) - self.final_window:
            stage = len(self.ladder) - 1
        q = quotes(sym)
        if q is not None and q.bid > 0:
            bid = q.bid
        else:
            bid = pos.current_price
            self.store.audit(now, "exit_quote_fallback", tid, price=bid)
        limit = max((bid * (1 - D(str(self.ladder[stage])) / 100)).quantize(D("0.01"), rounding=ROUND_DOWN), D("0.01"))

        tm.require_leader("plan an exit")
        cid = "t%d-x%d" % (tid, len(exits) + 1)
        full = qty == pos.qty and reason != "over_cap"
        self.store.insert_order(client_order_id=cid, trade_id=tid, purpose="exit", symbol=sym, side="sell",
                                qty=qty, limit_price=limit, status="intent", stage=stage, created_at=now)
        if full and t["state"] == "open":
            self.store.update_trade(tid, state="exit_pending", exit_reason=reason)
        elif not t["exit_reason"]:
            self.store.update_trade(tid, exit_reason=reason)
        self.store.audit(now, "exit_order_planned", tid, reason=reason, stage=stage, qty=qty, limit=limit)
        tm.submit_persisted(cid)
        return "submitted"
