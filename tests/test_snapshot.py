import asyncio
import gzip
import sqlite3
import time
from datetime import datetime, timezone
from decimal import Decimal as D

import httpx
import pytest

from anchorline.clock import FixedClock
from anchorline.dashboard import AuthConfig
from anchorline.snapshot import IngestError, SnapshotHost, make_snapshot, sign, verify_ingest
from anchorline.store import Store
from anchorline.web import create_app
from helpers import Rig, et

SECRET = "s" * 40
TOKEN = "k" * 30


class Mem:
    def __init__(self):
        self.blob = None
        self.fail_get = False

    def get(self):
        if self.fail_get:
            raise RuntimeError("boom")
        return self.blob

    def put(self, d):
        self.blob = d


def source_db(tmp_path):
    path = str(tmp_path / "w.db")
    r = Rig(et(12, 16, 10, 0), store=Store(path))
    r.store.insert_snapshot(r.clock.now(), r.broker.get_account(), r.broker.get_positions())
    r.store.inbound_add(message_id="m1", uid=1, from_addr="x@y.z", from_display="X", subject="SECRET-SUBJECT", received_at="2026-12-16T00:00:00+00:00",
                        auth_status="failed", auth_detail="[]", classification="other_sender", status="ignored_other_sender", flags="[]",
                        body_hash="h", excerpt="SECRET-EXCERPT", attachments=0, body="SECRET-BODY")
    r.store.conn.execute("INSERT INTO outbox(key,kind,recipient,subject,body_text,message_id,status,created_at) VALUES('k','daily_report','someone@example.com','s','SECRET-REPORT-BODY','mid','accepted','2026-12-16T00:00:00+00:00')")
    r.store.conn.commit()
    return path


def build(path, entries, published):
    return create_app(Store(path), clock=FixedClock(published), entries_enabled=entries, auth=AuthConfig({TOKEN: __import__("anchorline.dashboard", fromlist=["Principal"]).Principal("karthik")}, "z" * 40))


def host(mem, now=None):
    return SnapshotHost(mem, {"INGEST_SECRET": SECRET}, build, clock=now or time.time, ttl_s=0.0)


def run(coro):
    return asyncio.run(coro)


async def call(h, method, path, body=b"", headers=None, cookies=None):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=h), base_url="http://t", follow_redirects=False, cookies=cookies) as c:
        return await c.request(method, path, content=body, headers=headers or {})


def signed(body, ts=None):
    ts = int(time.time()) if ts is None else ts
    return {"x-anchorline-ts": str(ts), "x-anchorline-sig": sign(SECRET, ts, body)}


def test_snapshot_redacts_email_and_report_bodies(tmp_path):
    blob = make_snapshot(source_db(tmp_path), True, datetime.now(timezone.utc))
    raw = gzip.decompress(blob)
    for secret in (b"SECRET-BODY", b"SECRET-EXCERPT", b"SECRET-SUBJECT", b"SECRET-REPORT-BODY", b"someone@example.com"):
        assert secret not in raw
    c = sqlite3.connect(":memory:")
    c.deserialize(raw) if hasattr(c, "deserialize") else None


def test_verify_rejects_bad_signature_old_timestamp_oversize_garbage_and_missing_secret(tmp_path):
    blob = make_snapshot(source_db(tmp_path), False, datetime.now(timezone.utc))
    now = time.time()
    ts = str(int(now))
    assert verify_ingest(SECRET, ts, sign(SECRET, int(ts), blob), blob, now).startswith(b"SQLite")
    for args, code in [((SECRET, ts, "0" * 64, blob, now), 401), ((SECRET, str(int(now) - 400), sign(SECRET, int(now) - 400, blob), blob, now), 401),
                       ((SECRET, "abc", "x", blob, now), 401), ((None, ts, "x", blob, now), 503), (("short", ts, "x", blob, now), 503),
                       ((SECRET, ts, sign(SECRET, int(ts), b"x" * 10), b"x" * 10, now), 400),
                       ((SECRET, ts, sign(SECRET, int(ts), gzip.compress(b"not sqlite")), gzip.compress(b"not sqlite"), now), 400),
                       ((SECRET, ts, sign(SECRET, int(ts), b"x" * 3_600_000), b"x" * 3_600_000, now), 413)]:
        with pytest.raises(IngestError) as e:
            verify_ingest(*args)
        assert e.value.status == code
    other = sqlite3.connect(str(tmp_path / "o.db"))
    other.execute("CREATE TABLE t(a)")
    other.commit()
    other.close()
    g = gzip.compress(open(str(tmp_path / "o.db"), "rb").read())
    with pytest.raises(IngestError) as e:
        verify_ingest(SECRET, ts, sign(SECRET, int(ts), g), g, now)
    assert e.value.reason == "missing_tables"


def test_ingest_then_dashboard_end_to_end(tmp_path):
    mem, blob = Mem(), make_snapshot(source_db(tmp_path), True, datetime.now(timezone.utc))
    h = host(mem)
    assert run(call(h, "GET", "/")).status_code == 503                       # nothing published yet
    assert run(call(h, "POST", "/ingest", blob, {"x-anchorline-ts": "1", "x-anchorline-sig": "bad"})).status_code == 401
    assert mem.blob is None                                                   # a rejected upload stores nothing
    assert run(call(h, "POST", "/ingest", blob, signed(blob))).status_code == 200 and mem.blob == blob
    r = run(call(h, "GET", "/karthik"))
    assert r.status_code == 303                                               # dashboards still need a token
    login = run(call(h, "POST", "/login", b"token=" + TOKEN.encode(), {"content-type": "application/x-www-form-urlencoded"}))
    assert login.status_code == 303
    page = run(call(h, "GET", "/karthik", cookies=login.cookies))
    assert page.status_code == 200 and "Snapshot view: published" not in page.text and "SECRET" not in page.text
    wrong = run(call(h, "POST", "/login", b"token=" + (b"x" * 30), {"content-type": "application/x-www-form-urlencoded"}))
    assert wrong.status_code != 303 or "karthik" not in wrong.headers.get("location", "")


