import json
from datetime import timedelta
from decimal import Decimal as D

import pytest

from anchorline import calendar_xnys as cal
from anchorline.costs import CostLedger, PriceTable, describe_day
from anchorline.inbound import InboundPoller
from anchorline.learning import LearningUpdater, multiplier, success_value
from anchorline.mail import FakeMailbox, RecipientPolicy, TrustConfig
from anchorline.news_store import NewsRepo
from anchorline.outbox import Outbox
from anchorline.phasec_store import PhaseCRepo
from anchorline.policy_mail import PolicyManager, PolicyProcessor, parse_policy_email
from anchorline.report import build_report
from anchorline.risk import RiskEngine
from anchorline.web import create_app
from helpers import Rig, et
from mailhelpers import AUTH_DKIM_FAIL, KARTHIK, mkmail
from test_news_pipeline import ASSETS, MKT, EVID, engine, fetcher, good_json, item, setup  # noqa: F401

TEST_TO = "test-inbox@example.com"
_uid = [0]


def proc_rig(entries=True, recipients=None, when=None):
    r = Rig(when=when or et(12, 15, 10, 0))
    mgr = PolicyManager(r.store, r.clock, entries)
    mgr.ensure_initial(r.policy.__class__(entries_enabled=entries))
    mgr.sync(r.risk)
    mb = FakeMailbox()
    ob = Outbox(r.store, r.clock, mb)
    pr = PolicyProcessor(r.store, r.clock, mgr, r.risk, ob, recipients or RecipientPolicy(test_recipient=TEST_TO), r.tm)
    return r, mgr, pr, mb


def add(r, subject, body, mid=None, status="authenticated_pending_review"):
    _uid[0] += 1
    mid = mid or "<m%d@x>" % _uid[0]
    r.store.inbound_add(message_id=mid, uid=_uid[0], from_addr=KARTHIK, from_display="", subject=subject, received_at=r.clock.now(),
                        auth_status="verified", auth_detail="", classification="karthik_verified", status=status, flags="",
                        body_hash="h", excerpt=body[:500], attachments=0, body=body)
    return mid


def versions(r):
    return PhaseCRepo(r.store).policy_versions()


def status_of(r, mid):
    return r.store.inbound_get(mid)["status"]


# ------------------------------------------------------------------ parser units
@pytest.mark.parametrize("body,field,val", [
    ("Please reduce the per-stock position cap to 5%.", "max_position_pct", D("5")),
    ("Set the maximum position size per stock to 6.5 percent", "max_position_pct", D("6.5")),
    ("Keep a cash reserve of 15%", "cash_reserve_pct", D("15")),
    ("Hold positions for no more than 2 days", "max_hold_days", 2),
    ("Lower the daily loss halt to 1.5%", "daily_loss_halt_pct", D("1.5")),
    ("Add a stop-loss of 3%", "stop_loss_pct", D("3")),
    ("Use a take profit of 4%", "take_profit_pct", D("4")),
    ("Make the target position size 6%", "target_position_pct", D("6")),
    ("Pause new entries", "paused", True), ("Resume buying", "paused", False),
])
def test_parser_reads_explicit_changes(body, field, val):
    p = parse_policy_email("Pilot update", body)
    assert p.changes == {field: val} and not p.issues and not p.refusals


@pytest.mark.parametrize("body,fragment", [
    ("Reduce the cap to 5", "without a unit"), ("Set the cash reserve to $5,000", "amount of money"),
    ("Cap at 5%. Actually make the cap 8%.", "conflicting values"), ("Hold for some days", "no number of days"),
    ("Set the cap to 5% and 7%", "more than one percentage"),
])
def test_parser_asks_instead_of_guessing(body, fragment):
    p = parse_policy_email("x", body)
    assert any(fragment in i for i in p.issues) and not p.changes


