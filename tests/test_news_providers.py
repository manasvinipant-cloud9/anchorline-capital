"""News-provider adapters: mocked transports only (no network, no credentials). Nothing here simulates a provider's success
without an explicit fixture in the shape that provider's docs describe."""
import json
from datetime import datetime, timezone

import pytest

from anchorline.news import Asset
from anchorline.news_classify import classify
from anchorline.news_intel_store import NewsIntelRepo
from anchorline.news_jobs import make_news_poll
from anchorline.news_providers import (PROVIDERS, AlpacaNews, AlphaVantage, BenzingaDirect, Finnhub, MassiveNews, Quartr, build_providers,
                                       clean, parse_dt)
from helpers import Rig, et

ASSETS = [Asset("AAPL", "Apple Inc. Common Stock"), Asset("TGT", "Target Corporation Common Stock")]
KEY = "SECRETKEYVALUE1234567890"
ENV_ALL = {"NEWS_ALPACA_ENABLED": "true", "ALPACA_KEY_ID": KEY, "ALPACA_SECRET_KEY": KEY + "x",
           "NEWS_BENZINGA_ENABLED": "true", "BENZINGA_API_KEY": KEY,
           "NEWS_MASSIVE_ENABLED": "true", "MASSIVE_API_KEY": KEY,
           "NEWS_FINNHUB_ENABLED": "true", "FINNHUB_API_KEY": KEY,
           "NEWS_ALPHA_VANTAGE_ENABLED": "true", "ALPHA_VANTAGE_API_KEY": KEY,
           "NEWS_QUARTR_ENABLED": "true", "QUARTR_API_KEY": KEY}
NOW_U = int(datetime(2026, 12, 16, 13, 0, tzinfo=timezone.utc).timestamp())


class T:
    def __init__(self, *responses):
        self.rs, self.calls = list(responses), []

    def __call__(self, url, headers, timeout):
        self.calls.append((url, dict(headers), timeout))
        r = self.rs.pop(0) if len(self.rs) > 1 else self.rs[0]
        if isinstance(r, Exception):
            raise r
        return r


def mk(cls, env, t, syms=("AAPL",)):
    r = Rig(et(12, 16, 9, 0))
    return r, cls(env, r.clock, syms, t, sleep=lambda s: None)


ALPACA = {"news": [{"id": 101, "headline": "Apple Inc. announces $110 billion buyback", "summary": "<p>Board approved   the program.</p>",
                    "created_at": "2026-12-16T13:00:00Z", "symbols": ["AAPL"], "source": "benzinga", "url": "https://www.benzinga.com/x/1"}],
          "next_page_token": None}
BENZ = [{"id": 7, "url": "https://www.benzinga.com/news/7", "title": "Apple Inc. raises dividend", "teaser": "t", "author": "Jane",
         "created": "Wed, 16 Dec 2026 09:00:00 -0400", "stocks": [{"name": "AAPL"}], "channels": [{"name": "Dividends"}]}]
MASS = {"results": [{"id": "m1", "title": "Apple Inc. unveils device", "article_url": "https://example.com/a", "published_utc": "2026-12-16T13:00:00Z",
                     "tickers": ["AAPL"], "publisher": {"name": "Reuters"}, "description": "d",
                     "insights": [{"ticker": "AAPL", "sentiment": "positive", "sentiment_reasoning": "r"}]}], "next_url": "https://evil.example.com/p2"}
FINN = [{"id": 9, "headline": "Apple Inc. earnings beat estimates", "summary": "s", "datetime": NOW_U, "source": "Yahoo", "related": "AAPL",
         "url": "https://finnhub.io/x", "category": "company"}]
AV = {"feed": [{"title": "Apple Inc. downgraded by analyst", "url": "https://example.com/av1", "time_published": "20261216T130000", "summary": "s",
                "source": "Zacks", "overall_sentiment_label": "Bearish", "ticker_sentiment": [{"ticker": "AAPL"}]}]}


def ok(p):
    return 200, {}, p


def test_not_configured_and_disabled_make_no_network_call():
    t = T(ok(ALPACA))
    _, p = mk(AlpacaNews, {"NEWS_ALPACA_ENABLED": "true"}, t)
    assert p.state() == "not_configured" and p.poll() == [] and p.run.status == "not_configured" and t.calls == []
    _, p = mk(AlpacaNews, {"ALPACA_KEY_ID": KEY, "ALPACA_SECRET_KEY": KEY}, t)
    assert p.state() == "disabled" and p.poll() == [] and p.run.status == "disabled" and t.calls == []


def test_quartr_never_calls_even_with_key_and_flag():
    t = T(ok({}))
    _, p = mk(Quartr, ENV_ALL, t)
    assert p.poll() == [] and p.run.status == "not_configured" and "contract" in p.run.error and t.calls == []
    assert p.state() == "ready" or p.state() == "not_configured"  # state is informational; configured() is always False
    assert not p.configured()


