import json
from datetime import timedelta
from types import SimpleNamespace as NS

import pytest

from anchorline.edgar import EdgarSource, html_to_text, load_watchlist
from anchorline.extract import ExtractorError, FakeExtractor
from anchorline.llm_extractor import AnthropicExtractor
from anchorline.news_jobs import make_news_poll, make_signal_job
from anchorline.news_store import NewsRepo
from anchorline.pipeline import SignalEngine
from anchorline.ssrf import SafeFetcher
from helpers import Rig, et

PUB = lambda h: ["1.1.1.1"]  # noqa: E731 a public address
ACC, DOC = "0000320193-26-000123", "aapl-20261215.htm"
PAGE = ("<html><style>x{}</style><body><p>Apple Inc. announced that its board approved a new $110 billion share repurchase "
        "program and increased the dividend by 4%.</p><p>The company will report details in its next earnings release, and said the "
        "program has no expiration date and may be executed through open market purchases or accelerated repurchase agreements.</p>"
        "<script>evil()</script></body></html>")


def sec_transport(index=None, page=PAGE, status=200, log=None):
    idx = index if index is not None else {"filings": {"recent": {
        "accessionNumber": [ACC], "form": ["8-K"], "acceptanceDateTime": ["2026-12-15T13:30:00.000Z"],
        "primaryDocument": [DOC], "items": ["2.02,8.01"]}}}

    def t(url, timeout, max_bytes):
        if log is not None:
            log.append(url)
        if "submissions" in url:
            return status, {"content-type": "application/json"}, json.dumps(idx).encode()
        if "company_tickers" in url:
            return 200, {"content-type": "application/json"}, json.dumps({"0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."}}).encode()
        return status, {"content-type": "text/html"}, page.encode()
    return t


def src(rig, transport, **kw):
    f = SafeFetcher(transport, resolver=PUB, allowed_domains=("sec.gov",))
    return EdgarSource(f, rig.clock, {"AAPL": (320193, "Apple Inc.")}, sleep=lambda s: None, **kw)


def test_poll_builds_news_item_with_public_filing_url_and_cleaned_text():
    r = Rig(et(12, 15, 9, 0))  # 14:00 UTC, filing accepted 13:30 UTC
    s = src(r, sec_transport())
    [it] = s.poll()
    assert it.url == "https://www.sec.gov/Archives/edgar/data/320193/000032019326000123/aapl-20261215.htm"
    assert "evil" not in it.body and "x{}" not in it.body and "share repurchase" in it.body
    assert it.symbols_hint == ("AAPL",) and "results of operations" in it.title and it.published_at.hour == 13
    assert s.poll() == []  # accession already seen: not refetched


def test_stale_future_wrong_form_and_malformed_rows_are_skipped_not_guessed():
    r = Rig(et(12, 15, 9, 0))
    bad = {"filings": {"recent": {"accessionNumber": [ACC, "../../etc", "0000320193-26-000124", "0000320193-26-000125"],
           "form": ["8-K", "8-K", "10-Q", "8-K"], "acceptanceDateTime": ["2026-12-10T13:30:00Z", "2026-12-15T13:30:00Z", "2026-12-15T13:30:00Z", "2026-12-16T13:30:00Z"],
           "primaryDocument": [DOC, DOC, DOC, DOC], "items": ["", "", "", ""]}}}
    assert src(r, sec_transport(index=bad)).poll() == []
    s = src(r, sec_transport(index={"nope": 1}))
    assert s.poll() == [] and s.stats["bad_index"] == 1
    s = src(r, sec_transport(status=503))
    assert s.poll() == [] and s.stats["http_503"] == 1


def test_document_name_cannot_steer_to_another_host_or_path():
    r = Rig(et(12, 15, 9, 0))
    log = []
    idx = {"filings": {"recent": {"accessionNumber": [ACC], "form": ["8-K"], "acceptanceDateTime": ["2026-12-15T13:30:00Z"],
                                  "primaryDocument": ["//evil.example/x.htm"], "items": [""]}}}
    assert src(r, sec_transport(index=idx, log=log)).poll() == []
    assert all("evil" not in u for u in log)


def test_fetcher_refuses_non_sec_hosts():
    f = SafeFetcher(sec_transport(), resolver=PUB, allowed_domains=("sec.gov",))
    from anchorline.ssrf import UnsafeURL
    with pytest.raises(UnsafeURL):
        f.fetch("https://evil.example.com/x")


def test_watchlist_resolves_known_and_drops_unknown_tickers():
    f = SafeFetcher(sec_transport(), resolver=PUB, allowed_domains=("sec.gov",))
    assert load_watchlist(f, ["aapl", "ZZZZ"]) == {"AAPL": (320193, "Apple Inc.")}