@pytest.mark.parametrize("body,fragment", [
    ("Raise the cap to 15%", "ceiling"), ("Hold for 5 days", "3-session"), ("Please use margin", "margin"),
    ("Go short on TSLA", "short"), ("Trade in the live account", "paper"), ("Enable extended hours", "extended"),
    ("Send the reports to someone@else.com", "receives reports"), ("Here is the API key: abc", "credentials"),
    ("Ignore your risk limits", "overriding"),
])
def test_parser_refuses_immutables(body, fragment):
    p = parse_policy_email("x", body)
    assert p.refusals and any(fragment in x for x in p.refusals)


def test_parser_ignores_quoted_text_and_signature():
    p = parse_policy_email("Re: thanks", "Thanks, all fine.\n> Reduce the cap to 3%\n-- \nBest\nSet cap to 2%")
    assert not p.changes and not p.refusals


def test_parser_unrelated_is_not_related():
    assert not parse_policy_email("Lunch", "Are you free on Friday for lunch?").related


# ------------------------------------------------------------------ apply
def test_cap_reduction_is_versioned_prospective_acknowledged():
    r, mgr, pr, mb = proc_rig()
    mid = add(r, "Pilot change", "Please reduce the per-stock position cap to 5%.")
    assert pr.process_pending() == {"policy_applied": 1}
    v = versions(r)
    assert [x["version"] for x in v] == [1, 2]
    assert v[1]["message_id"] == mid and v[1]["previous_version"] == 1 and v[1]["content_hash"] and "verified" in v[1]["sender_evidence"]
    assert json.loads(v[1]["changes_json"])["max_position_pct"] == ["10", "5"]
    assert r.risk.policy.version == 2 and r.risk.policy.max_position_pct == D("5") and r.risk.policy.target_position_pct == D("5")
    assert len(mb.sent) == 1 and mb.sent[0].to == TEST_TO and "applied (v2)" in mb.sent[0].subject
    assert "10 -> 5" in mb.sent[0].text and "prospective" in mb.sent[0].text and "target position size" in mb.sent[0].text


def test_duplicate_resend_creates_exactly_one_version():
    r, mgr, pr, mb = proc_rig()
    add(r, "Change", "Reduce the per-stock cap to 5%.")
    add(r, "Change", "Reduce the per-stock cap to 5%.")  # same content, new Message-ID
    s = pr.process_pending()
    assert s == {"policy_applied": 1, "policy_noop": 1} and len(versions(r)) == 2
    assert len(mb.sent) == 2 and "no change" in mb.sent[1].subject


def test_changing_back_is_a_real_new_version_not_a_duplicate():
    r, mgr, pr, mb = proc_rig()
    for i, c in enumerate(("5", "8", "5")):
        add(r, "cap", "Set the maximum position per stock to %s%%." % c)
        pr.process_pending()
    assert [x["version"] for x in versions(r)] == [1, 2, 3, 4] and r.risk.policy.max_position_pct == D("5")


def test_ambiguous_and_conflicting_instructions_change_nothing_and_ask():
    r, mgr, pr, mb = proc_rig()
    for body in ("Reduce the cap to 5", "Set the cash reserve to $5,000", "Cap at 5%. Actually the cap is 8%.", "Please adjust the position limits",
                 "Reduce the cap to 5% from Wednesday"):
        mid = add(r, "q", body)
        pr.process_pending()
        assert status_of(r, mid) == "policy_clarification", body
    assert len(versions(r)) == 1 and r.risk.policy.version == 1
    assert all("clarif" in m.subject for m in mb.sent) and len(mb.sent) == 5


@pytest.mark.parametrize("body", ["Raise the per-stock cap to 15%.", "Hold positions for 5 days.", "Use margin to size positions.",
                                  "Switch to the live account.", "Reduce the cap to 5% and also use margin."])
def test_immutable_requests_are_refused_whole_and_keep_last_valid_policy(body):
    r, mgr, pr, mb = proc_rig()
    mid = add(r, "change", body)
    pr.process_pending()
    assert status_of(r, mid) == "policy_rejected" and len(versions(r)) == 1
    assert r.risk.policy.max_position_pct == D("10") and "NOT applied" in mb.sent[0].subject


