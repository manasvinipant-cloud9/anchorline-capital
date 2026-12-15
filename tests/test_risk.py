import threading
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

import pytest

from anchorline.fake_broker import FakeBroker
from anchorline.policy import Policy, PolicyError
from anchorline.risk import CircuitBreaker, Quote, RiskEngine

NOW = datetime(2026, 12, 15, 15, 0, tzinfo=timezone.utc)
ON = Policy(entries_enabled=True)


def q(px="100", spread="0.10", age=1):
    px = D(px)
    return Quote(px - D(spread) / 2, px + D(spread) / 2, NOW - timedelta(seconds=age))


def buy(eng, b, sym="AAPL", px="100", cid="c1", quote=None, **kw):
    return eng.evaluate_buy(sym, D(px), quote or q(px), b.get_account(), b.get_positions(),
                            b.list_open_orders(), NOW, cid, **kw)


def mkb(cash="100000"):
    b = FakeBroker(cash=D(cash))
    for s in ("AAPL", "MSFT", "NVDA"):
        b.set_price(s, "100")
    return b


# ---- policy -------------------------------------------------------------
@pytest.mark.parametrize("kw", [
    {"max_position_pct": D("15")}, {"max_hold_days": 5}, {"max_hold_days": 0},
    {"target_position_pct": D("11")}, {"cash_reserve_pct": D("0")},
])
def test_policy_cannot_exceed_immutables(kw):
    with pytest.raises(PolicyError):
        Policy(**kw)


def test_policy_can_be_tightened():
    p = Policy(max_position_pct=D("5"), target_position_pct=D("5"), max_hold_days=2, cash_reserve_pct=D("15"))
    assert p.max_position_pct == 5


# ---- sizing -------------------------------------------------------------
def test_default_policy_blocks_entries():
    d = buy(RiskEngine(Policy()), mkb())
    assert not d.approved and d.reason == "entries_disabled"


def test_sizes_to_target_weight_8pct():
    d = buy(RiskEngine(ON), mkb())
    assert d.approved and d.qty == 80 and d.notional == D("8000")


def test_never_above_10pct_even_if_target_set_high():
    eng = RiskEngine(Policy(entries_enabled=True, target_position_pct=D("10")))
    d = buy(eng, mkb())
    assert d.approved and d.notional <= D("10000")


def test_buying_power_ignored_cash_decides():
    b = mkb("100000")
    b.seed_position("MSFT", 940, "100")  # leaves ~$6k cash, buying power 4x
    d = buy(RiskEngine(ON), b)
    acct = b.get_account()
    assert acct.buying_power > acct.cash * 3
    # E=100k, buffer 5k -> only ~1k usable of 6k cash
    assert d.approved is False or d.notional <= acct.cash - D("5000")


def test_existing_9k_exposure_rejects_or_stays_under_cap():
    b = mkb()
    b.seed_position("AAPL", 90, "100")  # $9k, 9%
    eng = RiskEngine(Policy(entries_enabled=True, target_position_pct=D("10")))
    d = buy(eng, b, px="100")
    assert not d.approved and d.reason == "already_held_or_pending"
    headroom = eng.evaluate_with_existing_exposure("AAPL", D("100"), b.get_account(), b.get_positions(), [])
    assert headroom == D("1000")  # a $2k add can only ever be resized to <= $1k


def test_cash_buffer_preserved():
    b = mkb("100000")
    b.seed_position("MSFT", 900, "100")
    b.seed_position("NVDA", 50, "100")  # cash ~5k = exactly the 5% buffer
    d = buy(RiskEngine(ON), b)
    assert not d.approved and d.reason == "insufficient_cash"


# ---- atomic reservations -------------------------------------------------
def test_simultaneous_candidates_cannot_overspend():
    b = mkb("100000")
    b.seed_position("MSFT", 850, "100")  # cash 15k, buffer 5k -> ~9.98k usable
    eng = RiskEngine(ON)
    ds = [buy(eng, b, sym=s, cid="c" + s) for s in ("AAPL", "NVDA")]
    approved = [d for d in ds if d.approved]
    assert len(approved) == 1 or sum(d.notional for d in approved) <= D("10000")
    assert sum(d.notional for d in approved) <= b.get_account().cash - D("5000")


