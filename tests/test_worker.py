import threading
from datetime import timedelta
from decimal import Decimal as D

import pytest

from anchorline.lifecycle import NotLeaderError, TradeManager
from anchorline.risk import CircuitBreaker, RiskEngine
from anchorline.store import Store
from anchorline.worker import MAX_ATTEMPTS, IntervalJob, TimedJob, Worker, make_cycle_handler
from helpers import Rig, et


def counter():
    box = {"n": 0}

    def h():
        box["n"] += 1
        return "ran"

    return box, h


def test_only_lease_holder_runs_jobs(tmp_path):
    db = str(tmp_path / "t.db")
    r = Rig(store=Store(db))
    box, h = counter()
    a = Worker(r.store, r.clock, [IntervalJob("j", 60, h)], "A")
    b = Worker(Store(db), r.clock, [IntervalJob("j", 60, h)], "B")
    assert a.tick()["leader"] is True
    assert b.tick() == {"leader": False, "ran": []}
    assert box["n"] == 1


def test_racing_workers_exactly_one_leader(tmp_path):
    db = str(tmp_path / "t.db")
    r = Rig(store=Store(db))
    box, h = counter()
    ws = [Worker(Store(db), r.clock, [IntervalJob("j", 60, h)], "W%d" % i) for i in range(6)]
    res = []
    ts = [threading.Thread(target=lambda w=w: res.append(w.tick())) for w in ws]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sum(1 for x in res if x["leader"]) == 1
    assert box["n"] == 1


def test_non_leader_cannot_submit_orders(tmp_path):
    db = str(tmp_path / "t.db")
    r = Rig(store=Store(db))
    leader = Worker(r.store, r.clock, [], "A", r.tm)
    leader.tick()
    other_store = Store(db)
    tm_b = TradeManager(r.broker, other_store, RiskEngine(r.policy), r.clock)
    wb = Worker(other_store, r.clock, [], "B", tm_b)
    wb.tick()
    d = r.decide()
    with pytest.raises(NotLeaderError):
        tm_b.open_trade(d, "https://x/1")
    assert "submit_limit_order" not in r.broker.calls
    assert r.store.all_trades() == []  # nothing persisted by the non-leader
    assert r.tm.open_trade(d, "https://x/1")  # the leader may
    assert r.broker.calls.count("submit_limit_order") == 1


def test_lease_expiry_takeover_bumps_epoch_and_fences_old_leader(tmp_path):
    db = str(tmp_path / "t.db")
    r = Rig(store=Store(db))
    a = Worker(r.store, r.clock, [], "A", r.tm, lease_ttl=30)
    a.tick()
    r.clock.advance(timedelta(seconds=31))
    sb = Store(db)
    b = Worker(sb, r.clock, [], "B", TradeManager(r.broker, sb, RiskEngine(r.policy), r.clock), lease_ttl=30)
    assert b.tick()["epoch"] == 2
    assert a.is_leader() is False  # old leader is fenced out immediately
    assert a.tick()["leader"] is False
    assert [e["detail"]["holder"] for e in sb.audit_events("leader_elected")] == ["A", "B"]


def test_restart_reconciles_with_broker_before_any_job(tmp_path):
    db = str(tmp_path / "t.db")
    r = Rig(store=Store(db))
    r.enter(fill=False)
    r.broker.fill_order("e1")  # fills while the worker is down
    seen = {}

    def job():
        seen["state"] = r.store.trades_in_states(("open",)) and "open"
        return "ok"

    sb = Store(db)
    tm2 = TradeManager(r.broker, sb, RiskEngine(r.policy), r.clock)
    Worker(sb, r.clock, [IntervalJob("j", 60, job)], "new-process", tm2).tick()
    assert seen["state"] == "open"
    assert sb.audit_events("recovery_reconciled")


def test_recovery_failure_blocks_entries_but_not_exits():
    r = Rig()
    r.broker.fail_next("list_open_orders", "error")
    w = Worker(r.store, r.clock, [], "A", r.tm)
    w.tick()
    assert r.risk.breaker.blocked_reason == "recovery_failed"
    assert r.store.audit_events("recovery_failed")


