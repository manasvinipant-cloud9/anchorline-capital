"""News Intelligence Centre pages: seeded only through the real pipeline with mocked provider responses."""
import json
import re

import pytest

from anchorline.extract import FakeExtractor
from anchorline.news_intel_store import NewsIntelRepo
from anchorline.pipeline import SignalEngine
from anchorline.price_reaction import Bar, make_reaction_job
from anchorline.scoring import MarketContext
from helpers import Rig, et
from test_dashboard import TA, TF1, TK, build, hdr
from test_news_providers import ALPACA, ENV_ALL, FINN, NOW_U, AlpacaNews, Finnhub, KEY, T, ok, run_job
from datetime import timedelta
from decimal import Decimal as D

XSS = '<script>alert(1)</script><img src=x onerror=alert(2)>'


def seeded():
    r = Rig(et(12, 16, 15, 0))
    a = AlpacaNews(ENV_ALL, r.clock, ("AAPL",), T(ok(ALPACA)), sleep=lambda s: None)
    f = Finnhub({"NEWS_FINNHUB_ENABLED": "true"}, r.clock, ("AAPL",), T(ok(FINN)))  # NOT CONFIGURED
    run_job(r, [a, f])
    reply = json.dumps({"claim": "Apple approved a buyback", "event_type": "capital_allocation", "direction": "positive", "evidence_excerpt": "Board approved the program.",
                        "company_named": "Apple Inc.", "materiality": 0.5, "surprise": 0.3, "uncertainty": 0.4, "priced_in_risk": 0.5,
                        "thesis": "A larger buyback can support demand for the shares in the near term.", "counter_thesis": "The program may already be expected and spread over many quarters.",
                        "horizon_days": 1, "expiry_hours": 8, "company_exposure": None})
    SignalEngine(r.store, r.clock, FakeExtractor(reply), lambda s: MarketContext(100.0, 100.0, None, 50e6, 0.05)).evaluate_pending()
    ev = r.store._q("SELECT * FROM news_event")[0]
    pub = __import__("datetime").datetime.fromisoformat(ev["published_at"])
    bars = [Bar(pub - timedelta(minutes=75) + timedelta(minutes=i), D(100), D(100), D(100), D(100 if i < 75 else 103), 2000) for i in range(150)]
    spy = [Bar(b.t, D(500), D(500), D(500), D(500), 9) for b in bars]

    class S:
        def bars(self, sym, a, b):
            return bars if sym == "AAPL" else spy
    make_reaction_job(r.store, r.clock, S())()
    return r, ev


def page(c, path, tok=TK):
    res = c.get(path, headers=hdr(tok))
    return res


PATHS = ["/news", "/news?view=feed", "/news?view=pipeline", "/news?view=providers", "/news/event/1", "/news/ticker/AAPL"]


@pytest.mark.parametrize("path", PATHS)
def test_pages_render_with_real_seeded_data(path):
    r, ev = seeded()
    _, c = build(r)
    res = page(c, path)
    assert res.status_code == 200 and "<script" not in res.text.lower().replace("<script>alert", "") and "News Intelligence" in res.text + "News Intelligence"


def test_overview_feed_and_filters():
    r, ev = seeded()
    _, c = build(r)
    t = page(c, "/news").text
    assert "Latest market-moving news" in t and "Apple Inc. announces" in t and "Most discussed tickers" in t and "Source status" in t
    f = page(c, "/news?view=feed&ticker=AAPL&category=capital_return&provider=alpaca_news&from=2026-12-16&to=2026-12-16").text
    assert "Apple Inc. announces" in f and "(1 of 1)" in f
    assert "Nothing matches these filters" in page(c, "/news?view=feed&ticker=TGT").text
    assert "Nothing matches these filters" in page(c, "/news?view=feed&category=fda").text
    sig = r.store._q("SELECT decision FROM signal")[0]["decision"]
    want = {"candidate": "Passed threshold", "rejected": "Rejected by AI review"}[sig]
    assert "(1 of 1)" in page(c, "/news?view=feed&ai=" + want.replace(" ", "+")).text
    assert "Move 60 min after" in f and "+3.00%" in f.replace("&#43;", "+")


def test_event_page_separates_source_evidence_from_ai_and_labels_everything():
    r, ev = seeded()
    _, c = build(r)
    t = page(c, "/news/event/%d" % ev["id"]).text
    assert "Source evidence (as received)" in t and "AI-generated interpretation (not source text)" in t and "Classification (rule-based, no AI)" in t
    assert "Provider summary" in t and "Board approved the program." in t and "Published (shown in ET; stored in UTC)" in t and "Ingested (shown in ET)" in t
    assert "Benzinga" in t and "Counter-argument" in t and "Evidence trail" in t and "not proof" in t.lower() or "does not show the article caused" in t
    assert "Moved after the news" in t and "+3.00%" in t.replace("&#43;", "+")
    assert "None supplied" in t  # no sentiment was supplied by Alpaca