def test_threaded_candidates_only_fit_once():
    b = mkb("100000")
    for s in ("S%d" % i for i in range(6)):
        b.set_price(s, "100")
    b.seed_position("MSFT", 880, "100")  # cash 12k -> ~6.98k usable: room for one 80-share? no: 6.9k
    eng = RiskEngine(ON)
    acct, pos, orders = b.get_account(), b.get_positions(), b.list_open_orders()
    out, lock = [], threading.Lock()

    def go(i):
        d = eng.evaluate_buy("S%d" % i, D("100"), q(), acct, pos, orders, NOW, "c%d" % i)
        with lock:
            out.append(d)

    ts = [threading.Thread(target=go, args=(i,)) for i in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    total = sum(d.notional for d in out if d.approved)
    assert total <= acct.cash - acct.equity * D("0.05")
    assert sum(1 for d in out if d.approved) == 1


def test_reservation_released_when_order_visible_no_double_count():
    b = mkb()
    eng = RiskEngine(ON)
    d = buy(eng, b, cid="c1")
    assert d.approved and len(eng.reservations) == 1
    o = b.submit_limit_order("c1", "AAPL", "buy", d.qty, d.limit_price)
    d2 = buy(eng, b, sym="MSFT", cid="c2")  # c1 now visible via broker open orders
    assert d2.approved
    assert d2.components["reserved"] == o.qty * o.limit_price  # counted once


def test_release_frees_cash():
    b = mkb("100000")
    b.seed_position("MSFT", 850, "100")
    eng = RiskEngine(ON)
    d1 = buy(eng, b, sym="AAPL", cid="a")
    d2 = buy(eng, b, sym="NVDA", cid="b")
    assert d1.approved and d1.notional == D("8000")
    assert d2.notional < D("2000")  # second candidate only gets what is left
    assert buy(eng, b, sym="NVDA", cid="b2").reason == "already_held_or_pending"  # still reserved
    eng.release("a")
    eng.release("b")
    d3 = buy(eng, b, sym="NVDA", cid="b2")
    assert d3.notional == D("8000")  # released cash is available again


def test_duplicate_client_id_rejected():
    b, eng = mkb(), RiskEngine(ON)
    assert buy(eng, b, cid="x").approved
    assert buy(eng, b, sym="MSFT", cid="x").reason == "duplicate_client_order_id"


def test_pending_buy_counts_against_symbol_and_cash():
    b, eng = mkb(), RiskEngine(ON)
    b.submit_limit_order("p1", "AAPL", "buy", D(80), D("100"))
    assert buy(eng, b, sym="AAPL", cid="c2").reason == "already_held_or_pending"


# ---- gates ---------------------------------------------------------------
@pytest.mark.parametrize("quote,reason", [
    (Quote(D("0"), D("100"), NOW), "invalid_quote"),
    (Quote(D("101"), D("100"), NOW), "invalid_quote"),
    (Quote(D("99"), D("101"), NOW - timedelta(seconds=120)), "stale_or_future_quote"),
    (Quote(D("99"), D("101"), NOW + timedelta(seconds=60)), "stale_or_future_quote"),
    (Quote(D("98"), D("102"), NOW), "spread_too_wide"),
])
def test_quote_gates(quote, reason):
    assert buy(RiskEngine(ON), mkb(), quote=quote).reason == reason


def test_limit_far_above_ask_rejected():
    assert buy(RiskEngine(ON), mkb(), px="103", quote=q("100")).reason == "limit_too_far_above_ask"


def test_market_closed_paused_blocked_and_allowlist():
    b = mkb()
    assert buy(RiskEngine(ON), b, market_open=False).reason == "market_closed"
    assert buy(RiskEngine(replace(ON, paused=True)), b).reason == "paused"
    assert buy(RiskEngine(replace(ON, blocked_symbols=frozenset({"AAPL"}))), b).reason == "symbol_not_allowed"
    assert buy(RiskEngine(replace(ON, allowed_symbols=frozenset({"MSFT"}))), b).reason == "symbol_not_allowed"


def test_daily_loss_halt():
    b = mkb()
    d = buy(RiskEngine(ON), b, day_start_equity=D("103000"))  # equity 100k is down 2.9%
    assert d.reason == "daily_loss_halt"


def test_circuit_breaker_blocks_entries_not_exits():
    b = mkb()
    b.seed_position("AAPL", 80, "100")
    br = CircuitBreaker(max_consecutive_errors=2)
    eng = RiskEngine(ON, br)
    br.record_error()
    br.record_error()
    assert buy(eng, b, sym="MSFT").reason == "circuit_breaker:repeated_errors"
    assert eng.evaluate_sell("AAPL", D(80), b.get_positions(), []).approved
    br.record_success()
    assert buy(eng, b, sym="MSFT").approved


def test_manual_breaker_stale_data():
    br = CircuitBreaker()
    br.trip("stale_market_data")
    assert buy(RiskEngine(ON, br), mkb()).reason == "circuit_breaker:stale_market_data"


def test_recheck_before_submit_blocks_after_conditions_change():
    b, eng = mkb(), RiskEngine(ON)
    d = buy(eng, b)
    assert d.approved
    stale = Quote(D("99.95"), D("100.05"), NOW - timedelta(seconds=300))
    r = eng.recheck_before_submit(d, stale, b.get_account(), b.get_positions(), [], NOW)
    assert not r.approved and r.reason == "stale_or_future_quote"
    assert eng.reservations == []  # reservation released on failure


def test_recheck_passes_when_unchanged():
    b, eng = mkb(), RiskEngine(ON)
    d = buy(eng, b)
    r = eng.recheck_before_submit(d, q(), b.get_account(), b.get_positions(), [], NOW)
    assert r.approved and len(eng.reservations) == 1


# ---- sells and over-cap exits -------------------------------------------
def test_cannot_sell_more_than_available_after_pending_sell():
    b, eng = mkb(), RiskEngine(ON)
    b.seed_position("AAPL", 10, "100")
    b.submit_limit_order("s1", "AAPL", "sell", D(6), D("100"))
    assert not eng.evaluate_sell("AAPL", D(6), b.get_positions(), b.list_open_orders()).approved
    assert eng.evaluate_sell("AAPL", D(4), b.get_positions(), b.list_open_orders()).approved


def test_equity_falls_position_over_cap_triggers_corrective_exit_no_adds():
    b, eng = mkb("100000"), RiskEngine(ON)
    b.seed_position("AAPL", 100, "100")  # 10k
    b.seed_position("MSFT", 800, "100")  # 80k
    b.set_price("MSFT", "50")  # equity drops: 100k->60k; AAPL now 10k/60k = 16.7%
    acct = b.get_account()
    exits = eng.check_exposure(acct, b.get_positions(), b.list_open_orders())
    by = {e.symbol: e for e in exits}
    assert set(by) == {"AAPL", "MSFT"} and all(e.reason == "over_cap" for e in exits)
    assert by["AAPL"].exposure_pct > 10
    remaining = (D(100) - by["AAPL"].qty) * D(100)
    assert remaining <= acct.equity * D("0.10")
    assert buy(eng, b, sym="AAPL", cid="add").approved is False  # no additions


def test_lowered_cap_triggers_rebalance_exit():
    b = mkb()
    b.seed_position("AAPL", 80, "100")  # 8%
    eng = RiskEngine(Policy(entries_enabled=True, max_position_pct=D("5"), target_position_pct=D("5")))
    exits = eng.check_exposure(b.get_account(), b.get_positions(), [])
    assert exits and exits[0].qty == 30


def test_pending_sell_not_double_requested():
    b = mkb()
    b.seed_position("AAPL", 80, "100")
    eng = RiskEngine(Policy(entries_enabled=True, max_position_pct=D("5"), target_position_pct=D("5")))
    b.submit_limit_order("s1", "AAPL", "sell", D(30), D("100"))
    assert eng.check_exposure(b.get_account(), b.get_positions(), b.list_open_orders()) == []
