"""Always-on worker: lease-elected leader, persisted job schedule, restart recovery.

Only the lease holder runs jobs or submits orders. A new leader (or a leader returning after its
lease expired) reconciles with the broker BEFORE running anything else.
Run locally:  BROKER_MODE=fake .venv/bin/python -m anchorline.worker
"""
from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Sequence, Union

from . import calendar_xnys as cal
from .clock import Clock, SystemClock
from .lifecycle import NotLeaderError, TradeManager
from .pilot import PILOT_END, PILOT_START
from .store import Store

MAX_ATTEMPTS = 6
LATE_AFTER = timedelta(minutes=5)


@dataclass
class IntervalJob:
    name: str
    seconds: int
    handler: Callable[[], Any]


@dataclass
class TimedJob:
    """Runs once per due time (e.g. each pre-open report). Late runs after a restart still happen."""
    name: str
    due_times: Sequence[datetime]
    handler: Callable[[datetime], Any]


Job = Union[IntervalJob, TimedJob]


def report_due_times() -> List[datetime]:
    """09:00 ET (19:30 IST) on every pilot session, plus the sessions after for the final report."""
    return [cal.report_time(d) for d in cal.sessions_between(PILOT_START, PILOT_END)]


class Worker:
    def __init__(self, store: Store, clock: Clock, jobs: Sequence[Job], holder: str,
                 tm: Optional[TradeManager] = None, lease_name: str = "trader", lease_ttl: int = 30,
                 backoff_base: int = 60, backoff_cap: int = 900) -> None:
        self.store, self.clock, self.jobs, self.holder, self.tm = store, clock, list(jobs), holder, tm
        self.lease_name, self.ttl = lease_name, lease_ttl
        self.backoff_base, self.backoff_cap = backoff_base, backoff_cap
        self._epoch: Optional[int] = None
        if tm is not None:
            tm.guard = self.is_leader

    def is_leader(self) -> bool:
        return self._epoch is not None and self.store.lease_held(self.lease_name, self.holder, self._epoch,
                                                                 self.clock.now())

    # ---- one scheduling pass ----------------------------------------------------
    def tick(self) -> Dict[str, Any]:
        now = self.clock.now()
        epoch = self.store.acquire_lease(self.lease_name, self.holder, now, self.ttl)
        if epoch is None:
            self._epoch = None
            return {"leader": False, "ran": []}
        if epoch != self._epoch:
            self._epoch = epoch
            self.store.audit(now, "leader_elected", None, holder=self.holder, epoch=epoch)
            self._recover(now)
        ran: List[Any] = []
        for job in self.jobs:
            try:
                ran.extend(self._run_interval(job, now) if isinstance(job, IntervalJob) else self._run_timed(job, now))
            except NotLeaderError:
                self._epoch = None
                self.store.audit(self.clock.now(), "leadership_lost_mid_tick", None, holder=self.holder)
                return {"leader": False, "ran": ran}
        return {"leader": True, "epoch": epoch, "ran": ran}

    def _recover(self, now: datetime) -> None:
        """Broker first: reconcile before any job runs after (re)election."""
        if self.tm is None:
            return
        try:
            self.tm.reconcile()
            self.store.audit(now, "recovery_reconciled", None, holder=self.holder)
        except Exception as e:  # recovery failure must be visible, and entries stay blocked by the breaker
            self.store.audit(now, "recovery_failed", None, error=str(e))
            self.tm.risk.breaker.trip("recovery_failed")

    def _run_interval(self, job: IntervalJob, now: datetime) -> list:
        st = self.store.get_job_state(job.name, "interval")
        if st and st["next_attempt_at"] and datetime.fromisoformat(st["next_attempt_at"]) > now:
            return []
        nxt = now + timedelta(seconds=job.seconds)
        try:
            res = job.handler()
        except NotLeaderError:
            raise
        except Exception as e:
            self.store.put_job_state(job.name, "interval", "error", (st["attempts"] + 1) if st else 1, nxt, repr(e)[:300], now)
            self.store.audit(now, "job_failed", None, job=job.name, error=repr(e)[:300])
            return [(job.name, "error")]
        self.store.put_job_state(job.name, "interval", "ok", 0, nxt, str(res)[:300], now)
        return [(job.name, "ok")]

    def _run_timed(self, job: TimedJob, now: datetime) -> list:
        out = []
        for due in sorted(job.due_times):
            if due > now:
                break
            key = due.isoformat()
            st = self.store.get_job_state(job.name, key)
            if st and st["status"] in ("done", "failed"):
                continue
            if st and st["next_attempt_at"] and datetime.fromisoformat(st["next_attempt_at"]) > now:
                continue
            attempts = (st["attempts"] if st else 0) + 1
            late = now - due > LATE_AFTER
            try:
                res = job.handler(due)
            except NotLeaderError:
                raise
            except Exception as e:
                if attempts >= MAX_ATTEMPTS:
                    self.store.put_job_state(job.name, key, "failed", attempts, None, repr(e)[:300], now)
                    self.store.incident_add(now, "job_failed:%s:%s" % (job.name, key), "job_failed", None, error=repr(e)[:300])
                    out.append((job.name, "failed", late))
                else:
                    delay = min(self.backoff_base * 2 ** (attempts - 1), self.backoff_cap)
                    self.store.put_job_state(job.name, key, "retry", attempts, now + timedelta(seconds=delay),
                                             repr(e)[:300], now)
                    out.append((job.name, "retry", late))
                self.store.audit(now, "job_failed", None, job=job.name, due=key, attempts=attempts, error=repr(e)[:300])
                continue
            self.store.put_job_state(job.name, key, "done", attempts, None, str(res)[:300], now)
            out.append((job.name, "done", late))
        return out

    # ---- loop ----------------------------------------------------------------------
    def run_forever(self, stop: threading.Event, period: float = 5.0) -> None:
        try:
            while not stop.is_set():
                try:
                    self.tick()
                except Exception as e:  # never let the loop die silently
                    self.store.audit(self.clock.now(), "tick_crashed", None, error=repr(e)[:300])
                stop.wait(period)
        finally:
            self.store.release_lease(self.lease_name, self.holder, self.clock.now())


