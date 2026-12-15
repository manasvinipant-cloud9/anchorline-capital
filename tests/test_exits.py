from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D

from anchorline.exits import ExitManager
from anchorline.policy import Policy
from anchorline.risk import CircuitBreaker, RiskEngine
from helpers import Rig, et


def exit_orders(r, tid):
    return r.store.orders_for_trade(tid, "exit")


def test_no_exit_before_liquidation_window_on_deadline_day():
    r = Rig()
    tid = r.enter()  # Tue 15 Dec -> deadline Thu 17 Dec
    r.at(et(12, 17, 14, 59))
    assert r.exits.run(r.quotes()) == []
    assert exit_orders(r, tid) == []


def test_liquidation_starts_60_min_before_close_on_deadline_day():
    r = Rig()
    tid = r.enter()
    r.at(et(12, 17, 15, 0))
    assert r.exits.run(r.quotes()) == [(tid, "deadline", "submitted")]
    o = exit_orders(r, tid)[0]
    assert o["side"] == "sell" and D(o["qty"]) == 80 and D(o["limit_price"]) == D("99.95")
    assert r.store.get_trade(tid)["state"] == "exit_pending"


def test_exit_fills_and_trade_closes():
    r = Rig()
    tid = r.enter()
    r.at(et(12, 17, 15, 0))
    r.exits.run(r.quotes())
    r.broker.match_marketable()
    r.broker.set_price("AAPL", "100")
    r.tm.reconcile()
    assert r.store.get_trade(tid)["state"] == "closed"
    assert r.store.get_trade(tid)["close_reason"] == "deadline"


def test_waiting_then_escalation_with_cancel_and_lower_limit():
    r = Rig()
    tid = r.enter()
    r.at(et(12, 17, 15, 0))
    r.exits.run(r.quotes())
    r.at(et(12, 17, 15, 1))
    assert r.exits.run(r.quotes())[0][2] == "waiting"
    assert len(exit_orders(r, tid)) == 1  # no duplicate sell while one is live
    r.at(et(12, 17, 15, 3))
    assert r.exits.run(r.quotes())[0][2] == "submitted"
    os_ = exit_orders(r, tid)
    assert [o["stage"] for o in os_] == [0, 1]
    assert D(os_[1]["limit_price"]) < D(os_[0]["limit_price"])
    assert os_[0]["status"] == "canceled"


def test_escalation_state_survives_restart():
    r = Rig()
    tid = r.enter()
    r.at(et(12, 17, 15, 0))
    r.exits.run(r.quotes())
    r.at(et(12, 17, 15, 3))
    fresh = ExitManager(r.tm)  # new process, same DB
    fresh.run(r.quotes())
    assert [o["stage"] for o in exit_orders(r, tid)] == [0, 1]


def test_final_ten_minutes_jump_to_most_aggressive_stage():
    r = Rig()
    tid = r.enter()
    r.at(et(12, 17, 15, 51))
    r.exits.run(r.quotes())
    assert exit_orders(r, tid)[0]["stage"] == len(r.exits.ladder) - 1


def test_pilot_end_liquidates_everything_on_18_dec():
    r = Rig(when=et(12, 18, 10, 0))
    tid = r.enter()  # entered on the last day
    r.at(et(12, 18, 14, 59))
    assert r.exits.run(r.quotes()) == []
    r.at(et(12, 18, 15, 0))
    assert r.exits.run(r.quotes()) == [(tid, "deadline", "submitted")]


def test_thursday_entry_is_capped_to_friday_pilot_end():
    r = Rig(when=et(12, 17, 10, 0))
    tid = r.enter()
    assert r.store.get_trade(tid)["deadline_session"] == "2026-12-18"


def test_overdue_position_exits_immediately_and_records_breach_once():
    r = Rig()
    tid = r.enter()  # deadline 17 Dec
    r.at(et(12, 18, 10, 0))  # a session later: overdue
    res = r.exits.run(r.quotes())
    assert res == [(tid, "deadline_overdue", "submitted")]
    r.exits.run(r.quotes())
    assert len(r.store.incidents("deadline_breach")) == 1


def test_halt_or_closed_market_defers_and_records_unresolved_breach():
    r = Rig()
    tid = r.enter()
    r.at(et(12, 17, 16, 30))  # after the deadline close; position still held
    res = r.exits.run(r.quotes())
    assert res == [(tid, "deadline", "deferred")]
    assert len(r.store.incidents("deadline_breach")) == 1
    assert exit_orders(r, tid) == []
    r.at(et(12, 18, 9, 31))  # next session: retried
    assert r.exits.run(r.quotes())[0][2] == "submitted"


def test_exits_not_blocked_by_breaker_pause_or_entries_disabled():
    r = Rig()
    tid = r.enter()
    br = CircuitBreaker()
    br.trip("stale_market_data")
    r.risk.breaker = br
    r.risk.set_policy(replace(r.policy, entries_enabled=False, paused=True))
    r.at(et(12, 17, 15, 0))
    assert r.exits.run(r.quotes())[0][2] == "submitted"


def test_missing_quote_falls_back_to_last_price_and_is_audited():
    r = Rig()
    tid = r.enter()
    r.at(et(12, 17, 15, 0))
    r.exits.run(lambda sym: None)
    assert exit_orders(r, tid)
    assert r.store.audit_events("exit_quote_fallback")


def test_open_entry_order_is_canceled_before_liquidation():
    r = Rig()
    tid = r.enter(fill=False)
    r.broker.fill_order("e1", qty=40)  # partial; remainder still working
    r.tm.reconcile()
    r.at(et(12, 17, 15, 0))
    r.exits.run(r.quotes())
    assert r.store.get_order("e1")["status"] == "canceled"
    assert D(exit_orders(r, tid)[0]["qty"]) == 40


def test_shortened_max_hold_from_policy_applies_to_existing_position():
    r = Rig()
    tid = r.enter()  # 15 Dec, stored deadline 17 Dec
    r.risk.set_policy(replace(r.policy, max_hold_days=2))  # now 16 Dec
    r.at(et(12, 16, 15, 0))
    assert r.exits.run(r.quotes()) == [(tid, "deadline", "submitted")]


def test_stop_loss_and_take_profit_triggers():
    r = Rig(policy=Policy(entries_enabled=True, stop_loss_pct=D("3"), take_profit_pct=D("5")))
    tid = r.enter()
    r.at(et(12, 15, 11, 0))
    r.broker.set_price("AAPL", "98")
    assert r.exits.run(r.quotes("98")) == []  # -2%: inside the band
    r.broker.set_price("AAPL", "96")
    assert r.exits.run(r.quotes("96")) == [(tid, "stop_loss", "submitted")]


def test_over_cap_partial_exit_keeps_trade_open():
    r = Rig()
    tid = r.enter()
    r.broker.set_price("AAPL", "130")  # 80 sh = $10.4k of ~$102.4k equity => over 10%
    r.at(et(12, 15, 11, 0))
    res = r.exits.run(r.quotes("130"))
    assert res == [(tid, "over_cap", "submitted")]
    o = exit_orders(r, tid)[0]
    assert 0 < D(o["qty"]) < 80
    assert r.store.get_trade(tid)["state"] == "open"


def test_quarantined_position_is_never_sold_with_invented_reason():
    r = Rig()
    r.broker.seed_position("NVDA", 5, "100")
    r.at(et(12, 17, 15, 0))
    assert r.exits.run(r.quotes()) == []
    assert [q["symbol"] for q in r.store.quarantine_list()] == ["NVDA"]
