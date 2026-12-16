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
def esc(x: Any) -> str:
    return html.escape("" if x is None else str(x), quote=True)


def money(v: Optional[Decimal]) -> str:
    return "n/a" if v is None else ("-" if v < 0 else "") + "${:,.2f}".format(abs(v))


def smoney(v: Optional[Decimal]) -> str:
    return "n/a" if v is None else ("+" if v > 0 else "") + money(v)


def pct(v: Optional[Decimal]) -> str:
    return "n/a" if v is None else "{:+.2f}%".format(v)


def qty(q: Decimal) -> str:
    return str(int(q)) if q == q.to_integral_value() else format(q.normalize(), "f")


def fts(s: Optional[str]) -> str:
    if not s:
        return ""
    return datetime.fromisoformat(s).astimezone(cal.NY).strftime("%a %d %b %H:%M ET")


def safe_link(url: str) -> str:
    u = esc(url)
    if url.lower().startswith("https://"):
        return '<a href="%s" rel="noopener noreferrer nofollow" target="_blank">%s</a>' % (u, u)
    return u + " (not a verified https link)"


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
# rendering
# ---------------------------------------------------------------------------------------------
CSS = """
:root{--bg:#f6f7f9;--card:#fff;--ink:#14181f;--mute:#4b5563;--line:#d5dae1;--accent:#0b5cad;--warn:#8a4b00;--warnbg:#fff4e0;--bad:#9b1c1c;--good:#146c2e}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 system-ui,-apple-system,Segoe UI,sans-serif}
header,main{max-width:1100px;margin:0 auto;padding:12px 16px}header{display:flex;flex-wrap:wrap;gap:8px;justify-content:space-between;align-items:center}
h1{font-size:1.3rem;margin:0}h2{font-size:1.1rem;margin:0 0 8px}.grid{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(170px,1fr))}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px;margin-bottom:12px}.grid .card{margin:0}
.k{color:var(--mute);font-size:.85rem}.v{font-size:1.4rem;font-weight:650}.good{color:var(--good)}.bad{color:var(--bad)}
.banner{border:1px solid #e0b36a;background:var(--warnbg);color:var(--warn);border-radius:10px;padding:10px 14px;margin-bottom:12px}
.note{border-left:4px solid var(--accent);background:#eef5fc;padding:8px 12px;margin-bottom:12px;border-radius:4px}
.wrap{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:.92rem}th,td{padding:6px 8px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
th{background:#eef1f5}a{color:var(--accent)}a:focus,button:focus,input:focus,summary:focus{outline:3px solid #f5a623;outline-offset:2px}
nav a{margin-right:12px}input,button{font:inherit;padding:8px 10px;border:1px solid #8a94a3;border-radius:6px}button{background:var(--accent);color:#fff;border-color:var(--accent);cursor:pointer}
svg{width:100%;height:auto;display:block}.small{font-size:.85rem;color:var(--mute)}details{margin-top:8px}
@media (max-width:600px){.v{font-size:1.2rem}table{font-size:.85rem}}
"""


def page(title: str, body: str, nav: str = "") -> str:
    return ("<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            "<title>%s</title><style>%s</style></head><body><header><h1>%s</h1><nav aria-label=\"Main\">%s</nav></header>"
            "<main id=\"main\">%s</main></body></html>" % (esc(title), CSS, esc(title), nav, body))


def banners(c: Dict[str, Any], entries_enabled: bool) -> str:
    out = ['<div class="note"><strong>Paper-trading pilot.</strong> Pretend money in an Alpaca paper account. '
           'Learning exercise, not investment advice. Data as of %s.</div>' % esc(fts(c["snap"]["ts"]) if c["snap"] else "no data yet")]
    for s in c["stale"]:
        out.append('<div class="banner" role="alert"><strong>Warning:</strong> %s</div>' % esc(s))
    if not entries_enabled:
        out.append('<div class="banner"><strong>New entries are switched off.</strong> The system will not open positions until it is enabled; exits still run.</div>')
    for d, why in sorted(MISSED_SESSIONS.items()):
        out.append('<div class="note">%s: <strong>missed session</strong> (%s). No activity is recorded or backdated.</div>' % (esc(d.strftime("%a %d %b %Y")), esc(why)))
    return "".join(out)


