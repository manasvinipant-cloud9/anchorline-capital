from datetime import timedelta
from decimal import Decimal as D

import pytest

from anchorline.mail import FakeMailbox, KARTHIK_ADDRESS, RecipientBlocked, RecipientPolicy
from anchorline.outbox import MAX_ATTEMPTS, Outbox
from anchorline.report import build_report
from anchorline.report_job import make_report_handler
from anchorline.worker import TimedJob, Worker
from helpers import Rig, et

TEST_TO = "test-inbox@example.com"
PS = lambda: {"entries_enabled": True, "paused": False, "version": 1}  # noqa: E731


def snap(r):
    r.store.insert_snapshot(r.clock.now(), r.broker.get_account(), r.broker.get_positions())


# ---- outbox -------------------------------------------------------------------------------
def test_enqueue_is_idempotent_and_accepted_is_not_delivered():
    r = Rig(); mb = FakeMailbox(); ob = Outbox(r.store, r.clock, mb)
    assert ob.enqueue("k1", "daily_report", TEST_TO, "s", "t") is True
    assert ob.enqueue("k1", "daily_report", TEST_TO, "s", "t") is False
    assert ob.deliver_pending() == [{"key": "k1", "status": "accepted"}]
    assert ob.deliver_pending() == []
    assert len(mb.sent) == 1 and r.store.outbox_get("k1")["status"] == "accepted"


def test_delivered_only_when_provider_confirms():
    r = Rig(); mb = FakeMailbox(); mb.confirm_delivery = True; ob = Outbox(r.store, r.clock, mb)
    ob.enqueue("k1", "x", TEST_TO, "s", "t")
    assert ob.deliver_pending()[0]["status"] == "delivered"


def test_transient_error_retries_with_backoff_then_gives_up_with_incident():
    r = Rig(); mb = FakeMailbox(); ob = Outbox(r.store, r.clock, mb)
    ob.enqueue("k1", "x", TEST_TO, "s", "t")
    for i in range(MAX_ATTEMPTS):
        mb.fail_next("send", "error")
        res = ob.deliver_pending()
        assert res and res[0]["status"] == ("failed" if i == MAX_ATTEMPTS - 1 else "retry")
        assert ob.deliver_pending() == []  # inside backoff window
        r.clock.advance(timedelta(seconds=901))
    assert r.store.incidents("email_failed") and mb.sent == []
    assert r.store.outbox_get("k1")["status"] == "failed"


def test_timeout_after_accept_retries_with_same_message_id_and_is_audited():
    r = Rig(); mb = FakeMailbox(); ob = Outbox(r.store, r.clock, mb)
    ob.enqueue("k1", "x", TEST_TO, "s", "t")
    mb.fail_next("send", "timeout_after")
    assert ob.deliver_pending()[0]["status"] == "retry"
    r.clock.advance(timedelta(seconds=61))
    ob.deliver_pending()
    assert len(mb.sent) == 2 and mb.sent[0].message_id == mb.sent[1].message_id
    assert r.store.audit_events("email_timeout_possible_duplicate_on_retry")


# ---- report -------------------------------------------------------------------------------
def test_report_before_any_activity_is_honest():
    r = Rig(when=et(12, 15, 9, 0)); snap(r)
    rep = build_report(r.store, r.clock.now().date() if False else et(12, 15, 9).date(), r.clock.now(), True)
    t = rep.text
    assert "Nothing was bought or sold." in t and "NO-TRADE EXPLANATION" in t
    assert "MISSED - system not yet deployed" in t and "14 Dec 2026" in t
    assert "UNKNOWN" in t and "not zero" in t  # cost is unknown, never shown as 0
    assert "first report" in t and "$100,000.00" in t


def test_quiet_reason_reflects_entries_switch():
    r = Rig(); snap(r)
    off = build_report(r.store, et(12, 15, 9).date(), r.clock.now(), entries_enabled=False).text
    assert "switched off" in off


def test_report_describes_real_fills_links_and_labels_future_as_planned():
    r = Rig(); r.enter(); snap(r)
    r.at(et(12, 16, 9, 0)); snap(r)
    rep = build_report(r.store, et(12, 16, 9).date(), r.clock.now(), True)
    t = rep.text
    assert "BOUGHT AAPL x80 @" in t and "https://example.com/news/e1" in t
    assert "CLOSED" not in t and "SOLD" not in t  # nothing sold, nothing claimed
    assert "PLANNED: sell AAPL on or before Thu 17 Dec" in t
    assert "must be sold by close of 2026-12-17" in t
    assert rep.facts["opened"] == 1 and rep.facts["open_positions"] == 1


