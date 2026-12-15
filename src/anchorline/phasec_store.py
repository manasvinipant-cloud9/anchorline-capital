"""Schema + repositories for versioned policy, source learning and the cost ledger."""
from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional

from .policy import Policy

D = Decimal

SCHEMA = """
CREATE TABLE IF NOT EXISTS policy_version (
  version INTEGER PRIMARY KEY, effective_at TEXT NOT NULL, policy_json TEXT NOT NULL,
  message_id TEXT, content_hash TEXT, previous_version INTEGER, changes_json TEXT NOT NULL,
  sender_evidence TEXT NOT NULL, validation TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS policy_version_no_update BEFORE UPDATE ON policy_version
  BEGIN SELECT RAISE(ABORT, 'policy versions are immutable'); END;
CREATE TRIGGER IF NOT EXISTS policy_version_no_delete BEFORE DELETE ON policy_version
  BEGIN SELECT RAISE(ABORT, 'policy versions are immutable'); END;
CREATE TABLE IF NOT EXISTS source_stats (
  source_id TEXT PRIMARY KEY, alpha TEXT NOT NULL, beta TEXT NOT NULL, n_obs TEXT NOT NULL,
  n_trades INTEGER NOT NULL, version TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS learning_outcome (
  trade_id INTEGER PRIMARY KEY, signal_id INTEGER, net_pnl TEXT, deployed TEXT, ret_pct TEXT, hold_hours TEXT,
  success TEXT, benchmark TEXT NOT NULL, attribution TEXT NOT NULL, excluded_reason TEXT, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS source_weight_history (
  id INTEGER PRIMARY KEY AUTOINCREMENT, source_id TEXT NOT NULL, trade_id INTEGER NOT NULL, ts TEXT NOT NULL,
  weight TEXT NOT NULL, role TEXT NOT NULL, before_alpha TEXT NOT NULL, before_beta TEXT NOT NULL, before_mult TEXT NOT NULL,
  after_alpha TEXT NOT NULL, after_beta TEXT NOT NULL, after_mult TEXT NOT NULL, n_obs TEXT NOT NULL, reason TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cost_event (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, day TEXT NOT NULL, provider TEXT NOT NULL, category TEXT NOT NULL,
  units TEXT, unit TEXT, amount_usd TEXT, kind TEXT NOT NULL CHECK (kind IN ('measured','estimated','unknown')),
  price_version TEXT, note TEXT, ref TEXT UNIQUE,
  CHECK ((kind='unknown' AND amount_usd IS NULL) OR (kind<>'unknown' AND amount_usd IS NOT NULL))
);
"""

POLICY_FIELDS = ("paused", "target_position_pct", "max_position_pct", "cash_reserve_pct", "slippage_buffer_pct",
                 "max_hold_days", "max_quote_age_s", "max_spread_pct", "max_limit_over_ask_pct", "daily_loss_halt_pct",
                 "stop_loss_pct", "take_profit_pct", "blocked_symbols", "allowed_symbols")
DECIMAL_FIELDS = {"target_position_pct", "max_position_pct", "cash_reserve_pct", "slippage_buffer_pct", "max_spread_pct",
                  "max_limit_over_ask_pct", "daily_loss_halt_pct", "stop_loss_pct", "take_profit_pct"}
SET_FIELDS = {"blocked_symbols", "allowed_symbols"}


def policy_to_dict(p: Policy) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for f in POLICY_FIELDS:
        v = getattr(p, f)
        out[f] = sorted(v) if f in SET_FIELDS else (str(v) if f in DECIMAL_FIELDS else v)
    return out


def policy_from_dict(d: Dict[str, Any], version: int, entries_enabled: bool) -> Policy:
    """entries_enabled is an operator switch (environment), never part of an emailed policy."""
    kw: Dict[str, Any] = {}
    for f in POLICY_FIELDS:
        if f not in d:
            continue
        v = d[f]
        kw[f] = frozenset(v) if f in SET_FIELDS else (D(v) if f in DECIMAL_FIELDS else v)
    return Policy(version=version, entries_enabled=entries_enabled, **kw)


def _s(v: Any) -> Any:
    return v.isoformat() if hasattr(v, "isoformat") else (str(v) if isinstance(v, Decimal) else v)


class PhaseCRepo:
    def __init__(self, store) -> None:
        self.s = store

    # ---- policy versions ----
    def latest_version_number(self) -> int:
        r = self.s._q("SELECT MAX(version) AS v FROM policy_version")[0]["v"]
        return int(r or 0)

    def policy_versions(self) -> List[Dict[str, Any]]:
        return self.s._q("SELECT * FROM policy_version ORDER BY version")

    def active_policy_row(self, now: datetime) -> Optional[Dict[str, Any]]:
        rows = [r for r in self.policy_versions() if datetime.fromisoformat(r["effective_at"]) <= now]
        return rows[-1] if rows else None

    def insert_policy_version(self, **f: Any) -> None:
        self.s._x("INSERT INTO policy_version(%s) VALUES (%s)" % (",".join(f), ",".join("?" * len(f))), [_s(v) for v in f.values()])

    def version_for_message(self, message_id: str) -> Optional[Dict[str, Any]]:
        r = self.s._q("SELECT * FROM policy_version WHERE message_id=?", (message_id,))
        return r[0] if r else None

    # ---- learning ----
    def get_stats(self, source_id: str) -> Optional[Dict[str, Any]]:
        r = self.s._q("SELECT * FROM source_stats WHERE source_id=?", (source_id,))
        return r[0] if r else None

    def put_stats(self, source_id: str, alpha: Decimal, beta: Decimal, n_obs: Decimal, n_trades: int, version: str, now: datetime) -> None:
        self.s._x("INSERT OR REPLACE INTO source_stats VALUES (?,?,?,?,?,?,?)",
                  (source_id, str(alpha), str(beta), str(n_obs), n_trades, version, _s(now)))

    def all_stats(self) -> List[Dict[str, Any]]:
        return self.s._q("SELECT * FROM source_stats ORDER BY source_id")

    def outcome(self, trade_id: int) -> Optional[Dict[str, Any]]:
        r = self.s._q("SELECT * FROM learning_outcome WHERE trade_id=?", (trade_id,))
        return r[0] if r else None

    def insert_outcome(self, **f: Any) -> bool:
        cur = self.s._x("INSERT OR IGNORE INTO learning_outcome(%s) VALUES (%s)" % (",".join(f), ",".join("?" * len(f))),
                        [_s(v) for v in f.values()])
        return cur.rowcount == 1

    def add_history(self, **f: Any) -> None:
        self.s._x("INSERT INTO source_weight_history(%s) VALUES (%s)" % (",".join(f), ",".join("?" * len(f))), [_s(v) for v in f.values()])

    def history(self) -> List[Dict[str, Any]]:
        return self.s._q("SELECT * FROM source_weight_history ORDER BY id")

    # ---- costs ----
    def add_cost(self, **f: Any) -> bool:
        cur = self.s._x("INSERT OR IGNORE INTO cost_event(%s) VALUES (%s)" % (",".join(f), ",".join("?" * len(f))), [_s(v) for v in f.values()])
        return cur.rowcount == 1

    def costs(self) -> List[Dict[str, Any]]:
        return self.s._q("SELECT * FROM cost_event ORDER BY id")