def test_interval_schedule_is_persisted_across_restart():
    r = Rig()
    box, h = counter()
    w = Worker(r.store, r.clock, [IntervalJob("j", 60, h)], "A")
    w.tick(); w.tick()
    assert box["n"] == 1
    Worker(r.store, r.clock, [IntervalJob("j", 60, h)], "A").tick()  # "restart"
    assert box["n"] == 1
    r.clock.advance(timedelta(seconds=61))
    w.tick()
    assert box["n"] == 2


def test_timed_job_runs_once_per_due_even_after_restart():
    r = Rig(when=et(12, 15, 8, 0))
    seen = []
    due = [et(12, 15, 9, 0), et(12, 16, 9, 0)]
    mk = lambda: Worker(r.store, r.clock, [TimedJob("report", due, lambda d: seen.append(d))], "A")
    w = mk()
    assert w.tick()["ran"] == []
    r.at(et(12, 15, 9, 0, 5))
    assert w.tick()["ran"] == [("report", "done", False)]
    w.tick()
    mk().tick()  # restart
    assert len(seen) == 1


def test_timed_job_catches_up_late_after_downtime_and_flags_late():
    r = Rig(when=et(12, 15, 8, 0))
    seen = []
    w = Worker(r.store, r.clock, [TimedJob("report", [et(12, 15, 9, 0)], lambda d: seen.append(d))], "A")
    r.at(et(12, 15, 11, 0))  # worker was down for two hours
    assert w.tick()["ran"] == [("report", "done", True)]
    assert len(seen) == 1


def test_failing_timed_job_backs_off_then_gives_up_and_records_incident():
    r = Rig(when=et(12, 15, 9, 1))
    calls = []

    def bad(d):
        calls.append(r.clock.now())
        raise RuntimeError("smtp down")

    w = Worker(r.store, r.clock, [TimedJob("report", [et(12, 15, 9, 0)], bad)], "A")
    assert w.tick()["ran"][0][1] == "retry"
    w.tick()
    assert len(calls) == 1  # inside the backoff window: not hammered
    for _ in range(MAX_ATTEMPTS + 3):
        r.clock.advance(timedelta(seconds=901))
        w.tick()
    assert len(calls) == MAX_ATTEMPTS
    assert r.store.incidents("job_failed")


def test_one_failing_job_does_not_stop_others():
    r = Rig()
    box, h = counter()

    def bad():
        raise RuntimeError("boom")

    out = Worker(r.store, r.clock, [IntervalJob("bad", 60, bad), IntervalJob("good", 60, h)], "A").tick()
    assert dict(out["ran"]) == {"bad": "error", "good": "ok"} and box["n"] == 1


def test_leadership_lost_mid_tick_is_handled():
    r = Rig()

    def lose():
        raise NotLeaderError("lost")

    w = Worker(r.store, r.clock, [IntervalJob("j", 60, lose)], "A")
    assert w.tick()["leader"] is False
    assert r.store.audit_events("leadership_lost_mid_tick")


def test_cycle_handler_snapshots_and_errors_trip_breaker_for_entries_only():
    r = Rig()
    r.risk.breaker = CircuitBreaker(max_consecutive_errors=2)
    h = make_cycle_handler(r.tm, r.exits, r.quotes(), r.store, r.clock)
    assert "equity=100000" in h()
    snap = r.store.latest_snapshot()
    assert D(snap["equity"]) == D("100000")
    r.broker.fail_next("get_positions", "error")
    with pytest.raises(Exception):
        h()
    r.broker.fail_next("get_positions", "error")
    with pytest.raises(Exception):
        h()
    assert r.risk.breaker.blocked_reason == "repeated_errors"
    assert r.decide().reason == "circuit_breaker:repeated_errors"
    h()  # recovery clears it
    assert r.decide().approved


def test_run_forever_stops_and_releases_lease():
    r = Rig()
    box, h = counter()
    w = Worker(r.store, r.clock, [IntervalJob("j", 1, h)], "A")
    stop = threading.Event()
    t = threading.Thread(target=w.run_forever, args=(stop, 0.01))
    t.start()
    while box["n"] < 1:
        pass
    stop.set()
    t.join(5)
    assert not t.is_alive()
    assert not r.store.lease_held("trader", "A", 1, r.clock.now())