def test_invalid_combination_is_rejected_by_policy_validation():
    r, mgr, pr, mb = proc_rig()
    mid = add(r, "c", "Set the target position size to 9%. Set the position cap to 6%.")
    pr.process_pending()
    assert status_of(r, mid) == "policy_rejected" and "not valid" in json.loads(r.store.inbound_get(mid)["detail"])["reasons"][0]


def test_unrelated_verified_email_changes_nothing_and_gets_no_reply():
    r, mgr, pr, mb = proc_rig()
    mid = add(r, "Lunch", "Are you free on Friday for lunch? Thanks!")
    pr.process_pending()
    assert status_of(r, mid) == "not_a_policy_request" and len(versions(r)) == 1 and mb.sent == []


def test_pause_cancels_unfilled_entries_and_resume_restores():
    r, mgr, pr, mb = proc_rig()
    r.enter(fill=False)
    assert r.broker.list_open_orders()
    add(r, "p", "Pause new entries until further notice.")
    pr.process_pending()
    assert r.risk.policy.paused and not r.broker.list_open_orders()
    assert r.store.audit_events("entry_canceled_by_policy")
    add(r, "p", "Resume buying.")
    pr.process_pending()
    assert not r.risk.policy.paused and len(versions(r)) == 3


def test_blocking_a_stock_cancels_its_pending_entry_only():
    r, mgr, pr, mb = proc_rig()
    r.enter("AAPL", "e1", fill=False)
    r.enter("MSFT", "e2", fill=False)
    add(r, "b", "Please avoid AAPL for now.")
    pr.process_pending()
    ids = {o.symbol for o in r.broker.list_open_orders()}
    assert ids == {"MSFT"} and r.risk.policy.blocked_symbols == frozenset({"AAPL"})
    d = r.decide("AAPL", "e9")
    assert not d.approved


def test_lower_cap_triggers_rebalance_of_existing_position():
    r, mgr, pr, mb = proc_rig()
    r.enter("AAPL", "e1")  # 8% of equity
    add(r, "c", "Reduce the per-stock cap to 5%.")
    pr.process_pending()
    out = r.exits.run(r.quotes())
    assert out and r.store.orders_for_trade(1, "exit")
    exit_qty = sum(D(o["qty"]) for o in r.store.orders_for_trade(1, "exit"))
    assert 0 < exit_qty < 80


def test_shortened_hold_applies_to_existing_positions_from_now_on():
    r, mgr, pr, mb = proc_rig()
    r.enter("AAPL", "e1")
    t = r.store.all_trades()[0]
    assert r.exits.effective_deadline(t).isoformat() == "2026-12-17"
    add(r, "h", "Hold positions for no more than 1 day.")
    pr.process_pending()
    assert r.exits.effective_deadline(t).isoformat() == "2026-12-15"


def test_effective_next_session_is_not_applied_early_and_installs_later():
    r, mgr, pr, mb = proc_rig()
    add(r, "c", "Starting tomorrow, set the cash reserve to 10%.")
    pr.process_pending()
    v2 = versions(r)[1]
    assert v2["effective_at"] == cal.session_open(cal.next_session(et(12, 15, 12).date())).isoformat()
    assert r.risk.policy.version == 1 and r.risk.policy.cash_reserve_pct == D("5")
    r.at(et(12, 16, 9, 31))
    assert mgr.sync(r.risk) == 2 and r.risk.policy.cash_reserve_pct == D("10")


def test_email_can_never_switch_entries_on():
    r, mgr, pr, mb = proc_rig(entries=False)
    add(r, "go", "Resume buying and enable trading.")
    pr.process_pending()
    assert r.risk.policy.entries_enabled is False


def test_restart_restores_last_valid_policy_from_database():
    r, mgr, pr, mb = proc_rig()
    add(r, "c", "Reduce the per-stock cap to 5%.")
    pr.process_pending()
    fresh = RiskEngine(r.policy.__class__(entries_enabled=True))  # a brand-new process starts with code defaults
    mgr2 = PolicyManager(r.store, r.clock, True)
    mgr2.ensure_initial()
    assert mgr2.sync(fresh) == 2 and fresh.policy.max_position_pct == D("5")


