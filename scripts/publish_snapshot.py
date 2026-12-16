"""Publish a sanitised read-only snapshot of the local database to the hosted dashboard. Standard library only (Python 3.9 ok).

Env: PUBLISH_URL (e.g. https://<project>.vercel.app/ingest), INGEST_SECRET (>= 32 chars), DATABASE_URL, ENTRIES_ENABLED.
Runs forever, one upload every PUBLISH_INTERVAL_S (default 300; Vercel's free Blob allows ~2,000 uploads a month, so do not go lower
than 120) and never more than MAX_PER_DAY (default 400). Failures are logged without secrets and retried next round.
"""
from __future__ import annotations

import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from anchorline.snapshot import make_snapshot, sign  # noqa: E402


def once(url: str, secret: str, db: str, entries: bool) -> str:
    body = make_snapshot(db, entries, datetime.now(timezone.utc))
    ts = int(time.time())
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "content-type": "application/gzip", "x-anchorline-ts": str(ts), "x-anchorline-sig": sign(secret, ts, body),
        "user-agent": "anchorline-publisher/1"})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return "HTTP %d (%d bytes)" % (r.status, len(body))
    except urllib.error.HTTPError as e:
        return "HTTP %d %s" % (e.code, e.read(200).decode("utf-8", "replace"))
    except (urllib.error.URLError, OSError) as e:
        return "network error %s" % type(e).__name__


def entries_flag(env_file: str, fallback: str) -> bool:
    """Re-read ENTRIES_ENABLED from the local .env each round so a restart with a new value is reflected without restarting the publisher."""
    try:
        for line in open(env_file):
            if line.startswith("ENTRIES_ENABLED="):
                return line.split("=", 1)[1].strip().strip('"').lower() == "true"
    except OSError:
        pass
    return fallback.lower() == "true"


def main() -> None:
    env = os.environ
    url, secret = env.get("PUBLISH_URL", ""), env.get("INGEST_SECRET", "")
    if not url.startswith("https://") or len(secret) < 32:
        raise SystemExit("set PUBLISH_URL (https) and INGEST_SECRET (>= 32 chars)")
    db = env.get("DATABASE_URL", "sqlite:///./local.db").replace("sqlite:///", "")
    every, cap = max(120, int(env.get("PUBLISH_INTERVAL_S", "300"))), int(env.get("MAX_PER_DAY", "400"))
    day, n = None, 0
    while True:
        today = datetime.now(timezone.utc).date()
        if today != day:
            day, n = today, 0
        if n < cap:
            n += 1
            print(datetime.now(timezone.utc).isoformat(), once(url, secret, db, entries_flag(env.get("ENV_FILE", ".env"), env.get("ENTRIES_ENABLED", "false"))), flush=True)
        time.sleep(every)


if __name__ == "__main__":
    main()