def make_cycle_handler(tm: TradeManager, exits, quotes, store: Store, clock: Clock) -> Callable[[], str]:
    """Reconcile, run exits, snapshot the account. Failures feed the circuit breaker (entries only)."""
    def handler() -> str:
        try:
            results = exits.run(quotes)
            acct, positions = tm.broker.get_account(), tm.broker.get_positions()
            store.insert_snapshot(clock.now(), acct, positions)
            tm.risk.breaker.record_success()
            return "exits=%d equity=%s" % (len(results), acct.equity)
        except NotLeaderError:
            raise
        except Exception:
            tm.risk.breaker.record_error()
            raise
    return handler


def main() -> None:  # pragma: no cover - local entrypoint
    from .config import load_settings
    from .exits import ExitManager
    from .policy import Policy
    from .risk import RiskEngine

    settings = load_settings()
    mode = os.environ.get("BROKER_MODE", "fake")
    clock = SystemClock()
    if mode == "alpaca":
        from .alpaca_paper import AlpacaPaper
        broker = AlpacaPaper(load_settings(require_keys=True), read_only=False)
        quotes = lambda sym: None  # noqa: E731  PENDING: Alpaca market-data quotes (step 7); exits fall back to last price
    else:
        from .fake_broker import FakeBroker
        broker = FakeBroker(clock=clock)
        quotes = lambda sym: None  # noqa: E731
        print("*** BROKER_MODE=fake: in-memory pretend broker. NOT connected to Alpaca. ***")
    path = settings.database_url.replace("sqlite:///", "")
    store = Store(path)
    risk = RiskEngine(Policy(entries_enabled=settings.entries_enabled))
    tm = TradeManager(broker, store, risk, clock)
    holder = "%s-%d" % (os.uname().nodename, os.getpid())
    jobs: List[Job] = [IntervalJob("cycle", 60, make_cycle_handler(tm, ExitManager(tm), quotes, store, clock))]
    stop = threading.Event()
    print("worker %s started; db=%s entries_enabled=%s" % (holder, path, settings.entries_enabled))
    try:
        Worker(store, clock, jobs, holder, tm).run_forever(stop)
    except KeyboardInterrupt:
        stop.set()


if __name__ == "__main__":  # pragma: no cover
    main()
