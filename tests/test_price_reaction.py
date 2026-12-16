from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

from types import SimpleNamespace

from anchorline.news_intel_store import NewsIntelRepo
from anchorline.price_reaction import AlpacaBars, Bar, compute_reaction, make_reaction_job, parse_bars
from helpers import Rig, et

T0 = datetime(2026, 12, 16, 15, 0, tzinfo=timezone.utc)  # 10:00 ET


def bars(prices, start=T0 - timedelta(minutes=75), vol=2000):
    return [Bar(start + timedelta(minutes=i), D(str(p)), D(str(p)), D(str(p)), D(str(p)), vol) for i, p in enumerate(prices)]


def flat_then(before, after, n_before=75, n_after=75):
    return bars([before] * n_before + [after] * n_after)


def test_measures_move_after_news_and_excess_over_benchmark():
    b = flat_then(100, 103)
    spy = flat_then(500, 501)
    r = compute_reaction(T0, b, spy, T0 + timedelta(hours=2))
    assert r.status == "ok" and r.after_60m_pct == D("3.00") and r.bench_after_60m_pct == D("0.20") and r.excess_60m_pct == D("2.80")
    assert r.pattern == "moved_after_news" and r.reaction_minutes == 0 and r.pre_pct == D("0.00")


def test_move_before_the_news_is_flagged_as_possibly_priced_in():
    prices = [100] * 15 + [102] * 60 + [102.1] * 75
    r = compute_reaction(T0, bars(prices), None, T0 + timedelta(hours=2))
    assert r.pattern == "moved_before_news" and r.pre_pct == D("2.00") and r.bench_after_60m_pct is None and r.excess_60m_pct is None


def test_pending_until_the_hour_is_complete_and_never_zero():
    r = compute_reaction(T0, flat_then(100, 101, n_after=20), None, T0 + timedelta(minutes=20))
    assert r.status == "pending" and r.after_60m_pct is None and r.after_15m_pct == D("1.00")


def test_no_bars_near_the_news_is_insufficient_not_zero():
    r = compute_reaction(T0, [], None, T0 + timedelta(hours=3))
    assert r.status == "insufficient_data" and r.after_60m_pct is None and r.volume_ratio is None
    stale = bars([100] * 10, start=T0 - timedelta(hours=5))
    assert compute_reaction(T0, stale, None, T0 + timedelta(hours=3)).status == "insufficient_data"


def test_volume_ratio_needs_enough_prior_volume():
    r = compute_reaction(T0, flat_then(100, 100.1), None, T0 + timedelta(hours=2))
    assert r.volume_ratio == D("1.00")
    r2 = compute_reaction(T0, bars([100] * 150, vol=1), None, T0 + timedelta(hours=2))
    assert r2.volume_ratio is None


def test_parse_bars_rejects_garbage_and_naive_times():
    assert parse_bars(None) is None and parse_bars("x") is None
    assert parse_bars({"bars": None}) == []
    good = {"t": "2026-12-16T15:00:00Z", "o": 1, "h": 1, "l": 1, "c": 1.5, "v": 10}
    assert len(parse_bars({"bars": [good, {"t": "2026-12-16T15:01:00", "o": 1, "h": 1, "l": 1, "c": 1}, {"t": "bad"}, 5]})) == 1


class Src:
    def __init__(self, data):
        self.data, self.calls = data, []

    def bars(self, sym, a, b):
        self.calls.append(sym)
        return self.data.get(sym)


def seed_event(r, sym="AAPL", pub=None):
    r.store._x("INSERT INTO source VALUES ('s','S','licensed_news',1)", ())
    pub = pub or (r.clock.now() - timedelta(hours=3)).astimezone(timezone.utc)
    r.store._x("INSERT INTO news_event(source_id,provider_id,canonical_url,original_url,title,publisher,published_at,first_seen_at,fetched_at,content_hash,body,symbol,status,syndicated,injection_flag) "
               "VALUES ('s','1','u','u','t','p',?,?,?,'h','b',?,'accepted',0,0)", (pub.isoformat(), pub.isoformat(), pub.isoformat(), sym))
    return pub


def test_job_records_observed_reaction_and_failed_fetch_is_retried_not_stored():
    r = Rig(et(12, 16, 13, 0))
    pub = seed_event(r)
    b = flat_then(100, 104)
    b = [Bar(x.t - (T0 - pub), x.o, x.h, x.l, x.c, x.v) for x in b]
    assert make_reaction_job(r.store, r.clock, Src({"AAPL": None}))() == "reactions=0 pending=0 skipped=1"
    assert NewsIntelRepo(r.store).reactions() == {}
    out = make_reaction_job(r.store, r.clock, Src({"AAPL": b, "SPY": [Bar(x.t, D(500), D(500), D(500), D(500), 9999) for x in b]}))()
    assert out == "reactions=1 pending=0 skipped=0"
    rx = list(NewsIntelRepo(r.store).reactions().values())[0]
    assert rx["status"] == "ok" and rx["after_60m_pct"] == "4.00" and rx["bench_after_60m_pct"] == "0.00" and rx["pattern"] == "moved_after_news"
    assert make_reaction_job(r.store, r.clock, Src({}))() == "reactions=0 pending=0 skipped=0"  # finished rows are not recomputed


def test_alpaca_bars_uses_allowed_host_get_only_and_returns_none_on_error():
    s = SimpleNamespace(alpaca_key_id="PKTESTKEY", alpaca_secret_key="testsecret")
    seen = []

    def t(method, url, headers, body, timeout):
        seen.append((method, url))
        return 200, {"bars": [{"t": "2026-12-16T15:00:00Z", "o": 1, "h": 1, "l": 1, "c": 1, "v": 5}]}
    ab = AlpacaBars(s, t)
    assert len(ab.bars("AAPL", T0, T0 + timedelta(hours=1))) == 1
    assert seen[0][0] == "GET" and seen[0][1].startswith("https://data.alpaca.markets/v2/stocks/AAPL/bars?")
    assert AlpacaBars(s, lambda *a: (500, None)).bars("AAPL", T0, T0) is None
    assert AlpacaBars(s, lambda *a: (_ for _ in ()).throw(TimeoutError())).bars("AAPL", T0, T0) is None