def tile(label: str, value: str, cls: str = "") -> str:
    return '<div class="card"><div class="k">%s</div><div class="v %s">%s</div></div>' % (esc(label), cls, value)


def cls_for(v: Optional[Decimal]) -> str:
    return "" if v is None or v == 0 else ("good" if v > 0 else "bad")


def chart(series: List[Tuple[datetime, Decimal]], scale: Decimal = D(1), label: str = "Portfolio value") -> str:
    if len(series) < 2:
        return '<p class="small">Not enough data yet to draw a chart (need at least two readings).</p>'
    base = START_EQUITY * scale
    vals = [v * scale for _, v in series]
    lo, hi = min(vals + [base]), max(vals + [base])
    span = (hi - lo) or D(1)
    pad = span * D("0.08")
    lo, hi = lo - pad, hi + pad
    W, H, L, R, T, B = 640, 220, 84, 12, 10, 26
    t0, t1 = series[0][0].timestamp(), series[-1][0].timestamp()
    tspan = (t1 - t0) or 1

    def X(ts: datetime) -> float:
        return L + (ts.timestamp() - t0) / tspan * (W - L - R)

    def Y(v: Decimal) -> float:
        return T + float((hi - v) / (hi - lo)) * (H - T - B)
    pts = " ".join("%.1f,%.1f" % (X(ts), Y(v * scale)) for ts, v in series)
    summary = "%s from %s to %s; lowest %s, highest %s; starting value %s." % (
        label, money(vals[0]), money(vals[-1]), money(min(vals)), money(max(vals)), money(base))
    ticks = "".join('<text x="%d" y="%.1f" font-size="11" fill="#4b5563" text-anchor="end">%s</text>' % (L - 6, Y(v) + 4, esc(money(v)))
                    for v in (lo + pad, (lo + hi) / 2, hi - pad))
    first_lbl, last_lbl = fts(series[0][0].isoformat()), fts(series[-1][0].isoformat())
    rows = "".join("<tr><td>%s</td><td>%s</td></tr>" % (esc(fts(ts.isoformat())), esc(money(v * scale)))
                   for ts, v in series[:: max(1, len(series) // 30)])
    return ('<svg viewBox="0 0 %d %d" role="img" aria-labelledby="ct cd"><title id="ct">%s over time</title><desc id="cd">%s</desc>'
            '<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="#6b7280" stroke-dasharray="5 4"/>'
            '<text x="%d" y="%.1f" font-size="11" fill="#4b5563">start %s</text>%s'
            '<polyline points="%s" fill="none" stroke="#0b5cad" stroke-width="2.5"/>'
            '<text x="%d" y="%d" font-size="11" fill="#4b5563">%s</text><text x="%d" y="%d" font-size="11" fill="#4b5563" text-anchor="end">%s</text></svg>'
            '<details><summary>Show the chart as a table</summary><div class="wrap"><table><caption class="small">%s</caption>'
            '<thead><tr><th scope="col">Time</th><th scope="col">Value</th></tr></thead><tbody>%s</tbody></table></div></details>'
            % (W, H, esc(label), esc(summary), L, W - R, Y(base), Y(base), L + 4, Y(base) - 4, esc(money(base)), ticks, pts,
               L, H - 6, esc(first_lbl), W - R, H - 6, esc(last_lbl), esc(summary), rows))


def sessions_table(now: datetime) -> str:
    rows = "".join("<tr><td>%s</td><td>%s</td><td>%s</td></tr>" % (esc(s.date.strftime("%a %d %b")), esc(s.state.value), esc(s.reason or ""))
                   for s in pilot_sessions(now))
    return ('<div class="wrap"><table><caption class="small">Pilot sessions</caption><thead><tr><th scope="col">Session</th>'
            '<th scope="col">State</th><th scope="col">Note</th></tr></thead><tbody>%s</tbody></table></div>' % rows)


def render_anand(c: Dict[str, Any], entries_enabled: bool) -> str:
    tiles = "".join([
        tile("Portfolio value", esc(money(c["equity"]))),
        tile("Change since start ($100,000)", esc(smoney(c["pnl_total"])), cls_for(c["pnl_total"])),
        tile("Return", esc(pct(c["ret_pct"])), cls_for(c["ret_pct"])),
        tile("Completed trades (target 20)", esc(c["n_closed"])),
        tile("Open positions", esc(c["open_n"]))])
    return (banners(c, entries_enabled) + '<div class="grid">%s</div><div class="card" style="margin-top:12px"><h2>Portfolio value</h2>%s</div>'
            % (tiles, chart(c["series"])) + '<div class="card"><h2>Pilot sessions</h2>%s</div>' % sessions_table(c["now"]) +
            '<p class="small">Realized profit/loss on closed trades: %s. Value changes also include open positions not yet sold. '
            'Paper account only.</p>' % esc(smoney(c["realized"])))


def trade_row(r: Dict[str, Any], full: bool) -> str:
    t, sig = r["t"], r["sig"]
    st = esc(t["state"].replace("_", " "))
    base = ("<td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td>" % (
        esc(t["symbol"]), st, esc(fts(t["entry_time"])), esc(qty(r["buy_qty"])),
        esc(money(r["avg_buy"]) if r["avg_buy"] is not None else "n/a"),
        esc(money(r["avg_sell"]) if r["avg_sell"] is not None else "-")))
    pnl = '<td class="%s">%s</td>' % (cls_for(r["pnl"]), esc(smoney(r["pnl"]) if r["pnl"] is not None else "open"))
    if not full:
        return "<tr>" + base + pnl + "</tr>"
    reason = ("<strong>%s</strong><br>Evidence: &ldquo;%s&rdquo;<br>Thesis: %s<br>Counter-thesis: %s<br>Score %s (threshold %s)" % (
        esc(sig["claim"]), esc(sig["evidence_excerpt"]), esc(sig["thesis"]), esc(sig["counter_thesis"]), esc(sig["score"]),
        esc(sig["threshold"]))) if sig else "No structured reason is recorded for this trade."
    return ("<tr>" + base + pnl + "<td>%s<br><span class=\"small\">Sell by close of %s. Exit: %s</span></td><td>%s</td></tr>" % (
        reason, esc(t["deadline_session"]), esc(t["exit_reason"] or t["close_reason"] or "-"), safe_link(t["event_ref"])))


def render_karthik(c: Dict[str, Any], store: Store, entries_enabled: bool) -> str:
    repo = NewsRepo(store)
    f = repo.funnel(None)
    head = ('<th scope="col">Stock</th><th scope="col">State</th><th scope="col">Entered</th><th scope="col">Qty</th>'
            '<th scope="col">Avg buy</th><th scope="col">Avg sell</th><th scope="col">P&amp;L</th>')
    trows = "".join(trade_row(r, True) for r in reversed(c["trades"])) or '<tr><td colspan="9">No trades yet. Nothing was bought or sold.</td></tr>'
    cands = repo.signals()
    rej = [s for s in cands if s["decision"] != "entered"][-15:]
    crows = "".join("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
        esc(s["symbol"]), esc(s["decision"]), esc(s["score"] or ""), esc(s["reject_reason"] or s["last_gate"] or ""),
        safe_link(s["url"])) for s in reversed(rej)) or '<tr><td colspan="5">No candidates logged yet.</td></tr>'
    inc = store.incidents()[-10:]
    irows = "".join("<tr><td>%s</td><td>%s</td></tr>" % (esc(fts(i["ts"])), esc(i["kind"])) for i in reversed(inc)) or \
        '<tr><td colspan="2">No incidents recorded.</td></tr>'
    q = store.quarantine_list()
    pos = "".join("<tr><td>%s</td><td>%s</td><td>%s</td></tr>" % (esc(p["symbol"]), esc(qty(D(p["qty"]))), esc(money(D(p["price"])))) for p in c["positions"]) \
        or '<tr><td colspan="3">No open positions.</td></tr>'
    cost_rows = "".join("<tr><td>%s</td><td>%s</td></tr>" % (esc(r["day"].strftime("%a %d %b")), esc(describe_day(r)))
                        for r in daily_costs(store, [x.date for x in pilot_sessions(c["now"])]))
    repo2 = PhaseCRepo(store)
    pv = "".join("<tr><td>v%d</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
        v["version"], esc(fts(v["effective_at"])), esc("; ".join("%s: %s to %s" % (k.replace("_", " "), a, b) for k, (a, b) in sorted(json.loads(v["changes_json"]).items())) or "initial defaults"),
        esc(v["sender_evidence"])) for v in reversed(repo2.policy_versions()))
    sw = "".join("<tr><td>%s</td><td>%.2f</td><td>%.2f</td><td>%s</td><td>%d</td></tr>" % (
        esc(r["source_id"]), D(r["alpha"]) / (D(r["alpha"]) + D(r["beta"])), multiplier(D(r["alpha"]), D(r["beta"]), D(r["n_obs"])),
        esc("%.1f" % D(r["n_obs"])), r["n_trades"]) for r in repo2.all_stats()) or '<tr><td colspan="5">No source has been scored from a closed trade yet; all weights are neutral (1.00).</td></tr>'
    em = "".join("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
        esc(fts(e["received_at"])), esc(e["from_addr"] or "?"), esc(e["subject"]), esc(e["auth_status"]), esc(e["status"]))
        for e in reversed(store.inbound_all()[-15:])) or '<tr><td colspan="5">No inbound email recorded.</td></tr>'
    tiles = "".join([tile("Portfolio value", esc(money(c["equity"]))), tile("Change since start", esc(smoney(c["pnl_total"])), cls_for(c["pnl_total"])),
                     tile("Return", esc(pct(c["ret_pct"])), cls_for(c["ret_pct"])), tile("Realized P&L", esc(smoney(c["realized"])), cls_for(c["realized"])),
                     tile("Completed trades (target 20)", esc(c["n_closed"])), tile("Open positions", esc(c["open_n"]))])
    funnel = ("News items seen %d; accepted %d; scored %d; above threshold %d; entered %d." % (
        f["ingested"], f["accepted"], f["signals"], f["candidates"], f["entered"]))
    if f["ingested"] == 0:
        funnel += " No news has arrived (or no news source is connected)."
    return (banners(c, entries_enabled) + '<div class="grid">%s</div>' % tiles +
            '<div class="card" style="margin-top:12px"><h2>Portfolio value</h2>%s</div>' % chart(c["series"]) +
            '<div class="card"><h2>Every trade, with its reason and evidence</h2><div class="wrap"><table><thead><tr>%s<th scope="col">Why</th>'
            '<th scope="col">News link</th></tr></thead><tbody>%s</tbody></table></div></div>' % (head, trows) +
            '<div class="card"><h2>Open positions (latest snapshot)</h2><div class="wrap"><table><thead><tr><th scope="col">Stock</th><th scope="col">Qty</th>'
            '<th scope="col">Price</th></tr></thead><tbody>%s</tbody></table></div></div>' % pos +
            '<div class="card"><h2>Candidate funnel</h2><p>%s</p><div class="wrap"><table><caption class="small">Latest candidates not entered</caption><thead><tr>'
            '<th scope="col">Stock</th><th scope="col">Decision</th><th scope="col">Score</th><th scope="col">Reason</th><th scope="col">Link</th></tr></thead>'
            '<tbody>%s</tbody></table></div></div>' % (esc(funnel), crows) +
            '<div class="card"><h2>Running cost per day</h2><p>Measured, estimated and unknown costs are kept apart. Unknown is never shown as zero.</p>'
            '<div class="wrap"><table><thead><tr><th scope="col">Session</th><th scope="col">Cost</th></tr></thead><tbody>%s</tbody></table></div></div>' % cost_rows +
            '<div class="card"><h2>Policy versions</h2><div class="wrap"><table><thead><tr><th scope="col">Version</th><th scope="col">Effective</th><th scope="col">Change</th>'
            '<th scope="col">Sender evidence</th></tr></thead><tbody>%s</tbody></table></div></div>' % pv +
            '<div class="card"><h2>Source reliability (learning)</h2><p class="small">Small samples: weights stay neutral until 3 effective observations and are bounded 0.70 to 1.20.</p>'
            '<div class="wrap"><table><thead><tr><th scope="col">Source</th><th scope="col">Reliability</th><th scope="col">Weight multiplier</th><th scope="col">Observations</th>'
            '<th scope="col">Trades</th></tr></thead><tbody>%s</tbody></table></div></div>' % sw +
            '<div class="card"><h2>Email audit</h2><p class="small">Message bodies are not shown.</p><div class="wrap"><table><thead><tr><th scope="col">Received</th><th scope="col">From</th>'
            '<th scope="col">Subject</th><th scope="col">Authentication</th><th scope="col">Outcome</th></tr></thead><tbody>%s</tbody></table></div></div>' % em +
            '<div class="card"><h2>Pilot sessions</h2>%s</div>' % sessions_table(c["now"]) +
            '<div class="card"><h2>Incidents and quarantined positions</h2><p>Quarantined (unknown) positions: %d.</p><div class="wrap"><table><thead><tr>'
            '<th scope="col">When</th><th scope="col">Kind</th></tr></thead><tbody>%s</tbody></table></div></div>' % (len(q), irows))


