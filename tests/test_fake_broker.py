from decimal import Decimal as D

import pytest

from anchorline.broker import BrokerError, BrokerTimeout, DuplicateOrderError
from anchorline.fake_broker import FakeBroker


def mk():
    b = FakeBroker(cash=D("100000"))
    b.set_price("AAPL", "100")
    return b


def test_buy_fill_updates_cash_and_position():
    b = mk()
    b.submit_limit_order("c1", "AAPL", "buy", D(10), D("100"))
    b.fill_order("c1")
    assert b.get_account().cash == D("99000")
    assert b.get_positions()[0].qty == D(10)
    assert b.get_account().equity == D("100000")


def test_buying_power_exceeds_cash():
    a = mk().get_account()
    assert a.buying_power > a.cash


def test_duplicate_client_id_rejected():
    b = mk()
    b.submit_limit_order("c1", "AAPL", "buy", D(1), D("100"))
    with pytest.raises(DuplicateOrderError):
        b.submit_limit_order("c1", "AAPL", "buy", D(1), D("100"))


def test_timeout_after_accept_recovers_by_client_id_no_duplicate():
    b = mk()
    b.fail_next("submit_limit_order", "timeout_after")
    with pytest.raises(BrokerTimeout):
        b.submit_limit_order("c1", "AAPL", "buy", D(5), D("100"))
    found = b.get_order_by_client_id("c1")
    assert found is not None and found.status == "accepted"
    assert len(b.list_open_orders()) == 1


def test_timeout_before_delivery_leaves_no_order():
    b = mk()
    b.fail_next("submit_limit_order", "timeout_before")
    with pytest.raises(BrokerTimeout):
        b.submit_limit_order("c1", "AAPL", "buy", D(5), D("100"))
    assert b.get_order_by_client_id("c1") is None


def test_partial_fill_then_cancel_keeps_true_exposure():
    b = mk()
    o = b.submit_limit_order("c1", "AAPL", "buy", D(10), D("100"))
    b.fill_order("c1", qty=4)
    b.cancel_order(o.broker_order_id)
    assert b.get_order_by_client_id("c1").status == "canceled"
    assert b.get_positions()[0].qty == D(4)
    assert b.get_account().cash == D("99600")
    assert b.list_open_orders() == []


def test_sell_closes_position_and_realizes_cash():
    b = mk()
    b.submit_limit_order("c1", "AAPL", "buy", D(10), D("100"))
    b.fill_order("c1")
    b.set_price("AAPL", "110")
    b.submit_limit_order("c2", "AAPL", "sell", D(10), D("110"))
    b.match_marketable()
    assert b.get_positions() == []
    assert b.get_account().cash == D("100100")


def test_cannot_sell_more_than_held():
    b = mk()
    b.submit_limit_order("c1", "AAPL", "sell", D(1), D("100"))
    with pytest.raises(BrokerError):
        b.fill_order("c1")


def test_generic_error_injection():
    b = mk()
    b.fail_next("get_account", "error")
    with pytest.raises(BrokerError):
        b.get_account()
    assert b.get_account().cash == D("100000")  # fault is one-shot


def test_fills_listed_with_unique_ids():
    b = mk()
    b.submit_limit_order("c1", "AAPL", "buy", D(10), D("100"))
    b.fill_order("c1", qty=3)
    b.fill_order("c1", qty=7)
    ids = [f.execution_id for f in b.list_fills()]
    assert len(ids) == 2 and len(set(ids)) == 2