def test_stale_banner_and_storage_outage_keeps_last_good_copy(tmp_path):
    mem = Mem()
    blob = make_snapshot(source_db(tmp_path), False, datetime(2020, 1, 1, tzinfo=timezone.utc))   # published long ago
    h = host(mem)
    run(call(h, "POST", "/ingest", blob, signed(blob)))
    login = run(call(h, "POST", "/login", b"token=" + TOKEN.encode(), {"content-type": "application/x-www-form-urlencoded"}))
    assert "DATA IS STALE" in run(call(h, "GET", "/karthik", cookies=login.cookies)).text
    mem.fail_get = True
    assert run(call(h, "GET", "/karthik", cookies=login.cookies)).status_code == 200
    assert run(call(h, "GET", "/snapshot-status")).json()["last_error"].startswith("storage_get")


def test_ingest_without_secret_fails_closed(tmp_path):
    blob = make_snapshot(source_db(tmp_path), False, datetime.now(timezone.utc))
    h = SnapshotHost(Mem(), {}, build)
    assert run(call(h, "POST", "/ingest", blob, signed(blob))).status_code == 503


def test_vercel_rewritten_paths_are_mapped_back_to_the_visitors_path(tmp_path):
    mem, blob = Mem(), make_snapshot(source_db(tmp_path), True, datetime.now(timezone.utc))
    h = host(mem)
    assert run(call(h, "GET", "/api/index/healthz")).json() == {"status": "ok"}
    assert run(call(h, "GET", "/api/index/snapshot-status")).json()["has_snapshot"] is False
    assert run(call(h, "POST", "/api/index/ingest", blob, signed(blob))).status_code == 200
    r = run(call(h, "GET", "/api/index/karthik"))
    assert r.status_code == 303 and r.headers["location"] == "/login"
    assert run(call(h, "GET", "/api/index")).text == run(call(h, "GET", "/")).text      # bare destination = site root


def test_open_link_mode_needs_no_code_but_the_default_still_requires_one(tmp_path):
    from anchorline.dashboard import Principal
    blob = make_snapshot(source_db(tmp_path), False, datetime.now(timezone.utc))
    closed, opened = host(Mem()), host(Mem())

    def build_open(path, entries, published):
        a = AuthConfig({TOKEN: Principal("karthik")}, "z" * 40)
        a.public = True
        return create_app(Store(path), clock=FixedClock(published), entries_enabled=entries, auth=a)
    opened.build_inner = build_open
    for h in (closed, opened):
        run(call(h, "POST", "/ingest", blob, signed(blob)))
    assert run(call(closed, "GET", "/karthik")).status_code == 303
    pub = run(call(opened, "GET", "/karthik"))
    assert pub.status_code == 200 and "SECRET" not in pub.text and "x@y.z" not in pub.text
    assert run(call(opened, "GET", "/anand")).status_code == 200
    assert run(call(opened, "GET", "/")).status_code == 303 and run(call(opened, "GET", "/")).headers["location"] == "/karthik"
    assert AuthConfig.from_env({"DASH_PUBLIC": "true"}).public and not AuthConfig.from_env({}).public and not AuthConfig.from_env({"DASH_PUBLIC": "false"}).public


def test_snapshot_withholds_licensed_news_text_but_keeps_other_sources(tmp_path):
    path = source_db(tmp_path)
    con = sqlite3.connect(path)
    con.execute("INSERT OR REPLACE INTO source(id,name,kind) VALUES('alpaca_news','Alpaca News','licensed_news'),('prnewswire','PR Newswire','issuer_ir')")
    for i, sid in enumerate(("alpaca_news", "prnewswire"), 1):
        con.execute("INSERT INTO news_event(source_id,provider_id,canonical_url,original_url,title,publisher,first_seen_at,fetched_at,content_hash,body,symbol,status) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?, 'accepted')",
                    (sid, "p%d" % i, "https://x.example/%d" % i, "https://x.example/%d" % i, "HEADLINE-%s" % sid, "pub",
                     "2026-12-16T00:00:00+00:00", "2026-12-16T00:00:00+00:00", "h%d" % i, "BODY-%s" % sid, "AAPL"))
        con.execute("INSERT INTO signal(cluster_id,event_id,symbol,url,decision,source_kind,evidence_excerpt,created_at) VALUES(?,?,?,?,?,?,?,?)",
                    (i, i, "AAPL", "https://x.example/%d" % i, "rejected", "licensed_news" if i == 1 else "issuer_ir", "QUOTE-%s" % sid,
                     "2026-12-16T00:00:00+00:00"))
    con.commit()
    con.close()
    raw = gzip.decompress(make_snapshot(path, True, datetime.now(timezone.utc)))
    out = tmp_path / "snap.db"
    out.write_bytes(raw)
    c = sqlite3.connect(str(out))
    assert b"HEADLINE-alpaca_news" not in raw and b"BODY-alpaca_news" not in raw and b"QUOTE-alpaca_news" not in raw
    assert c.execute("select title, body from news_event where source_id='prnewswire'").fetchone() == ("HEADLINE-prnewswire", "BODY-prnewswire")
    assert c.execute("select evidence_excerpt from signal where source_kind='issuer_ir'").fetchone()[0] == "QUOTE-prnewswire"
    assert c.execute("select count(*) from news_event where source_id='alpaca_news' and symbol='AAPL'").fetchone()[0] == 1  # id, symbol, link kept
