"""Broker port: the only way the rest of the system talks to a broker."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import List, Optional


class BrokerError(RuntimeError):
    """Definite failure: the request did not take effect."""


class BrokerTimeout(BrokerError):
    """Ambiguous: the broker may or may not have acted. Reconcile by client order id."""


class DuplicateOrderError(BrokerError):
    """client_order_id already used."""


@dataclass(frozen=True)
class Account:
    equity: Decimal
    cash: Decimal
    buying_power: Decimal  # informational only; never used for sizing
    status: str = "ACTIVE"


@dataclass(frozen=True)
class Position:
    symbol: str
    qty: Decimal
    avg_entry_price: Decimal
    current_price: Decimal

    @property
    def market_value(self) -> Decimal:
        return self.qty * self.current_price


@dataclass(frozen=True)
class Order:
    client_order_id: str
    broker_order_id: str
    symbol: str
    side: str  # "buy" | "sell"
    qty: Decimal
    limit_price: Optional[Decimal]
    status: str  # new, accepted, partially_filled, filled, canceled, rejected, expired
    filled_qty: Decimal = Decimal("0")
    filled_avg_price: Optional[Decimal] = None

    @property
    def is_open(self) -> bool:
        return self.status in ("new", "accepted", "pending_new", "partially_filled")


@dataclass(frozen=True)
class Fill:
    execution_id: str
    broker_order_id: str
    symbol: str
    side: str
    qty: Decimal
    price: Decimal
    time: datetime


@dataclass(frozen=True)
class MarketClock:
    timestamp: datetime
    is_open: bool


class BrokerPort:
    def get_account(self) -> Account:
        raise NotImplementedError

    def get_positions(self) -> List[Position]:
        raise NotImplementedError

    def list_open_orders(self) -> List[Order]:
        raise NotImplementedError

    def get_order_by_client_id(self, client_order_id: str) -> Optional[Order]:
        raise NotImplementedError

    def submit_limit_order(
        self, client_order_id: str, symbol: str, side: str, qty: Decimal, limit_price: Decimal
    ) -> Order:
        raise NotImplementedError

    def cancel_order(self, broker_order_id: str) -> None:
        raise NotImplementedError

    def list_fills(self, since: Optional[datetime] = None) -> List[Fill]:
        raise NotImplementedError

    def get_clock(self) -> MarketClock:
        raise NotImplementedError