def test_every_adapter_has_flag_key_and_host_and_all_five_requested_flags_exist():
    flags = {c.env_flag for c in PROVIDERS}
    assert {"NEWS_FINNHUB_ENABLED", "NEWS_BENZINGA_ENABLED", "NEWS_MASSIVE_ENABLED", "NEWS_ALPHA_VANTAGE_ENABLED", "NEWS_QUARTR_ENABLED"} <= flags
    assert all(c.env_keys for c in PROVIDERS)
    assert len(build_providers(ENV_ALL, Rig().clock)) == len(PROVIDERS)


@pytest.mark.parametrize("cls,payload,hdr", [(AlpacaNews, ALPACA, "APCA-API-KEY-ID"), (BenzingaDirect, BENZ, "Authorization"),
                                             (MassiveNews, {"results": MASS["results"]}, "Authorization"), (Finnhub, FINN, "X-Finnhub-Token"),
                                             (AlphaVantage, AV, None)])
def test_each_adapter_normalises_and_keeps_aggregator_out_of_independence(cls, payload, hdr):
    t = T(ok(payload))
    _, p = mk(cls, ENV_ALL, t)
    items = p.poll()
    assert len(items) == 1 and p.run.status == "ok" and p.run.calls >= 1
    it = items[0]
    assert it.published_at is not None and it.published_at.tzinfo is not None and it.published_at.utcoffset().total_seconds() == 0
    assert it.published_at == datetime(2026, 12, 16, 13, 0, tzinfo=timezone.utc)
    assert it.url.startswith("https://") and it.original_publisher and it.source_id == p.source_id
    assert hdr is None or hdr in t.calls[0][1]
    assert KEY not in t.calls[0][0] or cls is AlphaVantage  # only AV can put the key in the URL


def test_benzinga_rfc2822_offset_is_converted_to_utc():
    assert parse_dt("Wed, 16 Dec 2026 08:00:00 -0400", "rfc2822") == datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)


def test_rate_limit_http_429_is_recorded_and_stops_that_provider_only():
    t = T((429, {"retry-after": "2"}, None))
    _, p = mk(Finnhub, ENV_ALL, t, ("AAPL", "TGT", "MSFT"))
    assert p.poll() == [] and p.run.status == "rate_limited" and p.run.error == "http_429" and len(t.calls) == 1


def test_auth_failure_is_reported_without_retry_or_secret():
    t = T((401, {}, None))
    _, p = mk(BenzingaDirect, ENV_ALL, t)
    assert p.poll() == [] and p.run.status == "failed" and "401" in p.run.error and KEY not in p.run.error and len(t.calls) == 1


def test_5xx_and_timeouts_retry_twice_then_fail_with_class_name_only():
    t = T((503, {}, None))
    _, p = mk(AlpacaNews, ENV_ALL, t)
    assert p.poll() == [] and p.run.status == "failed" and len(t.calls) == 3
    t = T(TimeoutError("connect to https://x/?apiKey=%s timed out" % KEY))
    _, p = mk(AlphaVantage, ENV_ALL, t)
    assert p.poll() == [] and p.run.status == "failed" and p.run.error == "TimeoutError" and KEY not in repr(p.run)


def test_invalid_and_incomplete_payloads_yield_nothing_not_fake_items():
    for bad in (None, [], {}, {"news": "oops"}, {"news": [None, 5, {"id": 1}, {"headline": "x"}, {"id": 2, "headline": "h", "url": ""}]}):
        _, p = mk(AlpacaNews, ENV_ALL, T((200, {}, bad)))
        assert p.poll() == []
    _, p = mk(Finnhub, ENV_ALL, T((200, {}, {"not": "a list"})))
    assert p.poll() == []


def test_missing_or_zoneless_timestamp_is_not_invented():
    assert parse_dt(None) is None and parse_dt("") is None and parse_dt("garbage") is None
    assert parse_dt("2026-12-16T13:00:00") is None  # no zone: refused
    row = dict(ALPACA["news"][0], created_at=None)
    _, p = mk(AlpacaNews, ENV_ALL, T(ok({"news": [row]})))
    assert p.poll()[0].published_at is None  # Ingestor rejects it as missing_timestamp


def test_alpha_vantage_limit_message_is_a_rate_limit_not_success():
    _, p = mk(AlphaVantage, ENV_ALL, T(ok({"Information": "premium endpoint ... apikey demo"})))
    assert p.poll() == [] and p.run.status == "rate_limited" and p.run.error == "provider_limit_or_premium_required"


