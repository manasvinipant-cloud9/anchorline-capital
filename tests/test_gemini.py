import json

import pytest


@pytest.fixture(autouse=True)
def _no_real_sleep(monkeypatch):
    monkeypatch.setattr('anchorline.gemini_extractor.time.sleep', lambda s: None)

from anchorline.extract import ExtractorError
from anchorline.gemini_extractor import URL, GeminiExtractor


def tr(status=200, resp=None, exc=None, log=None):
    def t(url, headers, body, timeout):
        if log is not None:
            log.append((url, headers, json.loads(body)))
        if exc:
            raise exc
        return status, resp
    return t


def test_success_via_output_text_and_via_steps_with_unknown_usage_as_none():
    a = GeminiExtractor("K", transport=tr(resp={"output_text": ' {"a":1} '})).extract("s", "u")
    assert a.text == '{"a":1}' and a.input_tokens is None and a.output_tokens is None
    b = GeminiExtractor("K", transport=tr(resp={"steps": [{"content": [{"type": "text", "text": '{"b":'}, {"type": "text", "text": "2}"}]}],
                                          "usage": {"total_input_tokens": 10, "total_output_tokens": 5, "total_thought_tokens": 7}})).extract("s", "u")
    assert b.text == '{"b":2}' and (b.input_tokens, b.output_tokens) == (10, 12) and b.model == "gemini-3.5-flash-lite"


def test_key_only_in_header_no_tools_no_sampling_params():
    log = []
    GeminiExtractor("SECRETKEY", transport=tr(resp={"output_text": "{}"}, log=log)).extract("SYS", "USER")
    url, headers, body = log[0]
    assert url == URL and "SECRETKEY" not in url and headers["x-goog-api-key"] == "SECRETKEY"
    assert body["system_instruction"] == "SYS" and body["input"] == "USER" and "tools" not in body
    assert "temperature" not in json.dumps(body) and body["response_format"]["mime_type"] == "application/json"


@pytest.mark.parametrize("kw", [dict(status=429), dict(status=500), dict(status=400), dict(resp={}), dict(resp={"output_text": "  "}),
                                dict(resp="nope"), dict(resp={"steps": [{"content": [{"type": "thought", "text": "x"}]}]}),
                                dict(exc=OSError("timeout")), dict(exc=RuntimeError("AIzaSECRET"))])
def test_every_failure_is_an_extractor_error_without_leaking(kw):
    with pytest.raises(ExtractorError) as e:
        GeminiExtractor("AIzaSECRET", transport=tr(**kw)).extract("s", "u")
    assert "AIzaSECRET" not in str(e.value) and "SECRET" not in repr(e.value.__cause__ or "")


def test_missing_key_refuses_and_repr_hides_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(ExtractorError):
        GeminiExtractor()
    assert "KEY123" not in repr(GeminiExtractor("KEY123", transport=tr()))


def test_error_status_is_rejected_even_if_body_looks_like_success():
    with pytest.raises(ExtractorError, match="http_500"):
        GeminiExtractor("K", transport=tr(status=500, resp={"output_text": '{"claim":"x"}'})).extract("s", "u")


def test_temporary_overload_is_retried_then_succeeds_or_gives_up():
    seq = [(503, None), (429, None), (200, {"output_text": "{}"})]
    def t(url, headers, body, timeout):
        return seq.pop(0)
    waits = []
    assert GeminiExtractor("K", transport=t, sleep=waits.append).extract("s", "u").text == "{}" and waits == [2.0, 6.0]
    with pytest.raises(ExtractorError, match="http_503"):
        GeminiExtractor("K", transport=tr(status=503), sleep=lambda s: None).extract("s", "u")
    n = []
    def bad(url, headers, body, timeout):
        n.append(1); return 400, None
    with pytest.raises(ExtractorError, match="http_400"):
        GeminiExtractor("K", transport=bad, sleep=lambda s: None).extract("s", "u")
    assert len(n) == 1  # a real client error is not retried