def test_report_after_close_shows_outcome_and_counts_completed():
    r = Rig(); r.enter()
    r.at(et(12, 17, 15, 0)); r.exits.run(r.quotes()); r.broker.match_marketable(); r.tm.reconcile()
    r.at(et(12, 18, 9, 0)); snap(r)
    rep = build_report(r.store, et(12, 18, 9).date(), r.clock.now(), True)
    assert "CLOSED AAPL" in rep.text and "exit reason: deadline" in rep.text
    assert rep.facts["completed"] == 1 and "Completed round trips: 1 (committee target: 20)" in rep.text
    assert rep.facts["realized"] == D("0")  # fake broker filled the sell at the 100 market price
    assert "x8E+1" not in rep.text


def test_report_flags_stale_or_missing_snapshot():
    r = Rig(); snap(r); r.clock.advance(timedelta(minutes=30))
    assert "STALE" in build_report(r.store, et(12, 15, 9).date(), r.clock.now(), True).text
    r2 = Rig()
    t = build_report(r2.store, et(12, 15, 9).date(), r2.clock.now(), True).text
    assert "UNAVAILABLE" in t and "Current equity" not in t


def test_report_is_deterministic_and_escapes_html():
    r = Rig(); r.enter(); snap(r)
    a = build_report(r.store, et(12, 15, 9).date(), r.clock.now(), True)
    b = build_report(r.store, et(12, 15, 9).date(), r.clock.now(), True)
    assert a.text == b.text and a.html == b.html and "<script" not in a.html


def test_report_marks_quarantine_and_breach():
    r = Rig(); r.broker.seed_position("NVDA", 5, "100"); r.tm.reconcile(); snap(r)
    t = build_report(r.store, et(12, 15, 9).date(), r.clock.now(), True).text
    assert "RISK AND DATA NOTES" in t and "NVDA" in t


# ---- scheduled job ---------------------------------------------------------------------------
def job_rig(recipients=None, when=et(12, 15, 8, 0)):
    r = Rig(when=when); mb = FakeMailbox(); ob = Outbox(r.store, r.clock, mb)
    rec = recipients or RecipientPolicy(test_recipient=TEST_TO)
    h = make_report_handler(r.store, r.clock, ob, rec, PS)
    mk = lambda: Worker(r.store, r.clock, [TimedJob("report", [et(12, 15, 9, 0)], h)], "A")  # noqa: E731
    return r, mb, mk


def test_job_sends_exactly_one_test_report_even_after_restart():
    r, mb, mk = job_rig()
    snap(r)
    w = mk(); r.at(et(12, 15, 9, 0, 1))
    w.tick(); w.tick(); mk().tick()
    assert len(mb.sent) == 1 and mb.sent[0].to == TEST_TO and mb.sent[0].subject.startswith("[TEST]")
    assert mb.sent[0].to != KARTHIK_ADDRESS


def test_job_fails_closed_without_safe_recipient_and_sends_nothing():
    r, mb, mk = job_rig(RecipientPolicy())
    r.at(et(12, 15, 9, 0, 1))
    out = mk().tick()
    assert out["ran"][0][1] == "retry" and mb.sent == []


def test_job_provider_outage_retries_then_sends_once_and_never_claims_delivery():
    r, mb, mk = job_rig()
    r.at(et(12, 15, 9, 0, 1))
    mb.fail_next("send", "error")
    w = mk()
    assert w.tick()["ran"][0][1] == "retry"
    r.clock.advance(timedelta(seconds=61))
    assert w.tick()["ran"][0][1] == "done"
    assert len(mb.sent) == 1
    assert r.store.outbox_all()[0]["status"] == "accepted"  # accepted, not delivered


def test_quiet_day_still_sends_report_with_explanation():
    r, mb, mk = job_rig()
    r.at(et(12, 15, 9, 0, 1))
    mk().tick()
    assert "NO-TRADE EXPLANATION" in mb.sent[0].text


def test_faculty_address_only_used_when_explicitly_allowed():
    r, mb, mk = job_rig(RecipientPolicy(test_recipient=TEST_TO, allow_faculty=True))
    r.at(et(12, 15, 9, 0, 1))
    mk().tick()
    assert mb.sent[0].to == KARTHIK_ADDRESS and not mb.sent[0].subject.startswith("[TEST]")


def test_no_report_is_ever_scheduled_for_the_missed_session():
    from anchorline.worker import report_due_times
    days = [d.astimezone(__import__("anchorline.calendar_xnys", fromlist=["NY"]).NY).day for d in report_due_times()]
    assert days == [15, 16, 17, 18]  # 14 Dec was missed: no backdated report


def test_late_report_says_it_is_late():
    r, mb, mk = job_rig()
    r.at(et(12, 15, 12, 0))  # three hours after the 09:00 ET due time
    mk().tick()
    assert "being sent late" in mb.sent[0].text
