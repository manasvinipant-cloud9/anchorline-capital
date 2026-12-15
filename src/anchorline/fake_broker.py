"""In-memory broker with fault injection. Used by every test; never places real orders."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
from typing import Dict, List, Optional

from .broker import (
    Account,
    BrokerError,
    BrokerPort,
    BrokerTimeout,
    DuplicateOrderError,
    Fill,
    MarketClock,
    Order,
    Position,
)
from .clock import Clock, SystemClock

D = Decimal


class FakeBroker(BrokerPort):
    def __init__(self, cash: Decimal = D("100000"), clock: Optional[Clock] = None, margin: int = 4) -> None:
        self.cash = D(cash)
        self.clock = clock or SystemClock()
        self.margin = margin  # buying power = cash * margin, to prove sizing ignores it
        self.prices: Dict[str, Decimal] = {}
        self._qty: Dict[str, Decimal] = {}
        self._cost: Dict[str, Decimal] = {}
        self._orders: Dict[str, Order] = {}  # keyed by client_order_id
        self._fills: List[Fill] = []
        self._faults: Dict[str, str] = {}
        self._n = 0
        self.market_open = True
        self.calls: List[str] = []

    # ---- test controls -------------------------------------------------
    def set_price(self, symbol: str, price) -> None:
        self.prices[symbol] = D(price)

    def seed_position(self, symbol: str, qty, price) -> None:
        self._qty[symbol] = D(qty)
        self._cost[symbol] = D(qty) * D(price)
        self.prices[symbol] = D(price)
        self.cash -= D(qty) * D(price)

    def fail_next(self, method: str, kind: str) -> None:
        """kind: timeout_before | timeout_after | error"""
        assert kind in ("timeout_before", "timeout_after", "error")
        self._faults[method] = kind

    def fill_order(self, client_order_id: str, qty=None, price=None) -> Fill:
        o = self._orders[client_order_id]
        if not o.is_open:
            raise BrokerError("order not open")
        remaining = o.qty - o.filled_qty
        q = remaining if qty is None else min(D(qty), remaining)
        p = D(price) if price is not None else (o.limit_price or self.prices[o.symbol])
        sign = 1 if o.side == "buy" else -1
        self.cash -= sign * q * p
        if o.side == "buy":
            self._qty[o.symbol] = self._qty.get(o.symbol, D(0)) + q
            self._cost[o.symbol] = self._cost.get(o.symbol, D(0)) + q * p
        else:
            held = self._qty.get(o.symbol, D(0))
            if q > held:
                raise BrokerError("cannot sell more than held")
            avg = self._cost[o.symbol] / held
            self._qty[o.symbol] = held - q
            self._cost[o.symbol] -= avg * q
            if self._qty[o.symbol] == 0:
                del self._qty[o.symbol], self._cost[o.symbol]
        new_filled = o.filled_qty + q
        prev_val = (o.filled_avg_price or D(0)) * o.filled_qty
        avg_px = (prev_val + q * p) / new_filled
        self._orders[client_order_id] = replace(
            o,
            filled_qty=new_filled,
            filled_avg_price=avg_px,
            status="filled" if new_filled == o.qty else "partially_filled",
        )
        self._n += 1
        f = Fill("fill-%d" % self._n, o.broker_order_id, o.symbol, o.side, q, p, self.clock.now())
        self._fills.append(f)
        return f

    def match_marketable(self) -> List[Fill]:
        out = []
        for cid, o in list(self._orders.items()):
            px = self.prices.get(o.symbol)
            if not o.is_open or px is None or o.limit_price is None:
                continue
            if (o.side == "buy" and px <= o.limit_price) or (o.side == "sell" and px >= o.limit_price):
                out.append(self.fill_order(cid, price=px))
        return out

    # ---- fault plumbing ------------------------------------------------
    def _before(self, method: str) -> Optional[str]:
        self.calls.append(method)
        kind = self._faults.pop(method, None)
        if kind == "timeout_before":
            raise BrokerTimeout("%s timed out (request not delivered)" % method)
        if kind == "error":
            raise BrokerError("%s failed" % method)
        return kind

    # ---- BrokerPort ----------------------------------------------------
    def get_account(self) -> Account:
        self._before("get_account")
        equity = self.cash + sum((q * self.prices[s] for s, q in self._qty.items()), D(0))
        return Account(equity=equity, cash=self.cash, buying_power=self.cash * self.margin)

    def get_positions(self) -> List[Position]:
        self._before("get_positions")
        return [
            Position(s, q, self._cost[s] / q, self.prices[s]) for s, q in sorted(self._qty.items()) if q != 0
        ]

    def list_open_orders(self) -> List[Order]:
        self._before("list_open_orders")
        return [o for o in self._orders.values() if o.is_open]

    def get_order_by_client_id(self, client_order_id: str) -> Optional[Order]:
        self._before("get_order_by_client_id")
        return self._orders.get(client_order_id)

    def submit_limit_order(self, client_order_id, symbol, side, qty, limit_price) -> Order:
        kind = self._before("submit_limit_order")
        if client_order_id in self._orders:
            raise DuplicateOrderError(client_order_id)
        if side not in ("buy", "sell"):
            raise BrokerError("bad side")
        self._n += 1
        o = Order(client_order_id, "fake-%d" % self._n, symbol, side, D(qty), D(limit_price), "accepted")
        self._orders[client_order_id] = o
        if kind == "timeout_after":
            raise BrokerTimeout("submit_limit_order timed out after the broker accepted it")
        return o

    def cancel_order(self, broker_order_id: str) -> None:
        self._before("cancel_order")
        for cid, o in self._orders.items():
            if o.broker_order_id == broker_order_id:
                if o.is_open:
                    self._orders[cid] = replace(o, status="canceled")
                return
        raise BrokerError("unknown order")

    def list_fills(self, since: Optional[datetime] = None) -> List[Fill]:
        self._before("list_fills")
        return [f for f in self._fills if since is None or f.time >= since]

    def get_clock(self) -> MarketClock:
        self._before("get_clock")
        return MarketClock(self.clock.now().astimezone(timezone.utc), self.market_open)
