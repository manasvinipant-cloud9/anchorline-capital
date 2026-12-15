"""Read-only web process: health, readiness and a status API. It never submits orders and
imports no broker or execution code (enforced by a test). Dashboards live in dashboard.py."""
from __future__ import annotations

import os
from datetime import datetime
from typing import Optional

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from . import calendar_xnys as cal
from .clock import Clock, SystemClock
from .dashboard import AuthConfig, install as install_dashboards
from .sessions import pilot_sessions
from .store import Store


def create_app(store: Store, clock: Optional[Clock] = None, stale_after_s: int = 90,
               lease_name: str = "trader", entries_enabled: bool = False,
               auth: Optional[AuthConfig] = None) -> FastAPI:
    clock = clock or SystemClock()
    app = FastAPI(title="Anchorline pilot", docs_url=None, redoc_url=None, openapi_url=None)

    def age(ts: Optional[str]) -> Optional[float]:
        return None if ts is None else (clock.now() - datetime.fromisoformat(ts)).total_seconds()

    @app.get("/healthz")
    def healthz():
        return {"status": "ok", "time": clock.now().isoformat()}

    @app.get("/readyz")
    def readyz():
        reasons = []
        try:
            store._q("SELECT 1")
        except Exception:
            reasons.append("database_unreachable")
        lease = store.get_lease(lease_name) if not reasons else None
        if not reasons:
            hb = age(lease["heartbeat_at"]) if lease else None
            if hb is None:
                reasons.append("no_worker_heartbeat")
            elif hb > stale_after_s:
                reasons.append("worker_heartbeat_stale")
        body = {"ready": not reasons, "reasons": reasons}
        return JSONResponse(body, status_code=200 if not reasons else 503)

    @app.get("/api/status")
    def status():
        now = clock.now()
        lease = store.get_lease(lease_name)
        snap = store.latest_snapshot()
        return {
            "time": now.isoformat(),
            "entries_enabled": entries_enabled,
            "worker": None if not lease else {
                "holder": lease["holder"], "epoch": lease["epoch"], "heartbeat_age_s": age(lease["heartbeat_at"])},
            "snapshot": None if not snap else {
                "ts": snap["ts"], "age_s": age(snap["ts"]), "equity": snap["equity"], "cash": snap["cash"],
                "stale": age(snap["ts"]) > stale_after_s * 4},
            "jobs": [{"job": j["job"], "key": j["key"], "status": j["status"], "attempts": j["attempts"],
                      "next_attempt_at": j["next_attempt_at"]} for j in store.job_states()],
            "sessions": [{"date": s.date.isoformat(), "state": s.state.value, "reason": s.reason}
                         for s in pilot_sessions(now)],
            "completed_trades": store.completed_count(),
            "quarantined_positions": len(store.quarantine_list()),
            "market_open_now": cal.is_market_open(now),
        }

    install_dashboards(app, store, clock, auth or AuthConfig({}), entries_enabled)  # no tokens => every dashboard is closed
    return app


def app_factory() -> FastAPI:  # pragma: no cover - uvicorn --factory entrypoint
    from .config import load_settings
    s = load_settings()
    return create_app(Store(s.database_url.replace("sqlite:///", "")), entries_enabled=s.entries_enabled,
                      auth=AuthConfig.from_env(dict(os.environ)))