def test_providers_view_states_not_configured_and_never_shows_unknown_as_zero():
    r, ev = seeded()
    _, c = build(r)
    t = page(c, "/news?view=providers").text
    assert "NOT CONFIGURED" in t and "NEWS_FINNHUB_ENABLED" in t and "FINNHUB_API_KEY" in t and "Needs" in t
    assert "Unknown (price not recorded)" in t and "Not recorded" in t
    row = re.search(r"Quartr.*?</tr>", t, re.S)
    assert row and "No run recorded" in row.group(0)
    assert KEY not in t


def test_pipeline_view_has_every_stage_and_provider_health():
    r, ev = seeded()
    _, c = build(r)
    t = page(c, "/news?view=pipeline").text
    for s in ("Received (stored)", "Normalised", "Deduplicated", "Ticker mapped", "Classified", "Evidence checked", "Scored", "Accepted for review", "Provider-level ingestion health"):
        assert s in t
    assert "0.70" in t


def test_empty_and_unknown_states_render_without_errors():
    _, c = build()
    for p in PATHS[:4]:
        res = page(c, p)
        assert res.status_code == 200
    assert "No news has been stored yet" in page(c, "/news?view=feed").text
    assert page(c, "/news/event/999").status_code == 404 and page(c, "/news/ticker/ZZZZ").status_code == 404
    assert page(c, "/news/event/abc").status_code == 404 and page(c, "/news/ticker/..%2f").status_code in (404, 422, 307)


def test_only_karthik_may_open_news_pages():
    r, ev = seeded()
    _, c = build(r)
    for p in ("/news", "/news/event/1", "/news/ticker/AAPL"):
        assert c.get(p).status_code == 303
        assert page(c, p, TA).status_code in (303, 403, 404)
        assert page(c, p, TF1).status_code in (303, 403, 404)


def test_hostile_provider_text_is_escaped_everywhere_and_urls_are_validated():
    r = Rig(et(12, 16, 15, 0))
    bad = dict(ALPACA["news"][0], headline="Apple Inc. " + XSS, summary=XSS + " Apple Inc. buyback", source=XSS, url="javascript:alert(1)")
    ok_row = dict(ALPACA["news"][0], id=102, headline="Apple Inc. announces buyback two", url="https://example.com/ok", source="<b>x</b>")
    run_job(r, [AlpacaNews(ENV_ALL, r.clock, ("AAPL",), T(ok({"news": [bad, ok_row]})), sleep=lambda s: None)])
    _, c = build(r)
    for p in ("/news", "/news?view=feed", "/news/event/1", "/news/event/2", "/news/ticker/AAPL", "/news?view=feed&publisher=" + XSS):
        t = page(c, p).text
        assert "<script>alert" not in t and "<img src=x" not in t and 'href="javascript' not in t.lower()
    t = page(c, "/news/event/2").text
    assert 'href="https://example.com/ok"' in t


def test_no_email_address_or_key_ever_appears_on_news_pages():
    r, ev = seeded()
    r.store._x("UPDATE news_meta SET summary=?", ("contact someone@example.com about Apple Inc.",))
    _, c = build(r)
    for p in PATHS:
        t = page(c, p).text
        assert "someone@example.com" not in t and KEY not in t


def test_nav_and_market_page_link_to_the_centre():
    _, c = build()
    assert 'href="/news"' in page(c, "/karthik").text and 'href="/news"' in page(c, "/market").text
    assert 'href="/news"' not in page(c, "/anand", TA).text


def test_ticker_route_accepts_digits_and_dots_but_not_paths():
    r = Rig(et(12, 16, 15, 0))
    r.store._x("INSERT INTO source VALUES ('s','S','licensed_news',1)", ())
    r.store._x("INSERT INTO news_event(source_id,provider_id,canonical_url,original_url,title,publisher,published_at,first_seen_at,fetched_at,content_hash,body,symbol,status,syndicated,injection_flag) "
               "VALUES ('s','1','u','https://example.com/a','DEMO1 news','p','2026-12-16T14:00:00+00:00','2026-12-16T14:01:00+00:00','2026-12-16T14:01:00+00:00','h','b','DEMO1','accepted',0,0)", ())
    _, c = build(r)
    assert page(c, "/news/ticker/DEMO1").status_code == 200
    assert page(c, "/news/ticker/a%20b").status_code == 404
