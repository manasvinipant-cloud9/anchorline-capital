"""Gemini-backed Extractor (alternative to the Claude one). The LLM proposes; extract.py's deterministic checks decide.

Request/response shapes follow Google's current docs as summarised by a docs fetch on 15 Dec 2026 (Interactions API:
POST /v1beta/interactions, key in the x-goog-api-key header, `system_instruction`, `input`, `generation_config`,
`response_format`). VERIFIED by one live call on 15 Dec 2026: HTTP 200, `steps[].content[]` text, and
`usage.total_input_tokens / total_output_tokens / total_thought_tokens`. Finish/block fields are still unseen, so:
- token counts are None (= UNKNOWN, never zero) unless found;
- a missing/empty text output is an error (retry), never a guess.
The key travels only in a header, never in a URL,
and is never logged. No tools are given to the model; temperature/top_p are not sent (newer models ignore them).
Free-tier note: Google says free-tier content may be used to improve its products. We send only public SEC filing text.
"""
from __future__ import annotations

import json
import os
import socket
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Optional, Tuple

from .extract import Extractor, ExtractorError, ExtractorReply

DEFAULT_MODEL = "gemini-3.5-flash-lite"  # gemini-3.8-flash returned 503 "high demand" on the first live check
URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
Transport = Callable[[str, dict, bytes, float], Tuple[int, Any]]


def _urllib(url: str, headers: dict, body: bytes, timeout: float) -> Tuple[int, Any]:  # pragma: no cover - network
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"null")  # error bodies are for diagnosis only; never put in exceptions
        except ValueError:
            return e.code, None
    except (urllib.error.URLError, socket.timeout, TimeoutError, ValueError) as e:
        raise OSError(type(e).__name__) from e


def _text(resp: Any) -> str:
    if not isinstance(resp, dict):
        return ""
    if isinstance(resp.get("output_text"), str):
        return resp["output_text"].strip()
    parts = []
    for step in resp.get("steps") or []:
        for c in (step.get("content") or []) if isinstance(step, dict) else []:
            if isinstance(c, dict) and c.get("type") == "text" and isinstance(c.get("text"), str):
                parts.append(c["text"])
    return "".join(parts).strip()


def _tok(resp: Any, *names: str) -> Optional[int]:
    u = resp.get("usage") or resp.get("usage_metadata") or resp.get("usageMetadata") if isinstance(resp, dict) else None
    if isinstance(u, dict):
        for n in names:
            if isinstance(u.get(n), int):
                return u[n]
    return None


class GeminiExtractor(Extractor):
    def __init__(self, api_key: Optional[str] = None, model: Optional[str] = None, transport: Transport = _urllib,
                 max_output_tokens: int = 2000, timeout: float = 60.0,
                 backoff: Tuple[float, ...] = (2.0, 6.0), sleep: Optional[Callable[[float], None]] = None) -> None:
        self._key = api_key or os.environ.get("GEMINI_API_KEY") or ""
        if not self._key:
            raise ExtractorError("gemini_key_missing")
        self.model = model or os.environ.get("LLM_MODEL") or DEFAULT_MODEL
        self._t, self._max, self._timeout, self._backoff, self._sleep = transport, max_output_tokens, timeout, backoff, sleep or (lambda w: time.sleep(w))

    def __repr__(self) -> str:
        return "GeminiExtractor(model=%s)" % self.model

    def extract(self, system: str, user: str) -> ExtractorReply:
        body = json.dumps({"model": self.model, "system_instruction": system, "input": user,
                           "generation_config": {"max_output_tokens": self._max},
                           "response_format": {"type": "text", "mime_type": "application/json"}}).encode()
        headers = {"x-goog-api-key": self._key, "Content-Type": "application/json", "User-Agent": "anchorline-pilot/0.1"}
        for wait in (0.0,) + tuple(self._backoff):  # temporary overload (429/5xx) is retried a couple of times
            if wait:
                self._sleep(wait)
            try:
                status, resp = self._t(URL, headers, body, self._timeout)
            except Exception as e:
                raise ExtractorError("llm_unavailable:%s" % type(e).__name__) from None
            if status not in (429, 500, 502, 503, 504):
                break
        if status != 200:
            raise ExtractorError("llm_http_%d" % status)
        text = _text(resp)
        if not text:
            raise ExtractorError("llm_empty")
        out, thought = _tok(resp, "total_output_tokens", "output_tokens"), _tok(resp, "total_thought_tokens")
        return ExtractorReply(text, self.model, _tok(resp, "total_input_tokens", "input_tokens"),
                              None if out is None else out + (thought or 0))  # thinking tokens are billed as output
