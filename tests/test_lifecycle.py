import sqlite3
from datetime import timedelta
from decimal import Decimal as D

import pytest

from anchorline.lifecycle import TradeManager
from anchorline.risk import Decision, RiskEngine
from helpers import Rig, et


def test_entry_requires_evidence_reference():
    r = Rig()
    d = r.decide()
    with pytest.raises(ValueError):
        r.tm.open_trade(d, event_ref="  ")
    assert r.store.all_trades() == []


def test_intent_persisted_before_network_call():
    r = Rig()
    r.broker.fail_next("submit_limit_order", "timeout_before")
    tid = r.tm.open_trade(r.decide(), event_ref="https://x/1")
    row = r.store.get_order("e1")
    assert row["status"] == "unknown" and row["trade_id"] == tid
    assert [e["kind"] for e in r.store.audit_events()][:1] == ["intent_persisted"]


def test_timeout_before_delivery_fails_after_grace_without_duplicate():
    r = Rig()
    r.broker.fail_next("submit_limit_order", "timeout_before")
    tid = r.tm.open_trade(r.decide(), event_ref="https://x/1")
    r.tm.reconcile()
    assert r.store.get_trade(tid)["state"] == "entry_pending"  # still within grace
    r.clock.advance(timedelta(seconds=121))
    r.tm.reconcile()
    assert r.store.get_trade(tid)["state"] == "canceled"
    assert r.risk.reservations == []
    assert r.broker.calls.count("submit_limit_order") == 1  # never resubmitted blindly


def test_timeout_after_accept_adopts_order_by_client_id():
    r = Rig()
    r.broker.fail_next("submit_limit_order", "timeout_after")
    tid = r.tm.open_trade(r.decide(), event_ref="https://x/1")
    row = r.store.get_order("e1")
    assert row["status"] == "accepted" and row["broker_order_id"].startswith("fake-")
    assert r.broker.calls.count("submit_limit_order") == 1
    assert len(r.broker.list_open_orders()) == 1
    assert r.store.get_trade(tid)["state"] == "entry_pending"


def test_fill_opens_trade_sets_session_and_deadline_idempotently():
    r = Rig()
    tid = r.enter()
    t = r.store.get_trade(tid)
    assert t["state"] == "open" and t["entry_session"] == "2026-12-15" and t["deadline_session"] == "2026-12-17"
    r.tm.reconcile()
    r.tm.reconcile()
    assert len(r.store.fills_for_trade(tid)) == 1


def test_partial_fill_then_cancel_keeps_true_exposure():
    r = Rig()
    tid = r.enter(fill=False)
    r.broker.fill_order("e1", qty=30)
    r.tm.reconcile()
    assert r.store.get_trade(tid)["state"] == "open"
    r.broker.cancel_order(r.store.get_order("e1")["broker_order_id"])
    r.tm.reconcile()
    assert r.store.get_order("e1")["status"] == "canceled"
    assert r.broker.get_positions()[0].qty == 30
    assert r.broker.get_account().cash == D("97000")


def test_entry_canceled_without_fill_marks_trade_canceled_and_frees_symbol():
    r = Rig()
    tid = r.enter(fill=False)
    r.broker.cancel_order(r.store.get_order("e1")["broker_order_id"])
    r.tm.reconcile()
    assert r.store.get_trade(tid)["state"] == "canceled"
    assert r.store.completed_count() == 0
    assert r.decide(cid="e2").approved  # ticker is free again


def test_restart_recovers_pending_order_from_broker():
    r = Rig()
    r.enter(fill=False)
    r.broker.fill_order("e1")  # fills while "the process is down"
    fresh = TradeManager(r.broker, r.store, RiskEngine(r.policy), r.clock)  # new process, same DB + broker
    out = fresh.reconcile()
    assert out["opened"] and r.store.trades_in_states(("open",))


def test_unknown_broker_position_is_quarantined_not_traded():
    r = Rig()
    r.broker.seed_position("NVDA", 5, "100")
    out = r.tm.reconcile()
    assert out["quarantined"] == ["NVDA"]
    assert r.store.all_trades() == []
    assert r.tm.reconcile()["quarantined"] == []  # idempotent
    assert [q["symbol"] for q in r.store.quarantine_list()] == ["NVDA"]


def test_closed_trade_counted_once_with_pnl_even_on_replay():
    r = Rig()
    tid = r.enter()
    r.broker.set_price("AAPL", "105")
    r.broker.submit_limit_order("x1", "AAPL", "sell", D(80), D("105"))
    r.store.insert_order(client_order_id="x1", trade_id=tid, purpose="exit", symbol="AAPL", side="sell",
                         qty=80, limit_price=105, status="accepted", created_at=r.clock.now())
    r.broker.fill_order("x1")
    for _ in range(3):
        r.tm.reconcile()
    t = r.store.get_trade(tid)
    assert t["state"] == "closed" and D(t["realized_pnl"]) == D("400")
    assert r.store.completed_count() == 1
    assert len(r.store.audit_events("trade_closed")) == 1


def test_one_active_trade_per_ticker_enforced_by_database():
    r = Rig()
    r.enter(cid="e1", fill=False)
    assert r.decide(cid="e2").reason == "already_held_or_pending"  # engine refuses first
    d2 = Decision(True, "ok", "AAPL", D(80), D(100), "e2")  # bypass it: the database must still refuse
    with pytest.raises(sqlite3.IntegrityError):
        r.tm.open_trade(d2, event_ref="https://x/2")
    assert all(x.reservation_id != "e2" for x in r.risk.reservations)


def test_audit_rows_are_immutable():
    r = Rig()
    r.enter()
    with pytest.raises(sqlite3.DatabaseError):
        r.store.conn.execute("UPDATE audit_event SET kind='x'")
    with pytest.raises(sqlite3.DatabaseError):
        r.store.conn.execute("DELETE FROM audit_event")


def test_quantity_mismatch_is_flagged_once():
    r = Rig()
    tid = r.enter()
    r.broker._qty["AAPL"] = D(70)  # broker disagrees with local fills
    r.tm.reconcile()
    r.tm.reconcile()
    assert len(r.store.incidents("qty_mismatch")) == 1