def render_family(c: Dict[str, Any], fid: str, entries_enabled: bool) -> str:
    n = D(N_FAMILIES)
    share = (c["equity"] / n) if c["equity"] is not None else None
    start = START_EQUITY / n
    chg = (share - start) if share is not None else None
    head = ('<th scope="col">Stock</th><th scope="col">State</th><th scope="col">Entered</th><th scope="col">Qty (whole portfolio)</th>'
            '<th scope="col">Avg buy</th><th scope="col">Avg sell</th><th scope="col">Family share of P&amp;L</th>')
    rows = []
    for r in reversed(c["trades"]):
        r2 = dict(r)
        r2["pnl"] = (r["pnl"] / n) if r["pnl"] is not None else None
        rows.append(trade_row(r2, False))
    tr = "".join(rows) or '<tr><td colspan="7">No trades yet. Nothing was bought or sold.</td></tr>'
    tiles = "".join([tile("Illustrative share of portfolio", esc(money(share))), tile("Change since start (%s)" % money(start), esc(smoney(chg)), cls_for(chg)),
                     tile("Return", esc(pct(c["ret_pct"])), cls_for(c["ret_pct"])), tile("Completed trades", esc(c["n_closed"]))])
    return (banners(c, entries_enabled) +
            '<div class="banner" role="note"><strong>Illustrative split.</strong> This view assumes the pilot portfolio is shared equally by the %d '
            'families (1/%d each). It is <em>not</em> this family\'s actual balance or entitlement.</div>' % (N_FAMILIES, N_FAMILIES) +
            '<div class="grid">%s</div>' % tiles +
            '<div class="card" style="margin-top:12px"><h2>Family share over time</h2>%s</div>' % chart(c["series"], D(1) / n, "Illustrative family share") +
            '<div class="card"><h2>Trades made for the pilot portfolio</h2><div class="wrap"><table><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div></div>' % (head, tr))