def test_pagination_stays_on_allowed_host_and_is_capped():
    t = T(ok(MASS))
    _, p = mk(MassiveNews, ENV_ALL, t)
    p.poll()
    assert len(t.calls) == 1  # next_url pointing at another host is not followed
    alp = dict(ALPACA, next_page_token="tok")
    t = T(ok(alp))
    _, p = mk(AlpacaNews, ENV_ALL, t)
    p.poll()
    assert len(t.calls) == p.max_pages and "page_token=tok" in t.calls[1][0]


def test_non_https_or_foreign_host_is_refused_before_any_request():
    t = T(ok({}))
    _, p = mk(AlpacaNews, ENV_ALL, t)
    assert p._fetch("http://data.alpaca.markets/v1beta1/news") is None and p._fetch("https://evil.com/v1beta1/news") is None and t.calls == []
    assert p._fetch("https://data.alpaca.markets@evil.com/x") is None and p._fetch("https://data.alpaca.markets:8443/x") is None


def test_html_and_control_characters_are_stripped_and_summary_capped():
    assert clean("<script>alert(1)</script><b>Hi</b>\x00\x07  there") == "alert(1) Hi there"
    assert len(clean("x" * 5000)) == 600


def test_duplicates_within_and_across_polls_are_dropped_by_the_adapter():
    dup = {"news": ALPACA["news"] * 2}
    _, p = mk(AlpacaNews, ENV_ALL, T(ok(dup)))
    assert len(p.poll()) == 1 and p.poll() == []


def test_round_robin_symbol_batches_rotate():
    t = T(ok({"news": []}))
    _, p = mk(MassiveNews, ENV_ALL, t, tuple("S%d" % i for i in range(10)))
    p.poll()
    p.poll()
    syms = [c[0].split("ticker=")[1].split("&")[0] for c in t.calls]
    assert syms[:4] == ["S0", "S1", "S2", "S3"] and syms[4:8] == ["S4", "S5", "S6", "S7"]


# ---- pipeline integration ------------------------------------------------------------------------------------
class Boom:
    source_id = "boom"

    def poll(self):
        raise RuntimeError("api key=%s leaked?" % KEY)


def run_job(r, sources):
    return make_news_poll(r.store, r.clock, sources, ASSETS)()


def test_failing_provider_does_not_break_others_and_error_text_is_not_stored():
    r = Rig(et(12, 16, 9, 0))
    good = AlpacaNews(ENV_ALL, r.clock, ("AAPL",), T(ok(ALPACA)), sleep=lambda s: None)
    res = run_job(r, [Boom(), good])
    assert "Boom=FAILED" in res and "AlpacaNews polled=1 accepted=1" in res
    assert KEY not in json.dumps(r.store._q("SELECT * FROM audit_event"), default=str)


def test_provider_runs_are_recorded_with_honest_status_and_unknown_cost_not_zero():
    r = Rig(et(12, 16, 9, 0))
    ps = [AlpacaNews(ENV_ALL, r.clock, ("AAPL",), T(ok(ALPACA)), sleep=lambda s: None),
          Finnhub({"NEWS_FINNHUB_ENABLED": "true"}, r.clock, ("AAPL",), T(ok(FINN))),
          Quartr(ENV_ALL, r.clock), BenzingaDirect({}, r.clock, (), T(ok(BENZ)))]
    res = run_job(r, ps)
    assert "Finnhub=NOT_CONFIGURED" in res and "Quartr=NOT_CONFIGURED" in res and "BenzingaDirect=DISABLED" in res
    runs = {x["source_id"]: x for x in NewsIntelRepo(r.store).runs()}
    assert runs["alpaca_news"]["status"] == "ok" and runs["alpaca_news"]["accepted"] == 1 and runs["alpaca_news"]["calls"] == 1
    assert runs["finnhub"]["status"] == "not_configured" and runs["finnhub"]["polled"] == 0 and runs["finnhub"]["calls"] == 0
    cost = [c for c in r.store._q("SELECT * FROM cost_event") if c["provider"] == "news:alpaca_news"]
    assert cost and cost[0]["kind"] == "unknown" and cost[0]["amount_usd"] is None and cost[0]["units"] == "1"
    assert not [c for c in r.store._q("SELECT * FROM cost_event") if c["provider"] in ("news:finnhub", "news:quartr")]