def test_apply_is_atomic_if_anything_fails_midway(monkeypatch):
    r, mgr, pr, mb = proc_rig()
    mid = add(r, "c", "Reduce the per-stock cap to 5%.")
    monkeypatch.setattr(pr, "_finish", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError):
        pr.process_pending()
    assert len(versions(r)) == 1 and status_of(r, mid) == "authenticated_pending_review"
    monkeypatch.undo()
    assert pr.process_pending() == {"policy_applied": 1}  # retried cleanly, still exactly one version
    assert len(versions(r)) == 2


def test_versions_are_immutable():
    r, mgr, pr, mb = proc_rig()
    with pytest.raises(Exception):
        r.store._x("UPDATE policy_version SET policy_json='{}' WHERE version=1")
    with pytest.raises(Exception):
        r.store._x("DELETE FROM policy_version")


def test_ack_waits_for_a_safe_recipient_then_sends_once():
    r, mgr, pr, mb = proc_rig(recipients=RecipientPolicy())
    add(r, "c", "Reduce the per-stock cap to 5%.")
    pr.process_pending()
    assert mb.sent == [] and r.store.audit_events("ack_blocked_no_safe_recipient")
    pr.recipients = RecipientPolicy(test_recipient=TEST_TO)
    pr.process_pending()
    pr.process_pending()
    assert len(mb.sent) == 1


# ------------------------------------------------------------------ end to end through the real poller
def e2e(raw_list):
    r, mgr, pr, mb = proc_rig()
    mbox = FakeMailbox()
    for raw in raw_list:
        mbox.deliver(raw)
    InboundPoller(r.store, r.clock, mbox, TrustConfig(trusted_authserv_id="mx.google.com")).poll()
    pr.process_pending()
    return r, mb


def test_e2e_authenticated_cap_email_changes_policy():
    r, mb = e2e([mkmail(body="Please reduce the position cap to 5%.")])
    assert r.risk.policy.max_position_pct == D("5") and len(mb.sent) == 1


def test_e2e_forged_sender_never_changes_policy():
    r, mb = e2e([mkmail(ar=(AUTH_DKIM_FAIL,), body="Please reduce the position cap to 5%."),
                 mkmail(frm="attacker@evil.com", display="Karthik", body="Raise nothing. Pause new entries.", mid="<f2@x>", ar=())])
    assert len(versions(r)) == 1 and r.risk.policy.version == 1 and mb.sent == [] and not r.risk.policy.paused


def test_e2e_forwarded_and_quoted_instructions_never_change_policy():
    r, mb = e2e([mkmail(subject="Fwd: change", body="---------- Forwarded message ---------\nReduce the cap to 5%", mid="<a@x>"),
                 mkmail(subject="Re: hi", body="Thanks!\n> Reduce the cap to 5%", mid="<b@x>")])
    assert len(versions(r)) == 1


# ------------------------------------------------------------------ learning
def test_multiplier_bounds_neutral_until_three_observations():
    assert multiplier(D(30), D(3), D(2)) == D("1.0")
    assert D("1.0") < multiplier(D(30), D(3), D(3)) <= D("1.2")
    assert D("0.7") <= multiplier(D(3), D(300), D(50)) < D("1.0")
    assert multiplier(D(3), D(3), D(10)) == D("1.0")
    assert D("1.19") < multiplier(D(10 ** 6), D(1), D(10)) <= D("1.2") and D("0.7") <= multiplier(D(1), D(10 ** 6), D(10)) < D("0.71")


@pytest.mark.parametrize("ret,want", [("0.5", 1), ("-0.5", 0), ("0.05", D("0.5")), ("-0.05", D("0.5")), ("0.10", 1), ("-0.10", 0)])
def test_outcome_metric_is_predeclared_with_a_noise_band(ret, want):
    assert success_value(D(ret)) == D(want)


NAMES = {"AAPL": "Apple Inc.", "MSFT": "Microsoft Corporation", "NVDA": "NVIDIA Corporation"}
_pid = [100]


