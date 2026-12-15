"""One tiny real call to verify the Gemini request/response shape. Sends a fixed harmless prompt (no project data).
Prints the response's SHAPE (key names, short text) - never the API key."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from anchorline import gemini_extractor as g  # noqa: E402

cap = {}
def t(url, headers, body, timeout):
    s, r = g._urllib(url, headers, body, timeout)
    cap["status"], cap["resp"] = s, r
    return s, r

try:
    out = g.GeminiExtractor(transport=t, max_output_tokens=200).extract('Reply with only this JSON: {"ok": true}', "ping")
    print("OK text=%r model=%s in_tokens=%s out_tokens=%s" % (out.text[:80], out.model, out.input_tokens, out.output_tokens))
except Exception as e:
    print("FAILED:", e)
r = cap.get("resp")
if isinstance(r, dict) and "error" in r:
    print("error body:", json.dumps(r["error"])[:400])
print("http status:", cap.get("status"))
if isinstance(r, dict):
    print("top-level keys:", sorted(r.keys()))
    for k in ("usage", "usage_metadata", "usageMetadata"):
        if k in r:
            print(k, "->", json.dumps(r[k])[:300])
sys.exit(0)
