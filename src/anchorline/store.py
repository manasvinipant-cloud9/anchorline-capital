"""Persistence (stdlib sqlite3 for local dev). SQL is kept portable so Neon Postgres can replace it
at deploy time (PENDING: swap driver and placeholders). Audit rows are immutable via triggers."""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional, Sequence

from .news_intel_store import SCHEMA as NEWS_INTEL_SCHEMA
from .news_store import SCHEMA as NEWS_SCHEMA
from .phasec_store import SCHEMA as PHASEC_SCHEMA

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
CREATE TABLE IF NOT EXISTS lease (
  name TEXT PRIMARY KEY, holder TEXT NOT NULL, epoch INTEGER NOT NULL,
  expires_at TEXT NOT NULL, heartbeat_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS job_state (
  job TEXT NOT NULL, key TEXT NOT NULL, status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
  next_attempt_at TEXT, last_result TEXT, updated_at TEXT NOT NULL, PRIMARY KEY (job, key)
);
CREATE TABLE IF NOT EXISTS snapshot (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL,
  equity TEXT NOT NULL, cash TEXT NOT NULL, buying_power TEXT NOT NULL, positions TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS outbox (
  id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT NOT NULL UNIQUE, kind TEXT NOT NULL,
  recipient TEXT NOT NULL, subject TEXT NOT NULL, body_text TEXT NOT NULL, body_html TEXT,
  message_id TEXT NOT NULL UNIQUE, status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
  next_attempt_at TEXT, receipt TEXT, last_error TEXT, created_at TEXT NOT NULL, sent_at TEXT
);
CREATE TABLE IF NOT EXISTS inbound_email (
  message_id TEXT PRIMARY KEY, uid INTEGER, from_addr TEXT, from_display TEXT, subject TEXT,
  received_at TEXT NOT NULL, auth_status TEXT NOT NULL, auth_detail TEXT NOT NULL,
  classification TEXT NOT NULL, status TEXT NOT NULL, flags TEXT NOT NULL,
  body_hash TEXT NOT NULL, excerpt TEXT NOT NULL, attachments INTEGER NOT NULL DEFAULT 0,
  body TEXT, detail TEXT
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


class _Tx:
    def __init__(self, store: "Store") -> None:
        self.s = store

    def __enter__(self):
        self.s._lock.acquire()
        self.s.conn.execute("BEGIN IMMEDIATE")
        return self

    def __exit__(self, et, ev, tb):
        try:
            self.s.conn.execute("COMMIT" if et is None else "ROLLBACK")
        finally:
            self.s._lock.release()
        return False


class Store:
    def __init__(self, path: str = ":memory:") -> None:
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=10)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.executescript(NEWS_SCHEMA)
        self.conn.executescript(NEWS_INTEL_SCHEMA)
        self.conn.executescript(PHASEC_SCHEMA)

    def tx(self) -> _Tx:
        """Atomic block: everything inside commits together or not at all."""
        return _Tx(self)

    # ---- helpers ----------------------------------------------------------
    def _q(self, sql: str, args: Sequence = ()) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def _x(self, sql: str, args: Sequence = ()) -> sqlite3.Cursor:
        with self._lock:
            return self.conn.execute(sql, args)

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

    # ---- leases (only the holder may submit orders) --------------------------------
    def acquire_lease(self, name: str, holder: str, now: datetime, ttl_s: int) -> Optional[int]:
        """Atomically acquire or renew. Returns the fencing epoch, or None if someone else holds it.
        A takeover (including our own expired lease) bumps the epoch so recovery re-runs."""
        from datetime import timedelta
        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                rows = self._q("SELECT * FROM lease WHERE name=?", (name,))
                exp = _s(now + timedelta(seconds=ttl_s))
                if not rows:
                    epoch = 1
                    self.conn.execute("INSERT INTO lease VALUES (?,?,?,?,?)", (name, holder, epoch, exp, _s(now)))
                else:
                    r = rows[0]
                    live = datetime.fromisoformat(r["expires_at"]) > now
                    if live and r["holder"] != holder:
                        self.conn.execute("COMMIT")
                        return None
                    epoch = r["epoch"] if (live and r["holder"] == holder) else r["epoch"] + 1
                    self.conn.execute("UPDATE lease SET holder=?, epoch=?, expires_at=?, heartbeat_at=? WHERE name=?",
                                      (holder, epoch, exp, _s(now), name))
                self.conn.execute("COMMIT")
                return int(epoch)
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    def lease_held(self, name: str, holder: str, epoch: int, now: datetime) -> bool:
        rows = self._q("SELECT * FROM lease WHERE name=?", (name,))
        return bool(rows) and rows[0]["holder"] == holder and rows[0]["epoch"] == epoch and \
            datetime.fromisoformat(rows[0]["expires_at"]) > now

    def get_lease(self, name: str) -> Optional[Dict[str, Any]]:
        rows = self._q("SELECT * FROM lease WHERE name=?", (name,))
        return rows[0] if rows else None

    def release_lease(self, name: str, holder: str, now: datetime) -> None:
        self._x("UPDATE lease SET expires_at=? WHERE name=? AND holder=?", (_s(now), name, holder))

    # ---- jobs ------------------------------------------------------------------------
    def get_job_state(self, job: str, key: str) -> Optional[Dict[str, Any]]:
        rows = self._q("SELECT * FROM job_state WHERE job=? AND key=?", (job, key))
        return rows[0] if rows else None

    def put_job_state(self, job: str, key: str, status: str, attempts: int, next_attempt_at: Optional[datetime],
                      last_result: str, now: datetime) -> None:
        self._x("INSERT OR REPLACE INTO job_state VALUES (?,?,?,?,?,?,?)",
                (job, key, status, attempts, _s(next_attempt_at) if next_attempt_at else None, last_result, _s(now)))

    def job_states(self) -> List[Dict[str, Any]]:
        return self._q("SELECT * FROM job_state ORDER BY job, key")

    # ---- snapshots -------------------------------------------------------------------
    def insert_snapshot(self, ts: datetime, account: Any, positions: Any) -> None:
        pos = [{"symbol": p.symbol, "qty": str(p.qty), "price": str(p.current_price)} for p in positions]
        self._x("INSERT INTO snapshot(ts,equity,cash,buying_power,positions) VALUES (?,?,?,?,?)",
                (_s(ts), _s(account.equity), _s(account.cash), _s(account.buying_power), json.dumps(pos)))

    def latest_snapshot(self) -> Optional[Dict[str, Any]]:
        rows = self._q("SELECT * FROM snapshot ORDER BY id DESC LIMIT 1")
        return rows[0] if rows else None

    # ---- outbox ----------------------------------------------------------------------
    def outbox_enqueue(self, now: datetime, key: str, kind: str, recipient: str, subject: str, text: str,
                       html: Optional[str], message_id: str) -> bool:
        cur = self._x("INSERT OR IGNORE INTO outbox(key,kind,recipient,subject,body_text,body_html,message_id,status,created_at)"
                      " VALUES (?,?,?,?,?,?,?,'pending',?)", (key, kind, recipient, subject, text, html, message_id, _s(now)))
        return cur.rowcount == 1

    def outbox_due(self, now: datetime) -> List[Dict[str, Any]]:
        return [r for r in self._q("SELECT * FROM outbox WHERE status IN ('pending','retry') ORDER BY id")
                if not r["next_attempt_at"] or datetime.fromisoformat(r["next_attempt_at"]) <= now]

    def outbox_update(self, key: str, **f: Any) -> None:
        self._x("UPDATE outbox SET %s WHERE key=?" % ",".join("%s=?" % k for k in f), [_s(v) for v in f.values()] + [key])

    def outbox_get(self, key: str) -> Optional[Dict[str, Any]]:
        r = self._q("SELECT * FROM outbox WHERE key=?", (key,))
        return r[0] if r else None

    def outbox_all(self) -> List[Dict[str, Any]]:
        return self._q("SELECT * FROM outbox ORDER BY id")

    # ---- inbound email ---------------------------------------------------------------
    def inbound_add(self, **f: Any) -> bool:
        cur = self._x("INSERT OR IGNORE INTO inbound_email(%s) VALUES (%s)" % (",".join(f), ",".join("?" * len(f))),
                      [_s(v) for v in f.values()])
        return cur.rowcount == 1

    def inbound_update(self, message_id: str, **f: Any) -> None:
        self._x("UPDATE inbound_email SET %s WHERE message_id=?" % ",".join("%s=?" % k for k in f),
                [_s(v) for v in f.values()] + [message_id])

    def inbound_by_status(self, status: str) -> List[Dict[str, Any]]:
        return self._q("SELECT * FROM inbound_email WHERE status=? ORDER BY uid, message_id", (status,))

    def inbound_get(self, message_id: str) -> Optional[Dict[str, Any]]:
        r = self._q("SELECT * FROM inbound_email WHERE message_id=?", (message_id,))
        return r[0] if r else None

    def inbound_all(self) -> List[Dict[str, Any]]:
        return self._q("SELECT * FROM inbound_email ORDER BY received_at, message_id")
