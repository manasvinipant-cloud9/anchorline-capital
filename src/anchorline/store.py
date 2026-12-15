"""Persistence (stdlib sqlite3 for local dev). SQL is kept portable so Neon Postgres can replace it
at deploy time (PENDING: swap driver and placeholders). Audit rows are immutable via triggers."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional, Sequence

ACTIVE_STATES = ("entry_pending", "open", "exit_pending", "unknown")
TERMINAL_ORDER = ("filled", "canceled", "rejected", "expired", "failed")

SCHEMA = """
CREATE TABLE IF NOT EXISTS trade (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  symbol TEXT NOT NULL,
  state TEXT NOT NULL,
  event_ref TEXT NOT NULL CHECK (length(event_ref) > 0),
  entry_client_order_id TEXT NOT NULL UNIQUE,
  policy_version INTEGER NOT NULL,
  entry_session TEXT, deadline_session TEXT, entry_time TEXT,
  created_at TEXT NOT NULL, closed_at TEXT,
  realized_pnl TEXT, close_reason TEXT, exit_reason TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_trade_per_symbol
  ON trade(symbol) WHERE state IN ('entry_pending','open','exit_pending','unknown');
CREATE TABLE IF NOT EXISTS orders (
  client_order_id TEXT PRIMARY KEY,
  broker_order_id TEXT,
  trade_id INTEGER NOT NULL REFERENCES trade(id),
  purpose TEXT NOT NULL CHECK (purpose IN ('entry','exit')),
  symbol TEXT NOT NULL, side TEXT NOT NULL,
  qty TEXT NOT NULL, limit_price TEXT NOT NULL,
  status TEXT NOT NULL,
  filled_qty TEXT NOT NULL DEFAULT '0', filled_avg_price TEXT,
  stage INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS fill (
  execution_id TEXT PRIMARY KEY,
  broker_order_id TEXT NOT NULL, trade_id INTEGER NOT NULL,
  symbol TEXT NOT NULL, side TEXT NOT NULL,
  qty TEXT NOT NULL, price TEXT NOT NULL, time TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS quarantine (
  symbol TEXT PRIMARY KEY, qty TEXT NOT NULL, first_seen TEXT NOT NULL, note TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS incident (
  key TEXT PRIMARY KEY, kind TEXT NOT NULL, trade_id INTEGER, detail TEXT NOT NULL, ts TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_event (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL, kind TEXT NOT NULL, trade_id INTEGER, detail TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_event
  BEGIN SELECT RAISE(ABORT, 'audit rows are immutable'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_event
  BEGIN SELECT RAISE(ABORT, 'audit rows are immutable'); END;
"""


def _s(v: Any) -> Any:
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, datetime):
        return v.isoformat()
    if hasattr(v, "isoformat"):
        return v.isoformat()
    return v


class Store:
    def __init__(self, path: str = ":memory:") -> None:
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    # ---- helpers ----------------------------------------------------------
    def _q(self, sql: str, args: Sequence = ()) -> List[Dict[str, Any]]:
        return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def _x(self, sql: str, args: Sequence = ()) -> sqlite3.Cursor:
        cur = self.conn.execute(sql, args)
        self.conn.commit()
        return cur

    # ---- audit / incidents -------------------------------------------------
    def audit(self, ts: datetime, kind: str, trade_id: Optional[int] = None, **detail: Any) -> None:
        self._x("INSERT INTO audit_event(ts,kind,trade_id,detail) VALUES (?,?,?,?)",
                (_s(ts), kind, trade_id, json.dumps(detail, default=_s, sort_keys=True)))

    def audit_events(self, kind: Optional[str] = None) -> List[Dict[str, Any]]:
        rows = self._q("SELECT * FROM audit_event" + (" WHERE kind=?" if kind else "") + " ORDER BY id",
                       (kind,) if kind else ())
        for r in rows:
            r["detail"] = json.loads(r["detail"])
        return rows

    def incident_add(self, ts: datetime, key: str, kind: str, trade_id: Optional[int], **detail: Any) -> bool:
        """Idempotent by key. Returns True only the first time."""
        cur = self._x("INSERT OR IGNORE INTO incident(key,kind,trade_id,detail,ts) VALUES (?,?,?,?,?)",
                      (key, kind, trade_id, json.dumps(detail, default=_s, sort_keys=True), _s(ts)))
        return cur.rowcount == 1

    def incidents(self, kind: Optional[str] = None) -> List[Dict[str, Any]]:
        return self._q("SELECT * FROM incident" + (" WHERE kind=?" if kind else "") + " ORDER BY ts, key",
                       (kind,) if kind else ())

    # ---- trades --------------------------------------------------------------
    def insert_trade(self, **f: Any) -> int:
        cols = ",".join(f)
        cur = self._x("INSERT INTO trade(%s) VALUES (%s)" % (cols, ",".join("?" * len(f))),
                      [_s(v) for v in f.values()])
        return int(cur.lastrowid)

    def get_trade(self, trade_id: int) -> Dict[str, Any]:
        return self._q("SELECT * FROM trade WHERE id=?", (trade_id,))[0]

    def update_trade(self, trade_id: int, **f: Any) -> None:
        sets = ",".join("%s=?" % k for k in f)
        self._x("UPDATE trade SET %s WHERE id=?" % sets, [_s(v) for v in f.values()] + [trade_id])

    def trades_in_states(self, states: Iterable[str]) -> List[Dict[str, Any]]:
        st = list(states)
        return self._q("SELECT * FROM trade WHERE state IN (%s) ORDER BY id" % ",".join("?" * len(st)), st)

    def all_trades(self) -> List[Dict[str, Any]]:
        return self._q("SELECT * FROM trade ORDER BY id")

    def completed_count(self) -> int:
        return int(self._q("SELECT COUNT(*) AS n FROM trade WHERE state='closed'")[0]["n"])

    # ---- orders ---------------------------------------------------------------
    def insert_order(self, **f: Any) -> None:
        self._x("INSERT INTO orders(%s) VALUES (%s)" % (",".join(f), ",".join("?" * len(f))),
                [_s(v) for v in f.values()])

    def get_order(self, cid: str) -> Optional[Dict[str, Any]]:
        r = self._q("SELECT * FROM orders WHERE client_order_id=?", (cid,))
        return r[0] if r else None

    def order_by_broker_id(self, bid: str) -> Optional[Dict[str, Any]]:
        r = self._q("SELECT * FROM orders WHERE broker_order_id=?", (bid,))
        return r[0] if r else None

    def update_order(self, cid: str, **f: Any) -> None:
        sets = ",".join("%s=?" % k for k in f)
        self._x("UPDATE orders SET %s WHERE client_order_id=?" % sets, [_s(v) for v in f.values()] + [cid])

    def orders_for_trade(self, trade_id: int, purpose: Optional[str] = None) -> List[Dict[str, Any]]:
        sql, args = "SELECT * FROM orders WHERE trade_id=?", [trade_id]
        if purpose:
            sql, args = sql + " AND purpose=?", args + [purpose]
        return self._q(sql + " ORDER BY created_at, client_order_id", args)

    def nonterminal_orders(self) -> List[Dict[str, Any]]:
        t = list(TERMINAL_ORDER)
        return self._q("SELECT * FROM orders WHERE status NOT IN (%s) ORDER BY created_at" % ",".join("?" * len(t)), t)

    # ---- fills ----------------------------------------------------------------
    def insert_fill(self, f: Any, trade_id: int) -> bool:
        cur = self._x("INSERT OR IGNORE INTO fill VALUES (?,?,?,?,?,?,?,?)",
                      (f.execution_id, f.broker_order_id, trade_id, f.symbol, f.side, _s(f.qty), _s(f.price), _s(f.time)))
        return cur.rowcount == 1

    def fills_for_trade(self, trade_id: int) -> List[Dict[str, Any]]:
        return self._q("SELECT * FROM fill WHERE trade_id=? ORDER BY time, execution_id", (trade_id,))

    # ---- quarantine -------------------------------------------------------------
    def quarantine_add(self, ts: datetime, symbol: str, qty: Decimal, note: str) -> bool:
        cur = self._x("INSERT OR IGNORE INTO quarantine VALUES (?,?,?,?)", (symbol, _s(qty), _s(ts), note))
        return cur.rowcount == 1

    def quarantine_list(self) -> List[Dict[str, Any]]:
        return self._q("SELECT * FROM quarantine ORDER BY symbol")
