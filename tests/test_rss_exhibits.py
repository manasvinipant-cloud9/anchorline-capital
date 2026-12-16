import json

from anchorline.edgar import EdgarSource
from anchorline.news import Asset
from anchorline.news_jobs import make_news_poll
from anchorline.rss_source import RssSource, issuer_index
from anchorline.ssrf import SafeFetcher
from helpers import Rig, et
from test_edgar_llm import ACC, DOC, PAGE, sec_transport

PUB = lambda h: ["1.1.1.1"]  # noqa: E731
ASSETS = [Asset("AAPL", "Apple Inc. Common Stock"), Asset("GOOGL", "Alphabet Inc. Class A Common Stock"), Asset("GOOG", "Alphabet Inc. Class C Capital Stock"),
          Asset("TGT", "Target Corporation Common Stock"), Asset("HALT", "Haltco Inc.", tradable=False)]
ART = ("<html><body><nav>Accessibility Statement Skip Navigation Client Login</nav><p>CUPERTINO, Calif., Dec. 16, 2026 /PRNewswire/ -- Apple Inc. announced "
       "that its board has approved a new $110 billion share repurchase program and a 4% increase to the quarterly dividend, effective immediately. "
       "The company said the program has no expiration date and will be executed through open market purchases and accelerated repurchase agreements "
       "over the coming quarters, subject to market conditions.</p></body></html>")


def feed(items):
    xs = "".join("<item><title>%s</title><link>%s</link><guid>%s</guid><pubDate>%s</pubDate><contributor>%s</contributor><language>%s</language></item>" % i for i in items)
    return ('<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>%s</channel></rss>' % xs).encode()


def rss(rig, items, page=ART, status=200):
    def t(url, timeout, max_bytes):
        if url.endswith(".rss"):
            return status, {"content-type": "application/xml"}, feed(items)
        return 200, {"content-type": "text/html"}, page.encode()
    return RssSource(SafeFetcher(t, resolver=PUB, allowed_domains=("prnewswire.com",)), rig.clock, ASSETS, sleep=lambda s: None)


U = "https://www.prnewswire.com/news-releases/x.html"
NOW = "Wed, 16 Dec 2026 13:00:00 +0000"


def test_matches_only_on_exact_contributor_name_never_on_headline_words():
    r = Rig(et(12, 16, 9, 0))
    s = rss(r, [("Apple announces buyback", U, "g1", NOW, "Apple Inc.", "en"),
                ("Tech giant Apple and Target team up", U + "2", "g2", NOW, "Some Small Co", "en"),
                ("Target buyback", U + "3", "g3", NOW, "Alphabet Inc.", "en"),     # ambiguous share classes
                ("Haltco news", U + "4", "g4", NOW, "Haltco Inc.", "en"),          # not tradable
                ("Apple en francais", U + "5", "g5", NOW, "Apple Inc.", "fr")])
    out = s.poll()
    assert [i.symbols_hint for i in out] == [("AAPL",)] and out[0].url == U and out[0].title.startswith("Apple Inc.: ")
    assert "Accessibility" not in out[0].body[:200] and "/PRNewswire/" in out[0].body
    assert s.stats["no_issuer_match"] == 3 and s.stats["not_english"] == 1
    assert s.poll() == []  # each guid is decided once


def test_stale_future_bad_date_short_page_and_bad_feed_are_skipped():
    r = Rig(et(12, 16, 9, 0))
    assert rss(r, [("x", U, "a", "Mon, 14 Dec 2026 13:00:00 +0000", "Apple Inc.", "en"), ("x", U + "b", "b", "Thu, 17 Dec 2026 13:00:00 +0000", "Apple Inc.", "en"),
                   ("x", U + "c", "c", "garbage", "Apple Inc.", "en")]).poll() == []
    assert rss(r, [("x", U, "d", NOW, "Apple Inc.", "en")], page="<p>tiny</p>").poll() == []
    s = rss(r, [], status=500)
    assert s.poll() == [] and s.stats["http_500"] == 1


def test_issuer_index_drops_ambiguous_and_untradable_names():
    idx = issuer_index(ASSETS)
    assert set(idx) == {"apple", "target"}


def test_fetcher_will_not_leave_the_allowed_domain():
    r = Rig(et(12, 16, 9, 0))
    s = rss(r, [("x", "https://evil.example.com/a", "e", NOW, "Apple Inc.", "en")])
    assert s.poll() == [] and s.stats.get("fetch_error") == 1


def test_one_failing_source_does_not_stop_the_other_and_both_ingest():
    r = Rig(et(12, 16, 9, 0))

    class Boom:
        def poll(self):
            raise RuntimeError("down")
    good = rss(r, [("Apple announces buyback", U, "g1", NOW, "Apple Inc.", "en")])
    out = make_news_poll(r.store, r.clock, [Boom(), good])()
    assert "Boom=FAILED" in out and "RssSource polled=1 accepted=1" in out
    assert r.store._q("SELECT source_id FROM news_event")[0]["source_id"] == "prnewswire"


def test_edgar_appends_press_release_exhibit_text():
    r = Rig(et(12, 15, 9, 0))
    folder = {"directory": {"item": [{"name": DOC}, {"name": "aapl-ex991.htm"}, {"name": "aapl-ex991.pdf"}, {"name": "x.xsd"}]}}
    EX = "<p>Exhibit 99.1: Apple reports record quarterly revenue of $124 billion and EPS of $2.40, above guidance.</p>"
    base = sec_transport()

    def t(url, timeout, max_bytes):
        if url.endswith("index.json"):
            return 200, {"content-type": "application/json"}, json.dumps(folder).encode()
        if url.endswith("ex991.htm"):
            return 200, {"content-type": "text/html"}, EX.encode()
        return base(url, timeout, max_bytes)
    s = EdgarSource(SafeFetcher(t, resolver=PUB, allowed_domains=("sec.gov",)), r.clock, {"AAPL": (320193, "Apple Inc.")}, sleep=lambda s: None)
    [it] = s.poll()
    assert "[Exhibit aapl-ex991.htm]" in it.body and "record quarterly revenue" in it.body and s.stats["exhibits"] == 1
    assert "ex991.pdf" not in it.body