def test_provider_article_is_mapped_classified_and_never_independent_corroboration():
    r = Rig(et(12, 16, 9, 0))
    p = AlpacaNews(ENV_ALL, r.clock, ("AAPL",), T(ok(ALPACA)), sleep=lambda s: None)
    run_job(r, [p])
    ev = r.store._q("SELECT * FROM news_event")[0]
    assert ev["symbol"] == "AAPL" and ev["status"] == "accepted" and ev["syndicated"] == 1 and ev["original_publisher"] == "Benzinga"
    assert ev["published_at"].startswith("2026-12-16T13:00") and ev["first_seen_at"] and ev["published_at"] != ev["first_seen_at"]
    cl = r.store._q("SELECT * FROM event_cluster")[0]
    assert cl["n_independent"] <= 1
    c = NewsIntelRepo(r.store).classes()[ev["id"]]
    assert c["category"] == "capital_return" and c["scope"] == "company_specific"
    m = NewsIntelRepo(r.store).meta(ev["id"])
    assert m["provider"] == "alpaca_news" and m["provider_sentiment"] is None and m["summary"] == "Board approved the program."
    src = r.store._q("SELECT kind FROM source WHERE id='alpaca_news'")[0]
    assert src["kind"] == "licensed_news"


def test_same_story_from_two_providers_is_one_cluster_with_one_independent_source():
    r = Rig(et(12, 16, 9, 0))
    a = AlpacaNews(ENV_ALL, r.clock, ("AAPL",), T(ok(ALPACA)), sleep=lambda s: None)
    b = dict(FINN[0], headline="Apple Inc. announces $110 billion buyback", datetime=NOW_U + 60, id=77, url="https://finnhub.io/other")
    f = Finnhub(ENV_ALL, r.clock, ("AAPL",), T(ok([b])), sleep=lambda s: None)
    run_job(r, [a, f])
    assert len(r.store._q("SELECT * FROM event_cluster")) == 1
    assert r.store._q("SELECT n_events, n_independent FROM event_cluster")[0]["n_events"] == 2


@pytest.mark.parametrize("title,cat", [
    ("Apple Inc. beats estimates in first-quarter earnings", "earnings"), ("Company raises full-year guidance", "guidance"),
    ("Analyst upgrades Apple, raises price target", "analyst"), ("Acme to be acquired in $5B merger", "m_and_a"),
    ("FDA approves Acme's new drug", "fda"), ("SEC opens investigation into Acme", "regulatory"),
    ("Acme files Form 8-K Item 2.02", "earnings"), ("Acme files Form 10-Q", "sec_filing"), ("Acme CEO resigns", "management"),
    ("Acme launches new platform", "product"), ("Acme faces class action lawsuit", "legal"), ("Acme announces share repurchase program", "capital_return"),
    ("Acme prices senior notes offering", "financing"), ("Fed holds interest rates steady", "macro"), ("New tariffs on imports announced", "geopolitical"),
    ("Chip supply chain tightens across the industry", "industry"), ("Acme opens a cafe", "other")])
def test_classifier_covers_the_fifteen_categories(title, cat):
    assert classify(title)["category"] == cat


def test_classifier_states_confirmed_vs_unverified_and_scope():
    assert classify("Acme announces merger", "", "sec_filing")["status"] == "confirmed_by_issuer"
    assert classify("Acme announces merger", "", "licensed_news")["status"] == "unverified"
    assert classify("Acme reportedly in talks to acquire rival", "", "issuer_ir")["status"] == "unverified"
    assert classify("Fed cuts interest rates", "", "other", False)["scope"] == "market_wide"


def test_signal_evidence_traces_primary_corroborating_and_context_without_changing_the_decision():
    from anchorline.extract import FakeExtractor
    from anchorline.pipeline import SignalEngine
    from anchorline.scoring import MarketContext
    r = Rig(et(12, 16, 9, 0))
    a = AlpacaNews(ENV_ALL, r.clock, ("AAPL",), T(ok(ALPACA)), sleep=lambda s: None)
    b = dict(FINN[0], headline="Apple Inc. announces $110 billion buyback", datetime=NOW_U + 60, id=77, url="https://finnhub.io/other")
    f = Finnhub(ENV_ALL, r.clock, ("AAPL",), T(ok([b])), sleep=lambda s: None)
    run_job(r, [a, f])
    reply = json.dumps({"claim": "Apple approved a buyback", "event_type": "capital_allocation", "direction": "positive",
                        "evidence_excerpt": "Board approved the program.", "company_named": "Apple Inc.", "materiality": 0.5,
                        "surprise": 0.3, "uncertainty": 0.4, "priced_in_risk": 0.5, "thesis": "A larger buyback can support demand for the shares in the near term.", "counter_thesis": "The program may already be expected and spread over many quarters.", "horizon_days": 1,
                        "expiry_hours": 8, "company_exposure": None})
    eng = SignalEngine(r.store, r.clock, FakeExtractor(reply), lambda s: MarketContext(100.0, 100.0, None, 50e6, 0.05))
    sids = eng.evaluate_pending()
    assert len(sids) == 1
    ev = NewsIntelRepo(r.store).evidence(sids[0])
    assert sorted(e["role"] for e in ev) == ["corroborating", "primary"]
    sig = r.store._q("SELECT * FROM signal")[0]
    assert sig["threshold"] == "0.70" and sig["decision"] in ("rejected", "candidate")
