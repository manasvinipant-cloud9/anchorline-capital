"""Typed, validated trading policy. Email-driven versioning arrives in Phase C.

Immutable ceilings (cannot be exceeded by any policy): 10% per stock, 3-session hold.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import FrozenSet

from .pilot import HARD_CAP_PCT, IMMUTABLE_MAX_HOLD_SESSIONS

D = Decimal


class PolicyError(ValueError):
    pass


@dataclass(frozen=True)
class Policy:
    version: int = 1
    entries_enabled: bool = False  # stop-ship default
    paused: bool = False
    target_position_pct: Decimal = D("8")  # sizing target per stock
    max_position_pct: Decimal = D("10")  # cap; may be lowered, never above 10
    cash_reserve_pct: Decimal = D("5")  # cash that must remain after buys
    slippage_buffer_pct: Decimal = D("0.2")
    max_hold_days: int = IMMUTABLE_MAX_HOLD_SESSIONS
    max_quote_age_s: int = 30
    max_spread_pct: Decimal = D("0.5")
    max_limit_over_ask_pct: Decimal = D("0.5")
    daily_loss_halt_pct: Decimal = D("2")
    stop_loss_pct: Decimal = D("0")  # 0 = disabled
    take_profit_pct: Decimal = D("0")  # 0 = disabled
    blocked_symbols: FrozenSet[str] = field(default_factory=frozenset)
    allowed_symbols: FrozenSet[str] = field(default_factory=frozenset)  # empty = no restriction

    def __post_init__(self) -> None:
        if not (D(0) < self.max_position_pct <= D(HARD_CAP_PCT)):
            raise PolicyError("max_position_pct must be in (0, %d]" % HARD_CAP_PCT)
        if not (D(0) < self.target_position_pct <= self.max_position_pct):
            raise PolicyError("target_position_pct must be in (0, max_position_pct]")
        if not (D(1) <= self.cash_reserve_pct <= D(90)):
            raise PolicyError("cash_reserve_pct must be in [1, 90]")
        if not (1 <= self.max_hold_days <= IMMUTABLE_MAX_HOLD_SESSIONS):
            raise PolicyError("max_hold_days must be in [1, %d]" % IMMUTABLE_MAX_HOLD_SESSIONS)
        for name in ("slippage_buffer_pct", "max_spread_pct", "max_limit_over_ask_pct", "daily_loss_halt_pct",
                     "stop_loss_pct", "take_profit_pct"):
            if getattr(self, name) < 0:
                raise PolicyError("%s must be >= 0" % name)