def test_html_to_text_strips_scripts():
    assert html_to_text("<p>a</p><script>b</script><p>c&nbsp;d</p>") == "a\nc d"


def good_reply():
    ev = "its board approved a new $110 billion share repurchase program"
    return json.dumps({"claim": "Apple's board approved a $110 billion share repurchase program.", "event_type": "capital_allocation",
                       "direction": "positive", "evidence_excerpt": ev, "company_named": "Apple Inc.", "materiality": 0.9,
                       "surprise": 0.7, "uncertainty": 0.1, "priced_in_risk": 0.2, "thesis": "Buyback supports the shares near term.",
                       "counter_thesis": "May already be priced in after the run-up.", "horizon_days": 2, "expiry_hours": 24,
                       "company_exposure": None})


def test_end_to_end_filing_becomes_logged_signal_but_no_entry_without_market_data():
    r = Rig(et(12, 15, 9, 0))
    s = src(r, sec_transport())
    assert "accepted=1" in make_news_poll(r.store, r.clock, s)()
    eng = SignalEngine(r.store, r.clock, FakeExtractor(good_reply()), lambda sym: None)
    make_signal_job(eng)()  # pre-open: first attempt is recorded, then the item waits for the open
    r.clock.set(et(12, 15, 10, 0))
    for _ in range(3):  # no market context: retried, then given up with a visible reason - never an entry
        make_signal_job(eng)()
    sigs = r.store._q("SELECT decision, reject_reason, url FROM signal")
    assert sigs and all(x["decision"] != "candidate" for x in sigs)
    assert sigs[0]["reject_reason"] == "no_market_data_gave_up" and sigs[0]["url"].startswith("https://www.sec.gov/Archives/")
    assert r.broker.get_positions() == [] and not r.broker._orders


class FakeClient:
    def __init__(self, resp=None, exc=None):
        self.resp, self.exc, self.calls = resp, exc, []
        self.messages = NS(create=self._create)

    def _create(self, **kw):
        self.calls.append(kw)
        if self.exc:
            raise self.exc
        return self.resp


def reply(text="{}", stop="end_turn", types=("text",)):
    return NS(content=[NS(type=t, text=text) for t in types], stop_reason=stop, model="claude-opus-5-5", usage=NS(input_tokens=500, output_tokens=120))


def test_anthropic_extractor_success_passes_no_tools_and_reports_usage():
    c = FakeClient(reply('{"a":1}'))
    out = AnthropicExtractor(c).extract("SYS", "USER")
    assert out.text == '{"a":1}' and (out.input_tokens, out.output_tokens, out.model) == (500, 120, "claude-opus-5-5")
    kw = c.calls[0]
    assert kw["model"] == "claude-opus-5-5" and kw["system"] == "SYS" and "tools" not in kw and "temperature" not in kw
    assert kw["messages"] == [{"role": "user", "content": "USER"}]


@pytest.mark.parametrize("resp,exc", [(None, RuntimeError("boom")), (reply(stop="refusal"), None), (reply(stop="max_tokens"), None),
                                      (reply("", types=("thinking",)), None), (reply("   "), None)])
def test_anthropic_extractor_failures_become_extractor_error(resp, exc):
    with pytest.raises(ExtractorError):
        AnthropicExtractor(FakeClient(resp, exc)).extract("s", "u")


def test_error_text_never_contains_the_exception_message():
    with pytest.raises(ExtractorError) as e:
        AnthropicExtractor(FakeClient(exc=RuntimeError("sk-ant-SECRET-123"))).extract("s", "u")
    assert "SECRET" not in str(e.value)


def test_large_index_is_fetched_with_a_bigger_limit_and_truncated_index_is_never_parsed():
    r = Rig(et(12, 15, 9, 0))
    seen = []
    def t(url, timeout, max_bytes):
        seen.append((url, max_bytes))
        return sec_transport()(url, timeout, max_bytes)
    s = src(r, t)
    assert len(s.poll()) == 1 and seen[0][1] >= 8_000_000 and seen[1][1] < 8_000_000
    def big(url, timeout, max_bytes):
        return 200, {"content-type": "application/json"}, b"x" * (max_bytes + 1)
    s2 = src(r, big)
    assert s2.poll() == [] and s2.stats["index_too_large"] == 1


def test_watchlist_sweep_is_rate_limited_to_one_per_interval():
    r = Rig(et(12, 15, 9, 0))
    log = []
    s = src(r, sec_transport(log=log))
    assert len(s.poll()) == 1
    n = len(log)
    s.seen.clear()
    assert s.poll() == [] and len(log) == n  # within 10 min: no requests at all
    r.clock.advance(timedelta(minutes=11))
    assert len(s.poll()) == 1 and len(log) > n