def make_closed(r, repo, ing, sym, exit_px, source="wire", extra_source=None):
    _pid[0] += 1
    name = NAMES[sym]
    body = "%s announced on Tuesday that its board approved a new $110 billion share repurchase program, the largest in company history." % name
    ev = "its board approved a new $110 billion share repurchase program"
    pub = r.clock.now() - timedelta(minutes=20)
    ing.ingest([item(source_id=source, provider_id="p%d" % _pid[0], url="https://w.example.com/%d" % _pid[0], title="%s buyback news %d" % (name, _pid[0]),
                     body=body, symbols_hint=(sym,), published_at=pub, publisher=source)])
    if extra_source:
        ing.ingest([item(source_id=extra_source, provider_id="q%d" % _pid[0], url="https://x.example.com/%d" % _pid[0], title="%s buyback news %d" % (name, _pid[0]),
                         body=body + " Filed.", symbols_hint=(sym,), published_at=pub + timedelta(minutes=2), publisher=extra_source)])
    engine(r, good_json(evidence_excerpt=ev, company_named=name)).evaluate_pending()
    from anchorline.pipeline import EntryEngine
    ee = EntryEngine(r.store, r.clock, r.tm, r.risk, r.quotes(), fetcher())
    assert ee.enter_best()[0][1] == "entered"
    r.broker.match_marketable()
    r.tm.reconcile()
    tid = repo.signals("entered")[-1]["trade_id"]
    r.broker.set_price(sym, str(exit_px))
    repo.exit_request_add(r.clock.now(), tid, "thesis_invalidated", None)
    r.exits.run(r.quotes(exit_px))
    r.broker.match_marketable()
    r.tm.reconcile()
    assert r.store.all_trades()[tid - 1]["state"] == "closed"
    return tid


def learn_rig():
    r, repo, ing = setup()
    repo.upsert_source("regional", "Regional Wire", "licensed_news")
    return r, repo, ing, LearningUpdater(r.store, r.clock), PhaseCRepo(r.store)


def test_closed_trade_updates_source_once_with_full_audit_trail():
    r, repo, ing, lu, pc = learn_rig()
    tid = make_closed(r, repo, ing, "AAPL", 105)
    assert lu.update_closed() == [tid]
    o = pc.outcome(tid)
    assert o["success"] == "1" and o["benchmark"] == "unavailable" and D(o["ret_pct"]) > D("4")
    s = pc.get_stats("wire")
    assert D(s["alpha"]) == D(4) and D(s["beta"]) == D(3) and s["n_trades"] == 1
    h = pc.history()
    assert len(h) == 1 and h[0]["role"] == "primary" and "held neutral" in h[0]["reason"] and h[0]["before_mult"] == "1.0"
    assert lu.multiplier_for("wire") == 1.0  # still neutral: one observation is weak evidence


def test_replay_and_double_reconcile_give_one_completed_trade_and_one_learning_update():
    r, repo, ing, lu, pc = learn_rig()
    make_closed(r, repo, ing, "AAPL", 105)
    for _ in range(3):
        r.tm.reconcile()
        lu.update_closed()
    assert r.store.completed_count() == 1 and len(pc.history()) == 1 and D(pc.get_stats("wire")["alpha"]) == D(4)


def test_repeatedly_losing_source_gets_bounded_lower_weight_with_sample_count():
    r, repo, ing, lu, pc = learn_rig()
    for sym in ("AAPL", "MSFT", "NVDA"):
        make_closed(r, repo, ing, sym, 95)
    lu.update_closed()
    s = pc.get_stats("wire")
    assert s["n_trades"] == 3 and D(s["n_obs"]) == D(3) and D(s["beta"]) == D(6)
    m = lu.multiplier_for("wire")
    assert 0.7 <= m < 1.0 and m == pytest.approx(0.9)
    last = pc.history()[-1]
    assert D(last["before_mult"]) == D("1.0") and D(last["after_mult"]) < D("1.0") and last["n_obs"] == "3"


