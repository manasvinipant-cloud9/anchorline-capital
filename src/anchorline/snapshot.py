"""Read-only dashboard snapshots for hosts that cannot run the worker (e.g. Vercel).

The worker's machine publishes a *sanitised, gzipped copy* of its SQLite database over HTTPS, signed with a shared secret
(HMAC-SHA256 over timestamp + body, 5-minute replay window). The hosted app stores the latest copy and serves the normal
dashboards from it, with the clock pinned to the moment the snapshot was taken, plus a banner that says how old it is.
The hosted app can never trade, read secrets, or write back: it has no broker keys, no mailbox and no way to reach the worker.
Email bodies, recipients and report bodies are removed before the copy leaves the machine.
"""
from __future__ import annotations

import gzip
import hashlib
import hmac
import json
import os
import re
import sqlite3
import tempfile
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Optional, Protocol, Tuple

MAX_BODY = 3_500_000          # request body ceiling (Vercel allows ~4.5 MB)
REPLAY_WINDOW_S = 300
BANNER_STALE_AFTER = timedelta(minutes=15)
REQUIRED_TABLES = {"snapshot", "trade", "orders", "policy_version", "job_state", "lease", "signal", "news_event"}


class Storage(Protocol):
    def get(self) -> Optional[bytes]: ...
    def put(self, data: bytes) -> None: ...


# ---- sender side (stdlib only; runs on the worker machine) ----------------------------------------------------------
def make_snapshot(db_path: str, entries_enabled: bool, now: datetime) -> bytes:
    """Consistent copy via SQLite's backup API, redacted, gzipped."""
    fd, tmp = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        src = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True, timeout=10)
        dst = sqlite3.connect(tmp)
        src.backup(dst)
        src.close()
        dst.execute("UPDATE inbound_email SET body=NULL, excerpt='', subject='[redacted]', from_addr='[redacted]', from_display='', detail=NULL")
        dst.execute("UPDATE outbox SET body_text='', body_html=NULL, recipient='[redacted]', receipt=NULL")
        # Licensed news providers (kind 'licensed_news') do not allow their text to be shown to others: keep ids, symbols, times,
        # links, our own classification and our own written claim/thesis, but withhold the licensed headline, body and quoted excerpt.
        dst.execute("UPDATE news_event SET title='[headline withheld - licensed source]', body='' "
                    "WHERE source_id IN (SELECT id FROM source WHERE kind='licensed_news')")
        dst.execute("UPDATE signal SET evidence_excerpt='[withheld - licensed source]' WHERE source_kind='licensed_news'")
        dst.execute("CREATE TABLE snapshot_meta (published_at TEXT NOT NULL, entries_enabled INTEGER NOT NULL)")
        dst.execute("INSERT INTO snapshot_meta VALUES (?, ?)", (now.astimezone(timezone.utc).isoformat(), 1 if entries_enabled else 0))
        dst.commit()
        dst.execute("VACUUM")
        dst.close()
        with open(tmp, "rb") as f:
            return gzip.compress(f.read(), 6)
    finally:
        os.unlink(tmp)


def sign(secret: str, ts: int, body: bytes) -> str:
    return hmac.new(secret.encode(), str(ts).encode() + b"." + body, hashlib.sha256).hexdigest()


# ---- receiver side ---------------------------------------------------------------------------------------------------
class IngestError(Exception):
    def __init__(self, status: int, reason: str) -> None:
        super().__init__(reason)
        self.status, self.reason = status, reason


def verify_ingest(secret: Optional[str], ts_header: str, sig_header: str, body: bytes, now_ts: float) -> bytes:
    """Returns the raw sqlite bytes or raises IngestError. Fails closed when no secret is configured."""
    if not secret or len(secret) < 32:
        raise IngestError(503, "ingest_not_configured")
    if len(body) > MAX_BODY:
        raise IngestError(413, "too_large")
    if not re.fullmatch(r"\d{9,12}", ts_header or "") or abs(now_ts - int(ts_header)) > REPLAY_WINDOW_S:
        raise IngestError(401, "bad_timestamp")
    if not hmac.compare_digest(sign(secret, int(ts_header), body), (sig_header or "").strip().lower()):
        raise IngestError(401, "bad_signature")
    try:
        raw = gzip.decompress(body)
    except (OSError, EOFError):
        raise IngestError(400, "not_gzip")
    if len(raw) > 40_000_000 or not raw.startswith(b"SQLite format 3\x00"):
        raise IngestError(400, "not_sqlite")
    fd, tmp = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        with open(tmp, "wb") as f:
            f.write(raw)
        c = sqlite3.connect(tmp)
        have = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        meta = c.execute("SELECT published_at, entries_enabled FROM snapshot_meta").fetchone() if "snapshot_meta" in have else None
        c.close()
    except sqlite3.Error:
        raise IngestError(400, "bad_database")
    finally:
        os.unlink(tmp)
    if not REQUIRED_TABLES <= have or meta is None:
        raise IngestError(400, "missing_tables")
    return raw


