import json
from decimal import Decimal as D

from anchorline.alpaca_data import AlpacaMarketData, day_start_equity
from anchorline.config import PaperGuardError, Settings
from helpers import Rig, et
import pytest

SNAP = {"latestQuote": {"ap": 331.86, "bp": 331.6, "t": "2026-12-15T13:44:08.132977208Z"}, "latestTrade": {"p": 331.7},
        "prevDailyBar": {"c": 338.5, "v": 1320482, "vw": 340.2}, "symbol": "AAPL"}


def md(payload=SNAP, status=200, log=None):
    def t(method, url, headers, body, timeout):
        if log is not None:
            log.append((method, url))
        return status, payload
    return AlpacaMarketData(Settings(alpaca_key_id="PKTEST", alpaca_secret_key="s"), transport=t)


def test_quote_and_context_from_real_shaped_snapshot():
    m = md()
    q = m.quote("AAPL")
    assert (q.bid, q.ask) == (D("331.6"), D("331.86")) and q.time.year == 2026
    c = m.context("AAPL")
    assert c.price == 331.7 and c.prev_close == 338.5 and c.volume_ratio is None
    assert 0.07 < c.spread_pct < 0.09 and c.dollar_volume == pytest.approx(1320482 * 340.2)


@pytest.mark.parametrize("payload", [{}, {"latestQuote": {"ap": 0, "bp": 1, "t": "2026-12-15T13:44:08Z"}}, {"latestQuote": {"ap": 1, "bp": 2, "t": "2026-12-15T13:44:08Z"}},
                                     {"latestQuote": {"ap": "x", "bp": 1, "t": "2026-12-15T13:44:08Z"}}])
def test_bad_or_crossed_quotes_are_none(payload):
    assert md(payload).quote("AAPL") is None


def test_http_error_gives_none_and_only_get_to_allowed_hosts_with_cache():
    assert md({}, status=500).quote("AAPL") is None and md({}, status=500).context("AAPL") is None
    log = []
    m = md(log=log)
    m.quote("AAPL"); m.context("AAPL")
    assert len(log) == 1 and log[0][0] == "GET" and log[0][1].startswith("https://data.alpaca.markets/") and "feed=iex" in log[0][1]


def test_asset_tradable_requires_active_tradable_us_equity():
    assert md({"tradable": True, "status": "active", "class": "us_equity"}).asset_tradable("AAPL")
    assert not md({"tradable": False, "status": "active", "class": "us_equity"}).asset_tradable("X")
    assert not md({"tradable": True, "status": "inactive", "class": "us_equity"}).asset_tradable("X")
    assert not md({"tradable": True, "status": "active", "class": "crypto"}).asset_tradable("X")
    assert not md({}, status=404).asset_tradable("X")


def test_day_start_equity_is_first_snapshot_of_the_new_york_day():
    r = Rig(et(12, 15, 9, 0))
    f = day_start_equity(r.store, r.clock)
    assert f() is None
    r.store.insert_snapshot(r.clock.now(), r.broker.get_account(), [])
    r.broker.cash = D("99000")
    r.store.insert_snapshot(r.clock.now(), r.broker.get_account(), [])
    assert f() == D("100000")