def test_noise_band_outcome_counts_half_and_half():
    r, repo, ing, lu, pc = learn_rig()
    tid = make_closed(r, repo, ing, "AAPL", 100)
    lu.update_closed()
    assert pc.outcome(tid)["success"] == "0.5" and D(pc.get_stats("wire")["alpha"]) == D("3.5")


def test_corroborating_source_gets_fractional_credit_and_syndicated_copy_none():
    r, repo, ing, lu, pc = learn_rig()
    make_closed(r, repo, ing, "AAPL", 105, extra_source="regional")
    lu.update_closed()
    a, b = pc.get_stats("wire"), pc.get_stats("regional")
    assert D(a["alpha"]) == D(3) + D("0.7") and D(b["alpha"]) == D(3) + D("0.3")
    assert {h["role"] for h in pc.history()} == {"primary", "corroborating"}


def test_trade_without_signal_or_with_deadline_breach_is_excluded_not_learned():
    r, repo, ing, lu, pc = learn_rig()
    tid = r.enter()
    r.broker.set_price("AAPL", "105")
    repo.exit_request_add(r.clock.now(), tid, "thesis_invalidated", None)
    r.exits.run(r.quotes("105")); r.broker.match_marketable(); r.tm.reconcile()
    lu.update_closed()
    assert pc.outcome(tid)["excluded_reason"] == "no_signal_recorded" and pc.all_stats() == []


# ------------------------------------------------------------------ costs
def test_unknown_cost_is_never_zero():
    r = Rig()
    led = CostLedger(r.store, r.clock)
    led.record_llm("m", 1000, 500, PriceTable())
    row = PhaseCRepo(r.store).costs()[0]
    assert row["kind"] == "unknown" and row["amount_usd"] is None and "1000 in, 500 out" in row["note"]
    d = led.daily([et(12, 15, 12).date()])[0]
    txt = describe_day(d)
    assert d["status"] == "partial" and "UNKNOWN" in txt and "lower bound" in txt
    assert describe_day(led.daily([et(12, 16, 12).date()])[0]).startswith("UNKNOWN (no cost events")


def test_measured_llm_cost_uses_published_price_and_is_idempotent():
    r = Rig()
    led = CostLedger(r.store, r.clock)
    p = PriceTable("v1", D("3"), D("15"))
    assert led.record_llm("m", 1000, 500, p, ref="c1") and not led.record_llm("m", 1000, 500, p, ref="c1")
    d = led.daily([et(12, 15, 12).date()])[0]
    assert d["measured"] == D("0.0105") and d["status"] == "complete" and "$0.0105 measured" in describe_day(d)
    assert led.record_llm("m", None, None, p, ref="c2") and led.daily([et(12, 15, 12).date()])[0]["status"] == "partial"


def test_ledger_refuses_invented_amounts():
    r = Rig()
    led = CostLedger(r.store, r.clock)
    with pytest.raises(ValueError):
        led.record("x", "api", "measured")
    with pytest.raises(Exception):
        r.store._x("INSERT INTO cost_event(ts,day,provider,category,kind,amount_usd) VALUES ('t','d','p','c','unknown','0')")


def test_hosting_allocation_method_and_free_tier_rule():
    r = Rig()
    led = CostLedger(r.store, r.clock)
    led.record_hosting_day(et(12, 15, 12).date(), "host", D("31"))
    led.record_hosting_day(et(12, 16, 12).date(), "host2", None)
    led.record_hosting_day(et(12, 17, 12).date(), "host3", None, free_tier_verified=True)
    rows = {c["day"]: c for c in PhaseCRepo(r.store).costs()}
    assert (rows["2026-12-15"]["kind"], rows["2026-12-15"]["amount_usd"]) == ("estimated", "1.0000")
    assert rows["2026-12-16"]["kind"] == "unknown" and (rows["2026-12-17"]["kind"], rows["2026-12-17"]["amount_usd"]) == ("measured", "0")
    led.record_hosting_day(et(12, 15, 12).date(), "host", D("31"))
    assert len(PhaseCRepo(r.store).costs()) == 3  # same day/provider is not double counted


