"""Trade/order lifecycle. Persist intent BEFORE any network call; broker fills are the truth.

Rules: deterministic client_order_id; on timeout look the order up by that id and NEVER resubmit;
one active trade per ticker; unknown broker positions are quarantined, never labelled news-driven.
"""
from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Callable, Dict, List, Optional

from . import calendar_xnys as cal
from .broker import BrokerError, BrokerPort, BrokerTimeout, DuplicateOrderError, Order
from .clock import Clock
from .risk import Decision, RiskEngine
from .store import ACTIVE_STATES, TERMINAL_ORDER, Store

D = Decimal
UNKNOWN_ORDER_GRACE = timedelta(seconds=120)


def _dt(s: str) -> datetime:
    return datetime.fromisoformat(s)


class NotLeaderError(RuntimeError):
    """Raised when a process without the worker lease tries to submit an order."""


class TradeManager:
    def __init__(self, broker: BrokerPort, store: Store, risk: RiskEngine, clock: Clock,
                 guard: Optional[Callable[[], bool]] = None) -> None:
        self.broker, self.store, self.risk, self.clock = broker, store, risk, clock
        self.guard = guard  # returns True only while this process holds the live lease

    def require_leader(self, what: str = "write") -> None:
        if self.guard is not None and not self.guard():
            raise NotLeaderError("worker lease not held; refusing to %s" % what)

    # ---- entry -------------------------------------------------------------
    def open_trade(self, decision: Decision, event_ref: str) -> int:
        self.require_leader("open a trade")  # a non-leader must not even persist an intent
        if not decision.approved or not decision.reservation_id:
            raise ValueError("decision is not an approved, reserved buy")
        if not event_ref or not event_ref.strip():
            raise ValueError("an entry requires an evidence reference (news event)")
        cid, now = decision.reservation_id, self.clock.now()
        session = now.astimezone(cal.NY).date()
        try:
            trade_id = self.store.insert_trade(
                symbol=decision.symbol, state="entry_pending", event_ref=event_ref,
                entry_client_order_id=cid, policy_version=self.risk.policy.version,
                entry_session=session, created_at=now,
                deadline_session=cal.holding_deadline_session(session, self.risk.policy.max_hold_days),
            )
        except sqlite3.IntegrityError:
            self.risk.release(cid)
            raise
        self.store.insert_order(
            client_order_id=cid, trade_id=trade_id, purpose="entry", symbol=decision.symbol, side="buy",
            qty=decision.qty, limit_price=decision.limit_price, status="intent", created_at=now)
        self.store.audit(now, "intent_persisted", trade_id, client_order_id=cid, event_ref=event_ref)
        self.submit_persisted(cid)
        return trade_id

    def submit_persisted(self, cid: str) -> Optional[Order]:
        """Submit an order whose intent row already exists. Timeout => look up, never resubmit."""
        row, now = self.store.get_order(cid), self.clock.now()
        self.require_leader("submit %s" % cid)
        o: Optional[Order] = None
        try:
            o = self.broker.submit_limit_order(cid, row["symbol"], row["side"], D(row["qty"]), D(row["limit_price"]))
        except DuplicateOrderError:
            o = self._lookup_safe(cid)
        except BrokerTimeout:
            self.store.update_order(cid, status="unknown")
            self.store.audit(now, "submit_timeout", row["trade_id"], client_order_id=cid)
            o = self._lookup_safe(cid)
        except BrokerError as e:
            self.store.update_order(cid, status="failed")
            self.store.audit(now, "submit_failed", row["trade_id"], client_order_id=cid, error=str(e))
            self._after_terminal(row, now)
            return None
        if o is not None:
            self._apply(cid, o)
        return o

    def _lookup_safe(self, cid: str) -> Optional[Order]:
        try:
            return self.broker.get_order_by_client_id(cid)
        except BrokerError:
            return None

    def _apply(self, cid: str, o: Order) -> None:
        self.store.update_order(cid, broker_order_id=o.broker_order_id, status=o.status,
                                filled_qty=o.filled_qty, filled_avg_price=o.filled_avg_price)

    def _after_terminal(self, row: dict, now: datetime) -> None:
        """An entry that never produced a fill is canceled; reservations are released."""
        self.risk.release(row["client_order_id"])
        if row["purpose"] == "entry" and not self.store.fills_for_trade(row["trade_id"]):
            t = self.store.get_trade(row["trade_id"])
            if t["state"] == "entry_pending":
                self.store.update_trade(row["trade_id"], state="canceled", closed_at=now, close_reason="entry_not_filled")

    # ---- reconcile (broker is the source of truth) ----------------------------
    def reconcile(self) -> Dict[str, list]:
        now = self.clock.now()
        out: Dict[str, list] = {"closed": [], "quarantined": [], "opened": []}
        open_orders = {o.client_order_id: o for o in self.broker.list_open_orders()}
        positions = {p.symbol: p for p in self.broker.get_positions()}

        terminal_rows = []  # handled after fills are recorded, so a filled entry is never mistaken for a cancel
        for row in self.store.nonterminal_orders():
            cid = row["client_order_id"]
            try:
                o = open_orders.get(cid) or self.broker.get_order_by_client_id(cid)
            except BrokerError as e:
                self.store.audit(now, "reconcile_lookup_failed", row["trade_id"], client_order_id=cid, error=str(e))
                continue
            if o is not None:
                self._apply(cid, o)
                if o.status in TERMINAL_ORDER:
                    terminal_rows.append(row)
            elif row["status"] in ("intent", "unknown") and now - _dt(row["created_at"]) > UNKNOWN_ORDER_GRACE:
                self.store.update_order(cid, status="failed")
                self.store.audit(now, "order_never_reached_broker", row["trade_id"], client_order_id=cid)
                terminal_rows.append(row)

        for f in self.broker.list_fills():
            row = self.store.order_by_broker_id(f.broker_order_id)
            if row and self.store.insert_fill(f, row["trade_id"]):
                self.store.audit(now, "fill_recorded", row["trade_id"], execution_id=f.execution_id,
                                 side=f.side, qty=f.qty, price=f.price)

        for row in terminal_rows:
            self._after_terminal(row, now)

        for t in self.store.trades_in_states(ACTIVE_STATES):
            self._update_trade(t, positions, now, out)

        for r in self.risk.reservations:  # visible or terminal at the broker => no longer a local reservation
            row = self.store.get_order(r.reservation_id)
            if row and row["status"] != "intent":
                self.risk.release(r.reservation_id)

        active_syms = {t["symbol"] for t in self.store.trades_in_states(ACTIVE_STATES)}
        for sym, p in positions.items():
            if p.qty != 0 and sym not in active_syms:
                if self.store.quarantine_add(now, sym, p.qty, "position with no active trade or evidence"):
                    self.store.audit(now, "position_quarantined", None, symbol=sym, qty=p.qty)
                    out["quarantined"].append(sym)
        return out

    def _update_trade(self, t: dict, positions: dict, now: datetime, out: dict) -> None:
        tid = t["id"]
        fills = self.store.fills_for_trade(tid)
        buys = [f for f in fills if f["side"] == "buy"]
        sells = [f for f in fills if f["side"] == "sell"]
        held = sum((D(f["qty"]) for f in buys), D(0)) - sum((D(f["qty"]) for f in sells), D(0))

        if t["state"] == "entry_pending" and buys:
            first = _dt(buys[0]["time"])
            session = first.astimezone(cal.NY).date()
            self.store.update_trade(
                tid, state="open", entry_time=first, entry_session=session,
                deadline_session=cal.holding_deadline_session(session, self.risk.policy.max_hold_days))
            self.store.audit(now, "entry_filled", tid, qty=held)
            out["opened"].append(tid)
            t = self.store.get_trade(tid)

        if t["state"] in ("open", "exit_pending"):
            if buys and held == 0 and sells:
                pnl = sum((D(f["qty"]) * D(f["price"]) for f in sells), D(0)) - sum(
                    (D(f["qty"]) * D(f["price"]) for f in buys), D(0))
                self.store.update_trade(tid, state="closed", closed_at=_dt(sells[-1]["time"]),
                                        realized_pnl=pnl, close_reason=t["exit_reason"] or "exit")
                self.store.audit(now, "trade_closed", tid, realized_pnl=pnl)
                out["closed"].append(tid)
                return
            bq = positions[t["symbol"]].qty if t["symbol"] in positions else D(0)
            if bq != held:
                if self.store.incident_add(now, "mismatch:%d:%s:%s" % (tid, held, bq), "qty_mismatch", tid,
                                           local=held, broker=bq):
                    self.store.audit(now, "qty_mismatch", tid, local=held, broker=bq)
