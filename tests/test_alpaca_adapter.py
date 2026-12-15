import json
from decimal import Decimal as D

import pytest

from anchorline.alpaca_paper import AlpacaPaper
from anchorline.broker import BrokerError, BrokerTimeout, DuplicateOrderError
from anchorline.config import PaperGuardError, load_settings

SETTINGS = load_settings({"ALPACA_KEY_ID": "PKABCDEFGHIJ1234", "ALPACA_SECRET_KEY": "topsecretvalue"})
ORDER = {
    "id": "b1", "client_order_id": "c1", "symbol": "AAPL", "side": "buy", "qty": "10",
    "limit_price": "100.5", "status": "accepted", "filled_qty": "0", "filled_avg_price": None,
}


class T:
    def __init__(self, status=200, payload=None, exc=None):
        self.status, self.payload, self.exc, self.reqs = status, payload, exc, []

    def __call__(self, method, url, headers, body, timeout):
        self.reqs.append((method, url, headers, body))
        if self.exc:
            raise self.exc
        return self.status, self.payload


def test_requires_keys():
    with pytest.raises(PaperGuardError):
        AlpacaPaper(load_settings({}))


def test_account_parse_and_headers_and_host():
    t = T(payload={"equity": "100000", "cash": "99000.5", "buying_power": "400000", "status": "ACTIVE"})
    a = AlpacaPaper(SETTINGS, transport=t).get_account()
    assert a.cash == D("99000.5") and a.buying_power == D("400000")
    method, url, headers, _ = t.reqs[0]
    assert method == "GET" and url == "https://paper-api.alpaca.markets/v2/account"
    assert headers["APCA-API-KEY-ID"] == "PKABCDEFGHIJ1234"


def test_read_only_blocks_writes_without_network():
    t = T(payload=ORDER)
    b = AlpacaPaper(SETTINGS, read_only=True, transport=t)
    with pytest.raises(PaperGuardError):
        b.submit_limit_order("c1", "AAPL", "buy", D(10), D("100.5"))
    with pytest.raises(PaperGuardError):
        b.cancel_order("b1")
    assert t.reqs == []


def test_submit_payload_is_limit_day_order():
    t = T(payload=ORDER)
    o = AlpacaPaper(SETTINGS, read_only=False, transport=t).submit_limit_order(
        "c1", "AAPL", "buy", D(10), D("100.5")
    )
    method, url, _, body = t.reqs[0]
    sent = json.loads(body)
    assert method == "POST" and url.endswith("/v2/orders")
    assert sent == {
        "symbol": "AAPL", "qty": "10", "side": "buy", "type": "limit",
        "time_in_force": "day", "limit_price": "100.5", "client_order_id": "c1",
    }
    assert o.broker_order_id == "b1" and o.limit_price == D("100.5")


def test_duplicate_client_id_maps_to_duplicate_error():
    t = T(status=422, payload={"message": "client_order_id must be unique"})
    with pytest.raises(DuplicateOrderError):
        AlpacaPaper(SETTINGS, read_only=False, transport=t).submit_limit_order("c1", "AAPL", "buy", D(1), D(1))


def test_lookup_404_returns_none():
    t = T(status=404, payload={"message": "order not found"})
    assert AlpacaPaper(SETTINGS, transport=t).get_order_by_client_id("nope") is None


def test_timeout_is_ambiguous_error_type():
    t = T(exc=BrokerTimeout("slow"))
    with pytest.raises(BrokerTimeout):
        AlpacaPaper(SETTINGS, read_only=False, transport=t).submit_limit_order("c1", "AAPL", "buy", D(1), D(1))


def test_server_error_is_broker_error():
    with pytest.raises(BrokerError):
        AlpacaPaper(SETTINGS, transport=T(status=503, payload=None)).get_account()


def test_fills_and_clock_parse():
    fills = [{"id": "f1", "order_id": "b1", "symbol": "AAPL", "side": "buy", "qty": "10", "price": "100.1",
              "transaction_time": "2026-12-15T14:31:02.123456789Z"}]
    f = AlpacaPaper(SETTINGS, transport=T(payload=fills)).list_fills()[0]
    assert f.price == D("100.1") and f.time.year == 2026
    c = AlpacaPaper(SETTINGS, transport=T(payload={"timestamp": "2026-12-15T09:31:00-05:00", "is_open": True})).get_clock()
    assert c.is_open


def test_secret_never_in_repr_or_error():
    b = AlpacaPaper(SETTINGS, transport=T(status=401, payload={"message": "forbidden"}))
    assert "topsecretvalue" not in repr(b)
    with pytest.raises(BrokerError) as e:
        b.get_account()
    assert "topsecretvalue" not in str(e.value)