class SnapshotHost:
    """ASGI wrapper: /ingest + /snapshot-status here, everything else delegated to the normal dashboard app built on the latest copy."""

    def __init__(self, storage: Storage, env: Dict[str, str], build_inner: Callable[[str, bool, datetime], Any],
                 clock: Callable[[], float] = time.time, ttl_s: float = 45.0) -> None:
        self.storage, self.env, self.build_inner, self.now, self.ttl = storage, env, build_inner, clock, ttl_s
        self._inner: Any = None
        self._published: Optional[datetime] = None
        self._loaded_at = 0.0
        self._digest = ""
        self._tmp: Optional[str] = None
        self.last_error: Optional[str] = None
        self.last_ingest_at: Optional[float] = None

    def _refresh(self, force: bool = False) -> None:
        if not force and self._inner is not None and self.now() - self._loaded_at < self.ttl:
            return
        self._loaded_at = self.now()
        try:
            blob = self.storage.get()
        except Exception as e:  # storage hiccup: keep serving the last good copy
            self.last_error = "storage_get:" + type(e).__name__
            return
        if blob is not None:
            self._load(blob)

    def _load(self, blob: bytes) -> None:
        d = hashlib.sha256(blob).hexdigest()
        if d == self._digest and self._inner is not None:
            return
        fd, tmp = tempfile.mkstemp(suffix=".db", dir=tempfile.gettempdir())
        os.close(fd)
        with open(tmp, "wb") as f:
            f.write(gzip.decompress(blob))
        c = sqlite3.connect(tmp)
        pub, ent = c.execute("SELECT published_at, entries_enabled FROM snapshot_meta").fetchone()
        c.close()
        published = datetime.fromisoformat(pub)
        old = self._tmp
        self._inner, self._published, self._digest, self._tmp = self.build_inner(tmp, bool(ent), published), published, d, tmp
        self.last_error = None
        if old:
            try:
                os.unlink(old)
            except OSError:
                pass

    async def __call__(self, scope: Dict[str, Any], receive: Callable, send: Callable) -> None:
        if scope["type"] != "http":
            return
        scope = dict(scope)
        for prefix in ("/api/index", "/api"):  # Vercel routes rewritten requests by their destination path: restore the visitor's path
            if scope["path"] == prefix or scope["path"].startswith(prefix + "/"):
                scope["path"] = scope["path"][len(prefix):] or "/"
                break
        path, method = scope["path"], scope["method"]
        if path == "/ingest" and method == "POST":
            return await self._ingest(scope, receive, send)
        if path == "/healthz":
            return await self._json(send, 200, {"status": "ok"})
        if path == "/snapshot-status":
            return await self._json(send, 200, self.status())
        self._refresh()
        if self._inner is None:
            return await self._json(send, 503, {"error": "no_snapshot_yet"})
        banner = self._banner()
        started: Dict[str, Any] = {}
        chunks = []

        async def wrapped(msg: Dict[str, Any]) -> None:
            if msg["type"] == "http.response.start":
                started["msg"] = msg
                ct = dict((k.lower(), v) for k, v in msg.get("headers", [])).get(b"content-type", b"")
                started["html"] = ct.startswith(b"text/html")
                if not started["html"]:
                    await send(msg)
            elif not started.get("html"):
                await send(msg)
            else:
                chunks.append(msg.get("body", b""))
                if not msg.get("more_body"):
                    html = b"".join(chunks).decode("utf-8", "replace")
                    html = re.sub(r"(<body[^>]*>)", lambda m: m.group(1) + banner, html, count=1) if "<body" in html else banner + html
                    data = html.encode()
                    hdrs = [(k, v) for k, v in started["msg"]["headers"] if k.lower() != b"content-length"] + [(b"content-length", str(len(data)).encode())]
                    await send({**started["msg"], "headers": hdrs})
                    await send({"type": "http.response.body", "body": data})

        await self._inner(scope, receive, wrapped)

    def _banner(self) -> str:
        if self._published is None:
            return ""
        age = datetime.now(timezone.utc) - self._published
        mins = int(age.total_seconds() // 60)
        stale = age > BANNER_STALE_AFTER
        if not stale:
            return ""  # a fresh snapshot needs no banner; only the stale warning is shown
        style = "background:#fde8e8;color:#8a1c1c" if stale else "background:#eef3fb;color:#27415f"
        msg = ("DATA IS STALE: the trading computer has not published for %d min; figures below are from %s UTC." % (mins, self._published.strftime("%d %b %H:%M"))
               if stale else "Snapshot view: published %s UTC (%d min ago). Updates about every 5 minutes." % (self._published.strftime("%d %b %H:%M"), mins))
        return '<div style="%s;padding:8px 14px;font:13px system-ui">%s</div>' % (style, msg)

    def status(self) -> Dict[str, Any]:
        return {"has_snapshot": self._inner is not None, "published_at": self._published.isoformat() if self._published else None,
                "last_error": self.last_error}

    async def _ingest(self, scope: Dict[str, Any], receive: Callable, send: Callable) -> None:
        hdr = {k.decode().lower(): v.decode() for k, v in scope["headers"]}
        body = b""
        while True:
            m = await receive()
            body += m.get("body", b"")
            if len(body) > MAX_BODY:
                return await self._json(send, 413, {"error": "too_large"})
            if not m.get("more_body"):
                break
        try:
            verify_ingest(self.env.get("INGEST_SECRET"), hdr.get("x-anchorline-ts", ""), hdr.get("x-anchorline-sig", ""), body, self.now())
            self.storage.put(body)
        except IngestError as e:
            return await self._json(send, e.status, {"error": e.reason})
        except Exception as e:
            self.last_error = "storage_put:" + type(e).__name__
            return await self._json(send, 502, {"error": "storage_failed"})
        self.last_ingest_at = self.now()
        self._loaded_at = self.now()
        self._load(body)  # use the bytes we were just given; blob reads can lag a minute behind a write
        await self._json(send, 200, {"ok": True})

    @staticmethod
    async def _json(send: Callable, status: int, obj: Dict[str, Any]) -> None:
        data = json.dumps(obj).encode()
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(data)).encode()), (b"cache-control", b"no-store")]})
        await send({"type": "http.response.body", "body": data})