LOGIN = ('<div class="card" style="max-width:460px"><h2>Sign in</h2><p>Enter the access code you were given for this dashboard.</p>'
         '<form method="post" action="/login"><label for="t">Access code</label><br><input id="t" name="token" type="password" '
         'autocomplete="off" required style="width:100%%"><p><button type="submit">Open dashboard</button></p>%s</form></div>')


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

    def nav_for(p: Principal) -> str:
        links = [("/karthik", "Full view")] if p.role == "karthik" else []
        links += [("/anand", "Summary")] if p.role in ("karthik", "anand") else []
        if p.role == "family":
            links.append((home_for(p), "My family"))
        elif p.role == "karthik":
            links.append(("/family/f01", "Family view"))
        return "".join('<a href="%s">%s</a>' % (h, esc(t)) for h, t in links) + \
            '<form method="post" action="/logout" style="display:inline"><button type="submit">Sign out</button></form>'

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

    @app.get("/anand", response_class=HTMLResponse)
    def anand(request: Request):
        p = principal(request)
        if p is None or p.role not in ("karthik", "anand"):
            return denied(p)
        c = collect(store, clock.now())
        return respond(page("Portfolio summary", render_anand(c, entries_enabled), nav_for(p)))

    @app.get("/karthik", response_class=HTMLResponse)
    def karthik(request: Request):
        p = principal(request)
        if p is None or p.role != "karthik":
            return denied(p)
        c = collect(store, clock.now())
        return respond(page("Full view: trades, reasons and costs", render_karthik(c, store, entries_enabled), nav_for(p)))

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
            return respond(page("Not found", '<div class="card"><p>No such family view.</p></div>', nav_for(p)), 404)
        c = collect(store, clock.now())
        return respond(page("Family view (illustrative share)", render_family(c, fid, entries_enabled), nav_for(p)))
