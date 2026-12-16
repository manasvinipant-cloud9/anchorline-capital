"""View-model layer: turns database rows into the figures the dashboards show. No HTML here, no writes.

Rules: a value that cannot be derived from stored data stays None (rendered as "n/a" / "unknown"), never 0;
nothing is estimated, back-filled or invented.
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from . import calendar_xnys as cal
from .news_store import NewsRepo
from .phasec_store import PhaseCRepo
from .pilot import IMMUTABLE_MAX_HOLD_SESSIONS, MISSED_SESSIONS, PILOT_END, HARD_CAP_PCT
from .policy import Policy
from .sessions import pilot_sessions
from .store import Store

D = Decimal
START_EQUITY = D("100000")
OPEN_STATES = ("open", "exit_pending", "entry_pending", "unknown")
INTAKE_REASONS = {"unknown_or_disabled_source", "missing_timestamp", "future_dated", "stale", "unverifiable_link", "empty_content"}
WORKER_OK_S, WORKER_STALE_S = 90, 300
SNAP_OK_S, SNAP_STALE_S = 600, 900


def _dec(x: Any) -> Optional[Decimal]:
    return None if x in (None, "") else D(str(x))


def _age(now: datetime, ts: Optional[str]) -> Optional[float]:
    return None if not ts else (now - datetime.fromisoformat(ts)).total_seconds()


def quantize2(v: Optional[Decimal]) -> Optional[Decimal]:
    return None if v is None else v.quantize(D("0.01"))


# ---------------------------------------------------------------------------------------------
# portfolio
# ---------------------------------------------------------------------------------------------
def portfolio(store: Store, c: Dict[str, Any], now: datetime) -> Dict[str, Any]:
    snap = c["snap"]
    equity = c["equity"]
    cash = _dec(snap["cash"]) if snap else None
    sp = {p["symbol"]: p for p in c["positions"]}
    repo = NewsRepo(store)
    rows: List[Dict[str, Any]] = []
    invested = D(0) if snap else None
    unreal = D(0) if snap else None
    unreal_known = True
    for r in c["trades"]:
        t = r["t"]
        if t["state"] not in OPEN_STATES or r["held"] <= 0:
            continue
        p = sp.get(t["symbol"])
        price = _dec(p["price"]) if p else None
        mv = (price * r["held"]) if price is not None else None
        avg = r["avg_buy"]
        upnl = ((price - avg) * r["held"]) if (price is not None and avg is not None) else None
        ret = ((price - avg) / avg * 100) if (price is not None and avg) else None
        weight = (mv / equity * 100) if (mv is not None and equity) else None
        entry_d = date.fromisoformat(t["entry_session"]) if t["entry_session"] else None
        sess_n = None
        if entry_d:
            today = now.astimezone(cal.NY).date()
            sess_n = len([d for d in cal.sessions_between(entry_d, max(entry_d, today)) if d <= today]) if today >= entry_d else 1
        rows.append({"trade": t, "symbol": t["symbol"], "held": r["held"], "avg": avg, "price": price, "mv": mv, "upnl": upnl, "ret": ret,
                     "weight": weight, "entry_time": t["entry_time"], "session_n": sess_n, "deadline": t["deadline_session"],
                     "sig": r["sig"], "company": _company(repo, r["sig"])})
        if mv is None:
            unreal_known = False
        elif invested is not None:
            invested += mv
        if upnl is None:
            unreal_known = False
        elif unreal is not None:
            unreal += upnl
    # positions at the broker that no managed trade explains
    managed = {x["symbol"] for x in rows}
    unmanaged = [p for p in c["positions"] if p["symbol"] not in managed and D(p["qty"]) != 0]
    for p in unmanaged:
        mv = D(p["qty"]) * D(p["price"])
        invested = (invested or D(0)) + mv if snap else None
    unreal_v = unreal if (snap and unreal_known) else None
    realised = c["realized"] if c["n_closed"] or c["trades"] else D(0)
    return {"equity": equity, "cash": cash, "invested": invested, "start": START_EQUITY,
            "total_return_pct": c["ret_pct"], "total_pnl": c["pnl_total"],
            "realised": c["realized"], "unrealised": unreal_v, "positions": rows, "unmanaged": unmanaged,
            "n_closed": c["n_closed"], "n_open": c["open_n"], "weights_total": sum((x["weight"] or D(0)) for x in rows)}


def _company(repo: NewsRepo, sig: Optional[Dict[str, Any]]) -> Optional[str]:
    if not sig:
        return None
    try:
        ev = repo.get_event(sig["event_id"])
    except Exception:
        return None
    return ev.get("original_publisher") if ev.get("source_id") != "sec_edgar" else None


def trade_history(store: Store, c: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    for r in c["trades"]:
        t, sig = r["t"], r["sig"]
        src = None
        if sig and sig.get("source_kind"):
            src = sig["source_kind"]
        out.append({"t": t, "id": t["id"], "symbol": t["symbol"], "state": t["state"], "entry_time": t["entry_time"], "closed_at": t["closed_at"],
                    "qty": r["buy_qty"], "avg_buy": r["avg_buy"], "avg_sell": r["avg_sell"], "pnl": r["pnl"], "source": src, "sig": sig})
    return out


def position_detail(store: Store, tid: int, now: datetime, equity: Optional[Decimal]) -> Optional[Dict[str, Any]]:
    rows = [t for t in store.all_trades() if t["id"] == tid]
    if not rows:
        return None
    t = rows[0]
    repo = NewsRepo(store)
    sig = repo.signal_for_trade(tid)
    ev = None
    if sig:
        try:
            ev = repo.get_event(sig["event_id"])
        except Exception:
            ev = None
    orders = store.orders_for_trade(tid)
    fills = store.fills_for_trade(tid)
    audit = [a for a in store.audit_events() if a["trade_id"] == tid]
    exit_req = repo.exit_request(tid)
    return {"trade": t, "sig": sig, "event": ev, "orders": orders, "fills": fills, "audit": audit, "exit_request": exit_req}


# ---------------------------------------------------------------------------------------------
# news and decision pipeline
# ---------------------------------------------------------------------------------------------
def classify_signal(s: Dict[str, Any], trade_filled: bool) -> str:
    """Single status code for a logged candidate. Never implies an executed trade unless a fill exists."""
    d, gate, reason = s["decision"], s["last_gate"] or "", s["reject_reason"] or ""
    if d == "entered":
        return "filled" if trade_filled else "submitted"
    if d == "rejected":
        return "rejected"
    if d == "expired":
        return "expired"
    if d == "skipped":
        return "skipped"
    if gate.startswith("risk:"):
        return "blocked"
    if d == "candidate":
        return "passed" if not gate else "awaiting"  # passed analysis; waiting on market data or timing
    return "awaiting"


def pipeline(store: Store) -> Dict[str, Any]:
    repo = NewsRepo(store)
    ev = repo.all_events()
    sg = repo.signals()
    clusters = repo.all_clusters()
    filled_trades = {t["id"] for t in store.all_trades() if any(f["side"] == "buy" for f in store.fills_for_trade(t["id"]))}

    def stage(label: str, n_in: int, n_pass: int, n_rej: int, reasons: Dict[str, int], n_wait: int = 0) -> Dict[str, Any]:
        return {"label": label, "n_in": n_in, "n_pass": n_pass, "n_rej": n_rej, "n_wait": n_wait, "reasons": dict(reasons)}

    intake_rej = Counter(e["reject_reason"] for e in ev if e["status"] == "rejected" and e["reject_reason"] in INTAKE_REASONS)
    map_rej = Counter((e["reject_reason"] or "unmapped") for e in ev if e["status"] == "rejected" and e["reject_reason"] not in INTAKE_REASONS)
    n_ing = len(ev)
    n_valid = n_ing - sum(intake_rej.values())
    n_mapped = sum(1 for e in ev if e["status"] == "accepted")
    pending_clusters = sum(1 for k in clusters if not k["evaluated"])
    llm_fail = [s for s in sg if (s["reject_reason"] or "").startswith("llm_invalid_output") and not (s["reject_reason"] or "").endswith("evidence_not_verbatim")]
    ev_fail = [s for s in sg if (s["reject_reason"] or "").endswith("evidence_not_verbatim")]
    n_sig = len(sg)
    direction_rej = [s for s in sg if s["reject_reason"] in ("negative_event", "neutral_event")]
    scored = [s for s in sg if s["score"] not in (None, "")]
    score_pass = [s for s in scored if s["decision"] != "rejected"]
    score_rej = [s for s in scored if s["decision"] == "rejected"]
    cands = [s for s in sg if s["decision"] in ("candidate", "entered", "skipped", "expired")]
    blocked = [s for s in cands if (s["last_gate"] or "").startswith("risk:")]
    not_exec = [s for s in cands if s["decision"] in ("skipped", "expired") or (s["last_gate"] or "") in ("no_quote", "no_time_for_multiday_thesis")]
    entered = [s for s in sg if s["decision"] == "entered"]
    submitted = [s for s in entered if s["trade_id"]]
    filled = [s for s in submitted if s["trade_id"] in filled_trades]
    br = Counter(((s["last_gate"] or "").split(":", 1)[1] if (s["last_gate"] or "").startswith("risk:") else s["last_gate"] or s["decision"]) for s in blocked + not_exec)
    stages = [
        stage("News ingested", n_ing, n_ing, 0, {}),
        stage("News validated", n_ing, n_valid, sum(intake_rej.values()), intake_rej),
        stage("Company mapped", n_valid, n_mapped, sum(map_rej.values()), map_rej),
        stage("LLM extraction", n_mapped, n_sig - len(llm_fail), len(llm_fail), Counter(s["reject_reason"] for s in llm_fail), pending_clusters),
        stage("Evidence verification", n_sig - len(llm_fail), n_sig - len(llm_fail) - len(ev_fail), len(ev_fail), Counter({"evidence_not_verbatim": len(ev_fail)} if ev_fail else {})),
        stage("Materiality assessment", n_sig - len(llm_fail) - len(ev_fail), len(scored) + len([s for s in sg if s["reject_reason"] not in ("negative_event", "neutral_event") and s["score"] in (None, "") and s["decision"] != "rejected"]), len(direction_rej), Counter(s["reject_reason"] for s in direction_rej)),
        stage("Quality scoring (threshold 0.70)", len(scored), len(score_pass), len(score_rej), Counter((s["reject_reason"] or "below_threshold").split(":")[0] for s in score_rej)),
        stage("Risk checks", len(cands), len(entered), len(blocked) + len(not_exec), br, sum(1 for s in cands if s["decision"] == "candidate" and not (s["last_gate"] or "").startswith("risk:") and (s["last_gate"] or "") not in ("no_quote", "no_time_for_multiday_thesis"))),
        stage("Order eligibility", len(entered) + len([s for s in cands if s["decision"] == "candidate"]), len(entered), 0, {}, len([s for s in cands if s["decision"] == "candidate"])),
        stage("Order submitted", len(entered), len(submitted), len(entered) - len(submitted), {}),
        stage("Order filled", len(submitted), len(filled), 0, {}, len(submitted) - len(filled)),
    ]
    return {"stages": stages, "events": ev, "signals": sg, "filled_trades": filled_trades, "n_events": n_ing, "intake_rej": intake_rej, "map_rej": map_rej}


def score_buckets(signals: List[Dict[str, Any]]) -> List[Tuple[str, int]]:
    vals = [float(s["score"]) for s in signals if s["score"] not in (None, "")]
    b = [0] * 10
    for v in vals:
        b[min(int(v * 10), 9)] += 1
    return [("%.1f–%.1f" % (i / 10, (i + 1) / 10), n) for i, n in enumerate(b)], len(vals)


def news_activity(events: List[Dict[str, Any]], now: datetime) -> List[Tuple[str, int]]:
    """Events first seen, by hour, for the last 24 h that actually have data in them (no padding with invented counts)."""
    by: Counter = Counter()
    for e in events:
        t = datetime.fromisoformat(e["first_seen_at"]).astimezone(cal.NY)
        by[t.strftime("%d %b %H:00")] += 1
    keys = sorted(by, key=lambda k: datetime.strptime(k + " 2026", "%d %b %H:00 %Y"))
    return [(k, by[k]) for k in keys][-24:]


# ---------------------------------------------------------------------------------------------
# risk
# ---------------------------------------------------------------------------------------------
def risk(store: Store, port: Dict[str, Any], now: datetime, policy: Policy) -> Dict[str, Any]:
    eq = port["equity"]
    cash_pct = (port["cash"] / eq * 100) if (eq and port["cash"] is not None) else None
    maxpos = max((x["weight"] for x in port["positions"] if x["weight"] is not None), default=None) if port["positions"] else (D(0) if eq else None)
    day_start = None
    today = now.astimezone(cal.NY).date()
    first_today = None
    for r in store._q("SELECT ts, equity FROM snapshot ORDER BY id"):
        if datetime.fromisoformat(r["ts"]).astimezone(cal.NY).date() == today:
            first_today = D(r["equity"])
            break
    day_start = first_today
    day_loss = ((day_start - eq) / day_start * 100) if (day_start and eq) else None
    sess = pilot_sessions(now)
    rows = []
    for x in port["positions"]:
        dl = x["deadline"]
        left = None
        if dl:
            dd = date.fromisoformat(dl)
            left = max((dd - today).days, 0) if dd >= today else 0
        rows.append({"symbol": x["symbol"], "deadline": dl, "session_n": x["session_n"], "days_left": left, "weight": x["weight"], "entry": x["entry_time"]})
    return {"cash_pct": cash_pct, "max_weight": maxpos, "day_start": day_start, "day_loss_pct": day_loss, "deadlines": rows,
            "sessions": sess, "policy": policy, "gross": ((port["invested"] / eq * 100) if (eq and port["invested"] is not None) else None)}


def policy_rows(store: Store) -> List[Dict[str, Any]]:
    out = []
    for v in reversed(PhaseCRepo(store).policy_versions()):
        ch = json.loads(v["changes_json"])
        out.append({"version": v["version"], "effective": v["effective_at"], "prev": v["previous_version"],
                    "changes": {k: tuple(vv) for k, vv in sorted(ch.items())}, "evidence": v["sender_evidence"], "validation": v["validation"], "message_id": v["message_id"]})
    return out


def audit_trail(store: Store) -> Dict[str, List[Dict[str, Any]]]:
    ev = store.audit_events()
    inc = store.incidents()
    inbound = store.inbound_all()
    auth_fail = [e for e in inbound if e["auth_status"] not in ("verified", "pass")]
    rejected_policy = [e for e in inbound if e["classification"] in ("policy_change", "policy") and e["status"] not in ("applied", "accepted")]
    return {"audit": ev, "incidents": inc, "quarantine": store.quarantine_list(), "inbound": inbound, "auth_failures": auth_fail,
            "rejected_policy": rejected_policy,
            "breaches": [i for i in inc if "deadline" in i["kind"] or "breach" in i["kind"]]}


# ---------------------------------------------------------------------------------------------
# system monitor
# ---------------------------------------------------------------------------------------------
def system(store: Store, c: Dict[str, Any], now: datetime, entries_enabled: bool) -> Dict[str, Any]:
    lease = store.get_lease("trader")
    hb = _age(now, lease["heartbeat_at"]) if lease else None
    snap_age = c["snap_age"].total_seconds() if c["snap_age"] is not None else None
    jobs = store.job_states()
    db_ok = True
    try:
        store._q("SELECT 1")
    except Exception:
        db_ok = False

    def lvl(age: Optional[float], ok: float, stale: float) -> str:
        return "unknown" if age is None else ("operational" if age <= ok else ("stale" if age <= stale else "failed"))
    worker = lvl(hb, WORKER_OK_S, WORKER_STALE_S)
    snapshot = lvl(snap_age, SNAP_OK_S, SNAP_STALE_S)
    broker = "unknown" if snap_age is None else ("operational" if snap_age <= SNAP_OK_S else "stale")
    ev_rows = store._q("SELECT MAX(fetched_at) AS m, COUNT(*) AS n FROM news_event")
    last_news = ev_rows[0]["m"] if ev_rows and ev_rows[0]["n"] else None
    news_job = next((j for j in jobs if j["job"] == "news_poll"), None)
    news = "unknown" if not news_job else ("operational" if news_job["status"] == "ok" else "degraded" if news_job["status"] in ("retry",) else "failed")
    email_job = next((j for j in jobs if j["job"] == "email_poll"), None)
    email = "unknown" if not email_job else ("operational" if email_job["status"] == "ok" else "failed")
    ob = Counter(o["status"] for o in store.outbox_all())
    outbox = "unknown" if not ob else ("failed" if ob.get("failed") or ob.get("dead") else ("pending" if ob.get("pending") or ob.get("retry") else "operational"))
    sigs = store._q("SELECT MAX(created_at) AS m, COUNT(*) AS n, SUM(CASE WHEN reject_reason LIKE 'llm_invalid_output%' THEN 1 ELSE 0 END) AS bad FROM signal")
    llm_last = sigs[0]["m"] if sigs and sigs[0]["n"] else None
    llm = "unknown" if llm_last is None else "operational"
    failing = [j for j in jobs if j["status"] in ("error", "failed", "retry")]
    snaps = [(datetime.fromisoformat(r["ts"]), "Snapshot " + r["ts"]) for r in store._q("SELECT ts FROM snapshot ORDER BY id")]
    return {"db": "operational" if db_ok else "failed", "worker": worker, "worker_age": hb, "snapshot": snapshot, "snap_age": snap_age, "broker": broker,
            "news": news, "last_news": last_news, "news_age": _age(now, last_news), "email": email, "outbox": outbox, "outbox_counts": dict(ob),
            "llm": llm, "llm_last": llm_last, "llm_bad": (sigs[0]["bad"] or 0) if sigs else 0, "llm_n": sigs[0]["n"] if sigs else 0,
            "jobs": jobs, "failing": failing, "snaps": snaps, "lease": lease, "entries_enabled": entries_enabled, "incidents": store.incidents()}


def market_status(now: datetime) -> Tuple[str, str]:
    """(state, label). Derived from the NYSE calendar only; no live exchange feed is used."""
    d = now.astimezone(cal.NY).date()
    try:
        if cal.is_market_open(now):
            return "open", "US market open"
        if cal.is_session(d):
            return ("pre", "US market closed – opens %s ET" % cal.session_open(d).astimezone(cal.NY).strftime("%H:%M")) if now < cal.session_open(d) else ("closed", "US market closed for today")
        return "closed", "US market closed (not a session)"
    except cal.CalendarError:
        return "unknown", "US market status unknown (outside the supported calendar)"


def attention(port: Dict[str, Any], sysd: Dict[str, Any], rk: Dict[str, Any], store: Store, now: datetime, entries_enabled: bool) -> List[Tuple[str, str, str]]:
    """(severity, title, text). Only conditions that genuinely need a person; normal events create no alert."""
    out: List[Tuple[str, str, str]] = []
    if sysd["snapshot"] in ("stale", "failed"):
        out.append(("warn", "Snapshot is stale", "Latest portfolio snapshot is %s old. Figures may not reflect the broker." % ago_txt(sysd["snap_age"])))
    if sysd["snapshot"] == "unknown":
        out.append(("warn", "No portfolio snapshot yet", "No equity or cash figure has been recorded, so none is shown."))
    if sysd["worker"] in ("stale", "failed"):
        out.append(("bad", "Worker heartbeat is missing", "The trading worker last reported %s. It may be stopped." % ago_txt(sysd["worker_age"])))
    if sysd["worker"] == "unknown":
        out.append(("warn", "No worker heartbeat recorded", "The worker has not reported yet."))
    today = now.astimezone(cal.NY).date()
    for x in rk["deadlines"]:
        if x["days_left"] is not None and x["days_left"] == 0 and x["deadline"]:
            out.append(("warn", "%s must be sold by today’s close" % x["symbol"], "Holding deadline is %s (entry session counts as day 1)." % x["deadline"]))
    if store.quarantine_list():
        out.append(("bad", "Unknown broker position", "%d position(s) at the broker are not explained by any recorded trade." % len(store.quarantine_list())))
    unresolved = [o for o in store.nonterminal_orders()]
    if unresolved:
        out.append(("info", "%d order(s) not yet resolved" % len(unresolved), "Waiting for a fill, cancel or expiry."))
    held = [e for e in store.inbound_by_status("quarantined")] if hasattr(store, "inbound_by_status") else []
    if held:
        out.append(("warn", "Email needs authentication review", "%d message(s) were held and not acted on." % len(held)))
    if sysd["failing"]:
        out.append(("warn", "%d scheduled job(s) failing" % len(sysd["failing"]), ", ".join(sorted({j["job"] for j in sysd["failing"]}))))
    if sysd["outbox"] == "failed":
        out.append(("warn", "Outbox has failed messages", "Some emails could not be delivered."))
    return out


def ago_txt(s: Optional[float]) -> str:
    from .ui_kit import ago
    return ago(s).replace(" ago", "")
