from datetime import timedelta
from decimal import Decimal as D

import pytest

from anchorline.finalize import final_due_time, make_final_handler
from anchorline.mail import FakeMailbox, KARTHIK_ADDRESS, RecipientBlocked, RecipientPolicy
from anchorline.outbox import Outbox
from anchorline.pipeline import entries_window_open
from anchorline.worker import TimedJob, Worker, report_due_times
from helpers import Rig, et

TO = "test-inbox@example.com"
PS = lambda: {"entries_enabled": True, "paused": False, "version": 1}  # noqa: E731


def setup(rec=None):
    r = Rig(when=et(12, 16, 10, 0))
    mb = FakeMailbox()
    ob = Outbox(r.store, r.clock, mb)
    h = make_final_handler(r.tm, r.store, r.clock, ob, rec or RecipientPolicy(test_recipient=TO), PS)
    return r, mb, h


def liquidate(r):
    r.at(et(12, 18, 15, 0))
    r.exits.run(r.quotes())
    r.broker.match_marketable()
    r.tm.reconcile()


def test_final_is_after_the_close_and_not_a_daily_report_time():
    assert final_due_time() == et(12, 18, 16, 15)
    assert final_due_time() not in report_due_times() and max(report_due_times()) < final_due_time()


def test_flat_account_is_verified_and_final_report_sent_once():
    r, mb, h = setup()
    r.enter()
    liquidate(r)
    r.at(et(12, 18, 16, 20))
    assert h(final_due_time()).endswith(":accepted")
    h(final_due_time())
    assert len(mb.sent) == 1
    m = mb.sent[0]
    assert m.to == TO and m.to != KARTHIK_ADDRESS and "FINAL" in m.subject and m.subject.startswith("[TEST]")
    t = m.text
    assert "FINAL POST-PILOT REPORT" in t and "NO positions and NO open orders" in t and "No new entries will be made" in t
    assert "Completed round trips: 1" in t and "MISSED - system not yet deployed" in t and "NOT FLAT" not in t
    assert not r.broker.get_positions() and r.store.audit_events("pilot_final_reconciled")


def test_final_report_is_a_separate_deliverable_not_a_daily_report():
    r, mb, h = setup()
    liquidate(r)
    r.at(et(12, 18, 16, 20))
    h(final_due_time())
    kinds = [o["kind"] for o in r.store.outbox_all()]
    assert kinds == ["final_report"]


def test_not_flat_is_stated_with_incident_and_retry_labelled_planned():
    r, mb, h = setup()
    r.enter()
    r.at(et(12, 18, 16, 20))  # position never exited (e.g. halt/outage)
    h(final_due_time())
    t = mb.sent[0].text
    assert "NOT FLAT" in t and "AAPL x80" in t and "PLANNED (not done)" in t and "NO positions" not in t
    assert r.store.incidents("pilot_end_not_flat")


def test_unfilled_entry_orders_are_cancelled_at_pilot_end():
    r, mb, h = setup()
    r.enter("AAPL", "e1", fill=False)
    r.at(et(12, 18, 16, 20))
    h(final_due_time())
    assert not r.broker.list_open_orders() and "cancelled at pilot end: AAPL" in mb.sent[0].text
    assert r.store.audit_events("entry_canceled_pilot_end")


def test_unexplained_broker_position_prevents_a_flat_claim():
    r, mb, h = setup()
    r.broker.seed_position("NVDA", 5, "100")
    r.at(et(12, 18, 16, 20))
    h(final_due_time())
    t = mb.sent[0].text
    assert "NOT FLAT" in t and "NVDA" in t and "quarantined" in t


def test_no_safe_recipient_sends_nothing_and_claims_nothing():
    r, mb, h = setup(RecipientPolicy())
    r.at(et(12, 18, 16, 20))
    with pytest.raises(RecipientBlocked):
        h(final_due_time())
    assert mb.sent == [] and not r.store.audit_events("pilot_final_reconciled")


def test_provider_outage_retries_without_duplicating_or_claiming_delivery():
    r, mb, h = setup()
    liquidate(r)
    r.at(et(12, 18, 16, 20))
    mb.fail_next("send", "error")
    with pytest.raises(RuntimeError):
        h(final_due_time())
    r.clock.advance(timedelta(seconds=61))
    assert h(final_due_time()).endswith(":accepted") and len(mb.sent) == 1


def test_worker_runs_final_job_once_even_after_restart():
    r, mb, h = setup()
    liquidate(r)
    mk = lambda: Worker(r.store, r.clock, [TimedJob("final_report", [final_due_time()], h)], "A", r.tm)  # noqa: E731
    r.at(et(12, 18, 16, 14))
    mk().tick()
    assert mb.sent == []  # not due yet
    r.at(et(12, 18, 16, 16))
    w = mk()
    w.tick(); w.tick(); mk().tick()
    assert len(mb.sent) == 1


@pytest.mark.parametrize("when,why", [(et(12, 18, 16, 30), "market_closed"), (et(12, 19, 11, 0), "outside_pilot_window"), (et(12, 21, 10, 0), "outside_pilot_window")])
def test_no_new_entries_after_the_pilot_ends(when, why):
    ok, got = entries_window_open(when)
    assert not ok and got == why


def test_overdue_position_is_still_exited_after_pilot_end_when_market_reopens():
    r, mb, h = setup()
    r.enter()
    r.at(et(12, 21, 10, 0))  # Monday after the pilot; deadline long passed
    out = r.exits.run(r.quotes())
    assert out and out[0][1] == "deadline_overdue"
    r.broker.match_marketable(); r.tm.reconcile()
    assert not r.broker.get_positions()


def test_local_trade_still_active_prevents_a_flat_claim_even_if_broker_looks_empty():
    r, mb, h = setup()
    r.enter()
    r.tm.reconcile = lambda: {}  # simulate a reconciliation that could not run
    r.broker._qty.clear()        # broker view shows nothing, but our own record says the trade is still open
    r.at(et(12, 18, 16, 20))
    h(final_due_time())
    t = mb.sent[0].text
    assert "NOT FLAT" in t and "local trade 1 (AAPL) still in state 'open'" in t and "NO positions" not in t
