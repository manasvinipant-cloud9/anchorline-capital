import ast
import pathlib
from datetime import timedelta

from fastapi.testclient import TestClient

import anchorline.web as webmod
from anchorline.web import create_app
from anchorline.worker import IntervalJob, Worker
from helpers import Rig


def test_healthz_always_ok():
    r = Rig()
    c = TestClient(create_app(r.store, r.clock))
    assert c.get("/healthz").json()["status"] == "ok"


def test_readyz_needs_fresh_worker_heartbeat():
    r = Rig()
    c = TestClient(create_app(r.store, r.clock, stale_after_s=90))
    res = c.get("/readyz")
    assert res.status_code == 503 and res.json()["reasons"] == ["no_worker_heartbeat"]
    Worker(r.store, r.clock, [], "A").tick()
    assert c.get("/readyz").status_code == 200
    r.clock.advance(timedelta(seconds=91))
    res = c.get("/readyz")
    assert res.status_code == 503 and res.json()["reasons"] == ["worker_heartbeat_stale"]


def test_status_shows_missed_session_jobs_and_state_after_restart():
    r = Rig()
    w = Worker(r.store, r.clock, [IntervalJob("cycle", 60, lambda: "ok")], "A", r.tm)
    w.tick()
    r.store.insert_snapshot(r.clock.now(), r.broker.get_account(), [])
    c = TestClient(create_app(r.store, r.clock))  # a brand-new web process over the same DB
    s = c.get("/api/status").json()
    assert s["worker"]["holder"] == "A"
    assert s["snapshot"]["equity"] == "100000" and s["snapshot"]["stale"] is False
    assert s["jobs"][0]["job"] == "cycle"
    sess = {x["date"]: x for x in s["sessions"]}
    assert sess["2026-12-14"]["state"] == "missed" and sess["2026-12-14"]["reason"] == "system not yet deployed"
    assert s["entries_enabled"] is False


def test_status_has_no_secret_looking_fields():
    r = Rig()
    body = TestClient(create_app(r.store, r.clock)).get("/api/status").text.lower()
    for word in ("secret", "api_key", "password", "apca"):
        assert word not in body


def test_web_is_read_only_and_never_imports_execution_code():
    app = create_app(Rig().store)
    for route in app.routes:
        allowed = {"GET", "HEAD", "POST"} if route.path in ("/login", "/logout") else {"GET", "HEAD"}
        assert getattr(route, "methods", {"GET"}) <= allowed, route.path  # only sign-in/out may POST; nothing can trade
    tree = ast.parse(pathlib.Path(webmod.__file__).read_text())
    imported = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom):
            imported.add((n.module or "").split(".")[0] if n.level == 0 else (n.module or ""))
            imported.update(a.name for a in n.names)
        elif isinstance(n, ast.Import):
            imported.update(a.name for a in n.names)
    banned = {"alpaca_paper", "fake_broker", "lifecycle", "exits", "risk", "broker"}
    assert not (banned & imported), banned & imported
