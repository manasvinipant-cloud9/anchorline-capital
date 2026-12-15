"""Deterministic risk engine. The LLM never reaches this; it only sees candidates.

Sizing uses actual cash, never margin buying power:
  budget = min(target*E - exposure, cap*E - exposure, (C - reserved - buffer) / (1 + slippage))
Reservations are taken under a lock so simultaneous candidates cannot overspend.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_CEILING, ROUND_DOWN, Decimal
from typing import Dict, List, Optional, Sequence

from .broker import Account, Order, Position
from .policy import Policy

D = Decimal
HUNDRED = D(100)


@dataclass(frozen=True)
class Quote:
    bid: Decimal
    ask: Decimal
    time: datetime


@dataclass(frozen=True)
class Decision:
    approved: bool
    reason: str  # "ok" or a rejection code
    symbol: str
    qty: Decimal = D(0)
    limit_price: Decimal = D(0)
    reservation_id: Optional[str] = None
    components: Dict[str, Decimal] = field(default_factory=dict)

    @property
    def notional(self) -> Decimal:
        return self.qty * self.limit_price


@dataclass(frozen=True)
class ExitRequest:
    symbol: str
    qty: Decimal
    reason: str
    exposure_pct: Decimal


@dataclass
class Reservation:
    reservation_id: str  # equals the client_order_id it will be submitted under
    symbol: str
    notional: Decimal


class CircuitBreaker:
    """Blocks NEW ENTRIES only. Exits and reconciliation stay available."""

    def __init__(self, max_consecutive_errors: int = 3) -> None:
        self.max_errors = max_consecutive_errors
        self._errors = 0
        self._tripped: Dict[str, bool] = {}

    def trip(self, reason: str) -> None:
        self._tripped[reason] = True

    def reset(self, reason: str) -> None:
        self._tripped.pop(reason, None)

    def record_error(self) -> None:
        self._errors += 1
        if self._errors >= self.max_errors:
            self.trip("repeated_errors")

    def record_success(self) -> None:
        self._errors = 0
        self.reset("repeated_errors")

    @property
    def blocked_reason(self) -> Optional[str]:
        return sorted(self._tripped)[0] if self._tripped else None


def _remaining(o: Order) -> Decimal:
    return o.qty - o.filled_qty


class RiskEngine:
    def __init__(self, policy: Policy, breaker: Optional[CircuitBreaker] = None) -> None:
        self.policy = policy
        self.breaker = breaker or CircuitBreaker()
        self._lock = threading.Lock()
        self._res: Dict[str, Reservation] = {}

    # ---- reservations ---------------------------------------------------
    @property
    def reservations(self) -> List[Reservation]:
        return list(self._res.values())

    def release(self, reservation_id: str) -> None:
        with self._lock:
            self._res.pop(reservation_id, None)

    def set_policy(self, policy: Policy) -> None:
        with self._lock:
            self.policy = policy

    def _unseen_reservations(self, open_orders: Sequence[Order], exclude: Optional[str] = None) -> List[Reservation]:
        """Reservations the broker does not show yet. Once an order is visible it is counted
        from the broker's open orders instead (broker is truth), so nothing is counted twice."""
        visible = {o.client_order_id for o in open_orders}
        return [r for r in self._res.values() if r.reservation_id not in visible and r.reservation_id != exclude]

    # ---- buys -----------------------------------------------------------
    def evaluate_buy(
        self,
        symbol: str,
        limit_price: Decimal,
        quote: Quote,
        account: Account,
        positions: Sequence[Position],
        open_orders: Sequence[Order],
        now: datetime,
        client_order_id: str,
        market_open: bool = True,
        day_start_equity: Optional[Decimal] = None,
        reserve: bool = True,
    ) -> Decision:
        with self._lock:
            return self._evaluate_buy(
                symbol, D(limit_price), quote, account, positions, open_orders, now,
                client_order_id, market_open, day_start_equity, reserve,
            )

    def _rej(self, symbol: str, reason: str, limit_price=D(0), comps=None) -> Decision:
        return Decision(False, reason, symbol, D(0), D(limit_price), None, comps or {})

    def _evaluate_buy(self, symbol, px, quote, account, positions, open_orders, now, cid,
                      market_open, day_start_equity, reserve) -> Decision:
        p = self.policy
        if not p.entries_enabled:
            return self._rej(symbol, "entries_disabled", px)
        if p.paused:
            return self._rej(symbol, "paused", px)
        if self.breaker.blocked_reason:
            return self._rej(symbol, "circuit_breaker:" + self.breaker.blocked_reason, px)
        if not market_open:
            return self._rej(symbol, "market_closed", px)
        if symbol in p.blocked_symbols or (p.allowed_symbols and symbol not in p.allowed_symbols):
            return self._rej(symbol, "symbol_not_allowed", px)
        if cid in self._res:
            return self._rej(symbol, "duplicate_client_order_id", px)
        if px <= 0 or quote.bid <= 0 or quote.ask <= 0 or quote.ask < quote.bid:
            return self._rej(symbol, "invalid_quote", px)
        age = (now - quote.time).total_seconds()
        if age < 0 or age > p.max_quote_age_s:
            return self._rej(symbol, "stale_or_future_quote", px)
        mid = (quote.ask + quote.bid) / 2
        if (quote.ask - quote.bid) / mid * HUNDRED > p.max_spread_pct:
            return self._rej(symbol, "spread_too_wide", px)
        if px > quote.ask * (1 + p.max_limit_over_ask_pct / HUNDRED):
            return self._rej(symbol, "limit_too_far_above_ask", px)

        E, C = account.equity, account.cash
        if E <= 0 or C <= 0:
            return self._rej(symbol, "no_cash_or_equity", px)
        if day_start_equity and day_start_equity > 0:
            if (day_start_equity - E) / day_start_equity * HUNDRED >= p.daily_loss_halt_pct:
                return self._rej(symbol, "daily_loss_halt", px)

        held = any(pos.symbol == symbol and pos.qty != 0 for pos in positions)
        pending_sym = any(o.symbol == symbol and o.side == "buy" for o in open_orders)
        unseen = self._unseen_reservations(open_orders)
        if held or pending_sym or any(r.symbol == symbol for r in unseen):
            return self._rej(symbol, "already_held_or_pending", px)  # one lifecycle per ticker, no adds

        pending_total = sum((_remaining(o) * (o.limit_price or px) for o in open_orders if o.side == "buy"), D(0))
        reserved_total = pending_total + sum((r.notional for r in unseen), D(0))
        exposure = D(0)  # symbol not held and nothing pending, so new exposure starts at zero

        buffer = E * p.cash_reserve_pct / HUNDRED
        b_target = E * p.target_position_pct / HUNDRED - exposure
        b_cap = E * p.max_position_pct / HUNDRED - exposure
        b_cash = (C - reserved_total - buffer) / (1 + p.slippage_buffer_pct / HUNDRED)
        comps = {"equity": E, "cash": C, "reserved": reserved_total, "buffer": buffer,
                 "budget_target": b_target, "budget_cap": b_cap, "budget_cash": b_cash}

        budget = min(b_target, b_cap, b_cash)
        if budget <= 0:
            reason = "insufficient_cash" if b_cash <= 0 else ("position_cap" if b_cap <= 0 else "target_weight")
            return self._rej(symbol, reason, px, comps)
        qty = (budget / px).to_integral_value(rounding=ROUND_DOWN)
        if qty < 1:
            return self._rej(symbol, "below_one_share", px, comps)

        rid = None
        if reserve:
            self._res[cid] = Reservation(cid, symbol, qty * px)
            rid = cid
        return Decision(True, "ok", symbol, qty, px, rid, comps)

    def evaluate_with_existing_exposure(
        self, symbol: str, limit_price: Decimal, account: Account, positions: Sequence[Position],
        open_orders: Sequence[Order],
    ) -> Decimal:
        """Largest additional notional that keeps `symbol` within the cap. Used to prove that
        additions to an existing position are never allowed to breach 10%."""
        E = account.equity
        held = sum((pos.market_value for pos in positions if pos.symbol == symbol), D(0))
        pend = sum((_remaining(o) * (o.limit_price or limit_price) for o in open_orders
                    if o.symbol == symbol and o.side == "buy"), D(0))
        return max(D(0), E * self.policy.max_position_pct / HUNDRED - held - pend)

    def recheck_before_submit(self, decision: Decision, quote: Quote, account: Account,
                              positions: Sequence[Position], open_orders: Sequence[Order],
                              now: datetime, market_open: bool = True) -> Decision:
        """Re-run every gate immediately before the network call. Releases the reservation if it fails."""
        if not decision.approved or not decision.reservation_id:
            return decision
        rid = decision.reservation_id
        with self._lock:
            self._res.pop(rid, None)  # evaluate afresh without counting itself
            fresh = self._evaluate_buy(decision.symbol, decision.limit_price, quote, account, positions,
                                       open_orders, now, rid, market_open, None, True)
            if fresh.approved and fresh.qty >= decision.qty:
                self._res[rid] = Reservation(rid, decision.symbol, decision.qty * decision.limit_price)
                return Decision(True, "ok", decision.symbol, decision.qty, decision.limit_price, rid, fresh.components)
            self._res.pop(rid, None)
            return self._rej(decision.symbol, fresh.reason if not fresh.approved else "size_shrunk",
                             decision.limit_price, fresh.components)

    # ---- sells / exposure -----------------------------------------------
    def evaluate_sell(self, symbol: str, qty: Decimal, positions: Sequence[Position],
                      open_orders: Sequence[Order]) -> Decision:
        held = sum((pos.qty for pos in positions if pos.symbol == symbol), D(0))
        pending = sum((_remaining(o) for o in open_orders if o.symbol == symbol and o.side == "sell"), D(0))
        available = held - pending
        if qty <= 0:
            return self._rej(symbol, "bad_quantity")
        if qty > available:
            return self._rej(symbol, "exceeds_available_quantity", comps={"available": available})
        return Decision(True, "ok", symbol, D(qty))

    def check_exposure(self, account: Account, positions: Sequence[Position],
                       open_orders: Sequence[Order]) -> List[ExitRequest]:
        """Corrective exits for positions above the cap (price drift or a lowered cap).
        Exits are never blocked by the circuit breaker."""
        E, out = account.equity, []
        if E <= 0:
            return out
        cap_value = E * self.policy.max_position_pct / HUNDRED
        for pos in positions:
            if pos.qty <= 0 or pos.current_price <= 0:
                continue
            value = pos.market_value
            if value <= cap_value:
                continue
            pending = sum((_remaining(o) for o in open_orders if o.symbol == pos.symbol and o.side == "sell"), D(0))
            need = ((value - cap_value) / pos.current_price).to_integral_value(rounding=ROUND_CEILING)
            qty = min(need, pos.qty) - pending
            if qty > 0:
                out.append(ExitRequest(pos.symbol, qty, "over_cap", value / E * HUNDRED))
        return out
