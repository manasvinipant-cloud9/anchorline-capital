"""Claude-backed Extractor (the LLM proposes; deterministic code verifies - see extract.py).

Uses the official Anthropic SDK. Credentials come from the host environment (ANTHROPIC_API_KEY) and are never logged
or sent anywhere else. The article is sent as untrusted data under the extraction system prompt. Every API failure,
refusal or truncation becomes ExtractorError (the caller retries; nothing is guessed). No tools are given to the model.
Model id is configurable (LLM_MODEL); default claude-opus-5-5. Token usage is returned for the cost ledger.
"""
from __future__ import annotations

import os
from typing import Any, Optional

from .extract import Extractor, ExtractorError, ExtractorReply

DEFAULT_MODEL = "claude-opus-5-5"


class AnthropicExtractor(Extractor):
    def __init__(self, client: Any = None, model: Optional[str] = None, max_tokens: int = 2000, effort: str = "low") -> None:
        if client is None:  # pragma: no cover - needs the SDK and a credential
            import anthropic
            client = anthropic.Anthropic(max_retries=2, timeout=60.0)
        self.client, self.model, self.max_tokens, self.effort = client, model or os.environ.get("LLM_MODEL") or DEFAULT_MODEL, max_tokens, effort

    def extract(self, system: str, user: str) -> ExtractorReply:
        try:
            r = self.client.messages.create(
                model=self.model, max_tokens=self.max_tokens, system=system,
                output_config={"effort": self.effort},
                messages=[{"role": "user", "content": user}])
        except Exception as e:  # SDK typed errors, network, auth: all mean "no extraction this time"
            raise ExtractorError("llm_unavailable:%s" % type(e).__name__) from e
        if getattr(r, "stop_reason", None) in ("refusal", "max_tokens"):
            raise ExtractorError("llm_%s" % r.stop_reason)
        text = "".join(b.text for b in getattr(r, "content", []) if getattr(b, "type", "") == "text").strip()
        if not text:
            raise ExtractorError("llm_empty")
        u = getattr(r, "usage", None)
        return ExtractorReply(text, getattr(r, "model", self.model), getattr(u, "input_tokens", None), getattr(u, "output_tokens", None))
