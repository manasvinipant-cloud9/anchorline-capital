"""Server-rendered dashboards for three audiences. Read-only: GET pages plus login/logout.

Access control is enforced here, on the server, for every request:
  * a principal is established from a signed, expiring, HttpOnly cookie (issued by POST /login with a role token)
    or from an `Authorization: Bearer <token>` header;
  * role tokens come from environment variables only (DASH_TOKEN_KARTHIK, DASH_TOKEN_ANAND, DASH_TOKEN_FAMILY_F01..F14,
    each >= 24 chars); a role with no token configured is disabled (fail closed);
  * `karthik` may view everything, `anand` only the summary, a family principal only its own family page.
No scripts are served. Money figures are paper-account figures; the family view is an ILLUSTRATIVE equal split.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import re
import secrets
import time
import urllib.parse
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from . import calendar_xnys as cal
from .clock import Clock
from .costs import daily_costs, describe_day
from .learning import MIN_OBS, multiplier
from .news_store import NewsRepo
from .phasec_store import PhaseCRepo
from .pilot import MISSED_SESSIONS
from .sessions import pilot_sessions
from .store import Store
from .ui_news import page_centre, page_event, page_ticker
from .ui_pages import (Ctx, overview_anand, overview_family, overview_karthik, page_candidate, page_decisions, page_market, page_news,
                       page_portfolio, page_position, page_risk, page_system)

D = Decimal
START_EQUITY = D("100000")
N_FAMILIES = 14
FAMILY_RE = re.compile(r"^f(0[1-9]|1[0-4])$")
MIN_TOKEN_LEN = 24
SESSION_TTL_S = 8 * 3600
STALE_AFTER = timedelta(minutes=15)
COOKIE = "anchorline_session"


class Principal:
    def __init__(self, role: str, family: Optional[str] = None) -> None:
        self.role, self.family = role, family


class AuthConfig:
    def __init__(self, tokens: Dict[str, Principal], secret: Optional[str] = None) -> None:
        self.tokens = {t: p for t, p in tokens.items() if len(t) >= MIN_TOKEN_LEN}  # short tokens are ignored
        self.secret = (secret or secrets.token_urlsafe(32)).encode()
        self.ephemeral_secret = secret is None
        self.public = False  # True only for the hosted read-only snapshot, where the owner chose an open link (DASH_PUBLIC=true)

    @classmethod
    def from_env(cls, env: Dict[str, str]) -> "AuthConfig":
        toks: Dict[str, Principal] = {}
        if env.get("DASH_TOKEN_KARTHIK"):
            toks[env["DASH_TOKEN_KARTHIK"]] = Principal("karthik")
        if env.get("DASH_TOKEN_ANAND"):
            toks[env["DASH_TOKEN_ANAND"]] = Principal("anand")
        for k, v in env.items():
            m = re.match(r"^DASH_TOKEN_FAMILY_F(\d\d)$", k)
            if m and v and FAMILY_RE.match("f" + m.group(1)):
                toks[v] = Principal("family", "f" + m.group(1))
        cfg = cls(toks, env.get("DASH_SESSION_SECRET") or None)
        cfg.public = env.get("DASH_PUBLIC", "").strip().lower() == "true"
        return cfg

    def match(self, presented: str) -> Optional[Principal]:
        found = None
        for t, p in self.tokens.items():  # compare against all, constant time each
            if hmac.compare_digest(t.encode(), presented.encode()):
                found = p
        return found

    def sign(self, p: Principal, now: float) -> str:
        body = base64.urlsafe_b64encode(json.dumps({"r": p.role, "f": p.family, "x": int(now + SESSION_TTL_S)}).encode()).decode()
        sig = hmac.new(self.secret, body.encode(), hashlib.sha256).hexdigest()
        return body + "." + sig

    def verify(self, cookie: str, now: float) -> Optional[Principal]:
        try:
            body, sig = cookie.rsplit(".", 1)
            if not hmac.compare_digest(sig, hmac.new(self.secret, body.encode(), hashlib.sha256).hexdigest()):
                return None
            d = json.loads(base64.urlsafe_b64decode(body.encode()))
            if d["x"] < now or d["r"] not in ("karthik", "anand", "family"):
                return None
            if d["r"] == "family" and not FAMILY_RE.match(str(d["f"])):
                return None
            # the role must still be configured (rotating/removing a token revokes its sessions)
            if not any(p.role == d["r"] and p.family == d["f"] for p in self.tokens.values()):
                return None
            return Principal(d["r"], d["f"])
        except Exception:
            return None


# ---------------------------------------------------------------------------------------------
# data
# ---------------------------------------------------------------------------------------------
from .ui_kit import CSS, esc, fts, money, pct, qty, safe_link, smoney  # noqa: E402,F401  (single source of truth)


def collect(store: Store, now: datetime) -> Dict[str, Any]:
    snap = store.latest_snapshot()
    lease = store.get_lease("trader")
    equity = D(snap["equity"]) if snap else None
    snap_age = (now - datetime.fromisoformat(snap["ts"])) if snap else None
    trades = store.all_trades()
    closed = [t for t in trades if t["state"] == "closed"]
    realized = sum((D(t["realized_pnl"]) for t in closed if t["realized_pnl"] is not None), D(0))
    rows = []
    sig_repo = NewsRepo(store)
    for t in trades:
        fills = store.fills_for_trade(t["id"])
        b = [f for f in fills if f["side"] == "buy"]
        s = [f for f in fills if f["side"] == "sell"]
        bq, sq = sum((D(f["qty"]) for f in b), D(0)), sum((D(f["qty"]) for f in s), D(0))
        bv, sv = sum((D(f["qty"]) * D(f["price"]) for f in b), D(0)), sum((D(f["qty"]) * D(f["price"]) for f in s), D(0))
        sig = sig_repo.signal_for_trade(t["id"])
        rows.append({"t": t, "buy_qty": bq, "held": bq - sq, "avg_buy": bv / bq if bq else None,
                     "avg_sell": sv / sq if sq else None, "sig": sig,
                     "pnl": D(t["realized_pnl"]) if t["realized_pnl"] is not None else None})
    series = []
    last_day = None
    for r in store._q("SELECT ts, equity FROM snapshot ORDER BY id"):
        series.append((datetime.fromisoformat(r["ts"]), D(r["equity"])))
    if len(series) > 240:  # downsample evenly, always keep first and last
        step = len(series) / 239.0
        series = [series[int(i * step)] for i in range(239)] + [series[-1]]
    stale_reasons = []
    if snap is None:
        stale_reasons.append("No portfolio snapshot has been recorded yet.")
    elif snap_age > STALE_AFTER:
        stale_reasons.append("Portfolio data is stale: last update %s (%d min ago)." % (fts(snap["ts"]), snap_age.total_seconds() // 60))
    if lease is None or (now - datetime.fromisoformat(lease["heartbeat_at"])) > timedelta(seconds=90):
        stale_reasons.append("The trading worker has no recent heartbeat; figures may not be current.")
    return {"now": now, "snap": snap, "equity": equity, "snap_age": snap_age, "stale": stale_reasons,
            "ret_pct": ((equity - START_EQUITY) / START_EQUITY * 100) if equity is not None else None,
            "pnl_total": (equity - START_EQUITY) if equity is not None else None, "realized": realized,
            "trades": rows, "n_closed": len(closed), "series": series,
            "positions": json.loads(snap["positions"]) if snap else [],
            "open_n": sum(1 for t in trades if t["state"] in ("open", "exit_pending", "entry_pending", "unknown"))}


# ---------------------------------------------------------------------------------------------
# rendering: the redesigned pages live in ui_pages.py; this file keeps auth, routing and data collection
# ---------------------------------------------------------------------------------------------
def page(title: str, body: str, nav: str = "") -> str:
    """Minimal standalone page (sign-in, access denied, errors). No navigation chrome, no scripts."""
    return ("<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            "<title>%s \u2013 Anchorline Capital</title><style>%s</style></head><body><main id=\"main\" class=\"content\" style=\"max-width:560px;padding-top:8vh\">"
            "<p class=\"brand\" style=\"color:var(--ink)\"><span class=\"mark\" aria-hidden=\"true\" style=\"color:#fff\">\u2693</span><span>Anchorline Capital<small style=\"color:var(--ink-3)\">Paper-trading pilot</small></span></p>"
            "%s</main></body></html>" % (esc(title), CSS, body))


LOGIN = ('<div class="card"><h1 style="font-size:1.2rem">Sign in</h1><p>Enter the access code you were given for this dashboard.</p>'
         '<form method="post" action="/login"><label for="t">Access code</label><br><input id="t" name="token" type="password" '
         'autocomplete="off" required style="width:100%%"><p><button class="btn" type="submit">Open dashboard</button></p>%s</form></div>')


# ---------------------------------------------------------------------------------------------
# routes
# ---------------------------------------------------------------------------------------------
SEC_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
               "Referrer-Policy": "no-referrer",
               "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"}


def install(app: FastAPI, store: Store, clock: Clock, auth: AuthConfig, entries_enabled: bool = False) -> None:
    fails: Dict[str, List[float]] = {}

    def respond(html_body: str, status: int = 200) -> HTMLResponse:
        return HTMLResponse(html_body, status_code=status, headers=SEC_HEADERS)

    def principal(request: Request) -> Optional[Principal]:
        now = clock.now().timestamp()
        ah = request.headers.get("authorization", "")
        if ah.lower().startswith("bearer "):
            p = auth.match(ah[7:].strip())
            if p:
                return p
        ck = request.cookies.get(COOKIE)
        found = auth.verify(ck, now) if ck else None
        if found is None and auth.public:
            return Principal("karthik")  # open link: everyone sees the full read-only view
        return found

    def denied(p: Optional[Principal]) -> Response:
        if p is None:
            return RedirectResponse("/login", status_code=303, headers=SEC_HEADERS)
        return respond(page("Not allowed", '<div class="card"><p>You do not have access to this page.</p><p><a href="%s">Go to your dashboard</a></p></div>'
                            % esc(home_for(p))), 403)

    def home_for(p: Principal) -> str:
        return {"karthik": "/karthik", "anand": "/anand"}.get(p.role) or "/family/%s" % p.family

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request):
        p = principal(request)
        if p:
            return RedirectResponse(home_for(p), status_code=303, headers=SEC_HEADERS)
        snap = store.latest_snapshot()
        body = ('<div class="note"><strong>Anchorline Capital paper-trading pilot.</strong> Pretend money only. '
                'Sign in to see the dashboard for your role.</div>' + LOGIN % "")
        return respond(page("Anchorline pilot dashboard", body))

    @app.get("/login", response_class=HTMLResponse)
    def login_page():
        return respond(page("Sign in", LOGIN % ""))

    @app.post("/login")
    async def login(request: Request):
        ip = (request.client.host if request.client else "?")
        now = clock.now().timestamp()
        recent = [t for t in fails.get(ip, []) if now - t < 300]
        if len(recent) >= 5:
            return respond(page("Sign in", LOGIN % '<p role="alert">Too many attempts. Try again in a few minutes.</p>'), 429)
        raw = (await request.body())[:2048].decode("utf-8", "replace")
        token = urllib.parse.parse_qs(raw).get("token", [""])[0].strip()
        p = auth.match(token) if token else None
        if p is None:
            fails[ip] = recent + [now]
            return respond(page("Sign in", LOGIN % '<p role="alert">That access code was not recognised.</p>'), 401)
        fails.pop(ip, None)
        resp = RedirectResponse(home_for(p), status_code=303, headers=SEC_HEADERS)
        resp.set_cookie(COOKIE, auth.sign(p, now), max_age=SESSION_TTL_S, httponly=True, samesite="strict",
                        secure=request.url.scheme == "https", path="/")
        return resp

    @app.post("/logout")
    def logout():
        resp = RedirectResponse("/login", status_code=303, headers=SEC_HEADERS)
        resp.delete_cookie(COOKIE, path="/")
        return resp

    def ctx(p: Principal, family: Optional[str] = None, q: Optional[Dict[str, str]] = None) -> Ctx:
        return Ctx(store, collect(store, clock.now()), clock.now(), entries_enabled, p.role, p.family or family, q)

    def guarded(p: Principal, request: Request, build) -> Response:
        """Render a page; any internal failure becomes a calm 503 page (no stack trace, no internals)."""
        try:
            out = build(ctx(p, None, q_of(request)))
        except Exception:
            return respond(page("Temporarily unavailable", '<div class="alert bad" role="alert"><span class="ic" aria-hidden="true"><span>!</span></span><div><strong>This page could not be built right now.</strong>'
                                'The data store may be unavailable. Nothing was changed. Try again in a minute.</div></div><p><a href="%s">Back to your dashboard</a></p>' % esc(home_for(p))), 503)
        return out if isinstance(out, Response) else respond(out)

    def allowed(p: Optional[Principal], roles: Tuple[str, ...]) -> bool:
        return p is not None and p.role in roles

    def q_of(request: Request) -> Dict[str, str]:
        return {k: v[:40] for k, v in list(request.query_params.items())[:12]}

    def not_found(p: Principal) -> Response:
        return respond(page("Not found", '<div class="card"><p>That record does not exist.</p><p><a href="%s">Back to your dashboard</a></p></div>' % esc(home_for(p))), 404)

    @app.get("/anand", response_class=HTMLResponse)
    def anand(request: Request):
        p = principal(request)
        if not allowed(p, ("karthik", "anand")):
            return denied(p)
        return guarded(p, request, lambda x: x.page("Executive summary", overview_anand(x), "anand" if p.role == "karthik" else "overview"))

    @app.get("/karthik", response_class=HTMLResponse)
    def karthik(request: Request):
        p = principal(request)
        if not allowed(p, ("karthik",)):
            return denied(p)
        return guarded(p, request, lambda x: x.page("Overview", overview_karthik(x), "overview"))

    @app.get("/family/{fid}", response_class=HTMLResponse)
    def family(fid: str, request: Request):
        p = principal(request)
        if p is None:
            return denied(None)
        if p.role == "family" and p.family != fid:
            return denied(p)  # one family can never read another's page; no existence oracle
        if p.role == "anand":
            return denied(p)
        if not FAMILY_RE.match(fid):
            return respond(page("Not found", '<div class="card"><p>No such family view.</p></div>'), 404)
        return guarded(p, request, lambda x: x.page("Family view (illustrative share)", overview_family(x, fid), "overview" if p.role == "family" else "family"))

    @app.get("/portfolio", response_class=HTMLResponse)
    def portfolio_page(request: Request):
        p = principal(request)
        if not allowed(p, ("karthik", "anand")):
            return denied(p)
        return guarded(p, request, lambda x: x.page("Portfolio", page_portfolio(x, q_of(request)), "portfolio"))

    @app.get("/portfolio/position/{tid}", response_class=HTMLResponse)
    def position_page(tid: str, request: Request):
        p = principal(request)
        if not allowed(p, ("karthik",)):
            return denied(p)
        if not tid.isdigit():
            return not_found(p)
        return guarded(p, request, lambda x: (lambda h: x.page("Position detail", h, "portfolio") if h else not_found(p))(page_position(x, int(tid))))

    @app.get("/market", response_class=HTMLResponse)
    def market_page(request: Request):
        p = principal(request)
        if not allowed(p, ("karthik",)):
            return denied(p)
        return guarded(p, request, lambda x: x.page("Market & News", page_market(x, q_of(request)), "market"))

    @app.get("/news", response_class=HTMLResponse)
    def news_centre(request: Request):
        p = principal(request)
        if not allowed(p, ("karthik",)):
            return denied(p)
        return guarded(p, request, lambda x: x.page("News Intelligence", page_centre(x, q_of(request)), "news"))

    @app.get("/news/event/{eid}", response_class=HTMLResponse)
    def news_event_page(eid: str, request: Request):
        p = principal(request)
        if not allowed(p, ("karthik",)):
            return denied(p)
        if not eid.isdigit():
            return not_found(p)
        return guarded(p, request, lambda x: (lambda h: x.page("News event", h, "news") if h else not_found(p))(page_event(x, int(eid))))

    @app.get("/news/ticker/{sym}", response_class=HTMLResponse)
    def news_ticker_page(sym: str, request: Request):
        p = principal(request)
        if not allowed(p, ("karthik",)):
            return denied(p)
        if not re.fullmatch(r"[A-Za-z0-9.\-]{1,8}", sym):
            return not_found(p)
        return guarded(p, request, lambda x: (lambda h: x.page("Ticker news", h, "news") if h else not_found(p))(page_ticker(x, sym)))

    @app.get("/market/news/{eid}", response_class=HTMLResponse)
    def news_page(eid: str, request: Request):
        p = principal(request)
        if not allowed(p, ("karthik",)):
            return denied(p)
        if not eid.isdigit():
            return not_found(p)
        return guarded(p, request, lambda x: (lambda h: x.page("News item", h, "market") if h else not_found(p))(page_news(x, int(eid))))

    @app.get("/decisions", response_class=HTMLResponse)
    def decisions_page(request: Request):
        p = principal(request)
        if not allowed(p, ("karthik",)):
            return denied(p)
        return guarded(p, request, lambda x: x.page("AI Decisions", page_decisions(x, q_of(request)), "decisions"))

    @app.get("/decisions/{sid}", response_class=HTMLResponse)
    def decision_page(sid: str, request: Request):
        p = principal(request)
        if not allowed(p, ("karthik",)):
            return denied(p)
        if not sid.isdigit():
            return not_found(p)
        return guarded(p, request, lambda x: (lambda h: x.page("Decision record", h, "decisions") if h else not_found(p))(page_candidate(x, int(sid))))

    @app.get("/risk", response_class=HTMLResponse)
    def risk_page(request: Request):
        p = principal(request)
        if not allowed(p, ("karthik", "anand")):
            return denied(p)
        return guarded(p, request, lambda x: x.page("Risk & Compliance", page_risk(x), "risk"))

    @app.get("/system", response_class=HTMLResponse)
    def system_page(request: Request):
        p = principal(request)
        if not allowed(p, ("karthik", "anand")):
            return denied(p)
        return guarded(p, request, lambda x: x.page("System Monitor", page_system(x), "system"))