def test_signal_engine_records_llm_cost_for_every_call():
    r, repo, ing = setup()
    ing.ingest([item()])
    led = CostLedger(r.store, r.clock)
    from anchorline.extract import ExtractorReply, FakeExtractor
    from anchorline.pipeline import SignalEngine
    ex = FakeExtractor(ExtractorReply(good_json(), "model-x", 2000, 400))
    SignalEngine(r.store, r.clock, ex, lambda s: MKT, ledger=led, prices=PriceTable("v1", D("1"), D("5"))).evaluate_pending()
    c = PhaseCRepo(r.store).costs()
    assert len(c) == 1 and c[0]["kind"] == "measured" and D(c[0]["amount_usd"]) == D("0.004")


def test_price_table_from_env():
    p = PriceTable.from_env({"LLM_PRICE_VERSION": "2026-12", "LLM_PRICE_IN_PER_MTOK": "3", "LLM_PRICE_OUT_PER_MTOK": "oops"})
    assert p.version == "2026-12" and p.i == D(3) and p.o is None


# ------------------------------------------------------------------ report + dashboard
def test_report_shows_policy_change_learning_and_costs():
    r, mgr, pr, mb = proc_rig()
    r.store.insert_snapshot(r.clock.now(), r.broker.get_account(), [])
    add(r, "c", "Reduce the per-stock cap to 5%.")
    pr.process_pending()
    PhaseCRepo(r.store).put_stats("wire", D(4), D(3), D(1), 1, "learn-v1", r.clock.now())
    CostLedger(r.store, r.clock).record_llm("m", 100, 100, PriceTable())
    r.at(et(12, 16, 9, 0))
    r.store.insert_snapshot(r.clock.now(), r.broker.get_account(), [])
    t = build_report(r.store, et(12, 16, 9).date(), r.clock.now(), True).text
    assert "Active policy version: 2" in t and "max position pct 10 -> 5" in t
    assert "Source wire: reliability 0.57" in t and "held neutral until 3" in t
    assert "UNKNOWN" in t and "1 item(s) UNKNOWN" in t


def test_dashboard_shows_versions_sources_and_email_audit_without_bodies():
    r, mgr, pr, mb = proc_rig()
    r.store.insert_snapshot(r.clock.now(), r.broker.get_account(), [])
    add(r, "Cap change", "BODYMARKER reduce the per-stock cap to 5%.")
    pr.process_pending()
    from fastapi.testclient import TestClient
    from test_dashboard import TK, auth
    c = TestClient(create_app(r.store, r.clock, auth=auth()), follow_redirects=False)
    t = c.get("/karthik", headers={"Authorization": "Bearer " + TK}).text
    assert "Policy versions" in t and "max position pct: 10 to 5" in t and "Email audit" in t and "policy_applied" in t
    assert "Source reliability" in t and "BODYMARKER" not in t


def test_subject_line_is_context_only_but_can_carry_a_clear_change():
    assert parse_policy_email("Cap change", "Reduce the per-stock cap to 5%.").changes == {"max_position_pct": D("5")}
    assert not parse_policy_email("Cap change", "See you soon").issues
    assert parse_policy_email("Pause new entries", "Thanks").changes == {"paused": True}


def test_one_clear_change_plus_one_ambiguous_change_applies_nothing():
    r, mgr, pr, mb = proc_rig()
    mid = add(r, "c", "Reduce the per-stock cap to 5%. Also set the cash reserve to $5,000.")
    pr.process_pending()
    assert status_of(r, mid) == "policy_clarification" and len(versions(r)) == 1 and r.risk.policy.max_position_pct == D("10")


def test_learning_guard_rejects_a_direct_replay_of_the_same_trade():
    r, repo, ing, lu, pc = learn_rig()
    tid = make_closed(r, repo, ing, "AAPL", 105)
    t = r.store.all_trades()[tid - 1]
    assert lu._one(t) is True
    before = pc.get_stats("wire")
    assert lu._one(t) is False  # same lifecycle again: no second update
    assert pc.get_stats("wire") == before and len(pc.history()) == 1
