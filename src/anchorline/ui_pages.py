"""Page renderers for the redesigned dashboards. Read-only; every value comes from ui_data (real rows) or is shown as unknown."""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from . import calendar_xnys as cal
from . import ui_data as ud
from .costs import daily_costs, describe_day
from .learning import multiplier
from .news_store import NewsRepo
from .phasec_store import PhaseCRepo, policy_from_dict
from .pilot import HARD_CAP_PCT, IMMUTABLE_MAX_HOLD_SESSIONS, MISSED_SESSIONS, PILOT_END
from .policy import Policy
from .sessions import SessionState, pilot_sessions
from .store import Store
from .ui_kit import (
    hero, D, PAL_HEX, dn, nw, alert, ago, chart_card, chip, cls_for, columns, data_table, deadline_timeline, decision_badge, donut, empty_state, error_state,
    esc, freshness_indicator, fts, funnel_chart, gauge, hbars, kpi_strip, legend, line_chart, meter, metric_card, money, page_head, pct, pct_plain, qty, safe_link,
    seg_links, shell, smoney, sort_items, sparkline, stacked_bar, status_badge, timeline_dots)

N_FAMILIES = 14
STATE_KIND = {"open": "ok", "upcoming": "info", "closed": "idle", "missed": "bad", "not_a_session": "idle"}


class Ctx:
    """Everything a page needs, computed once per request."""

    def __init__(self, store: Store, c: Dict[str, Any], now: datetime, entries_enabled: bool, role: str, family: Optional[str], q: Optional[Dict[str, str]] = None) -> None:
        self.store, self.c, self.now, self.entries, self.role, self.family = store, c, now, entries_enabled, role, family
        self.q = q or {}
        self.port = ud.portfolio(store, c, now)
        row = PhaseCRepo(store).active_policy_row(now)
        self.policy = policy_from_dict(json.loads(row["policy_json"]), row["version"], entries_enabled) if row else Policy(entries_enabled=entries_enabled)
        self.rk = ud.risk(store, self.port, now, self.policy)
        self.sys = ud.system(store, c, now, entries_enabled)
        self.mkt = ud.market_status(now)
        self._rows: Optional[List[Dict[str, Any]]] = None

    @property
    def rows(self) -> List[Dict[str, Any]]:
        if self._rows is None:
            self._rows = ud.snapshot_rows(self.store)
        return self._rows

    # ---- chrome ---------------------------------------------------------------------------
    def nav(self) -> List[Tuple[str, str, str]]:
        if self.role == "family":
            return [("/family/%s" % self.family, "My family view", "overview")]
        if self.role == "anand":
            return [("/anand", "Overview", "overview"), ("/portfolio", "Portfolio", "portfolio"), ("/risk", "Risk & Compliance", "risk"), ("/system", "System Monitor", "system")]
        return [("/karthik", "Overview", "overview"), ("/portfolio", "Portfolio", "portfolio"), ("/market", "Market & News", "market"), ("/news", "News Intelligence", "news"), ("/decisions", "AI Decisions", "decisions"),
                ("/risk", "Risk & Compliance", "risk"), ("/system", "System Monitor", "system"), ("/anand", "Executive summary", "anand"), ("/family/f01", "Family view", "family")]

    def strip_kind(self) -> str:
        s = self.sys
        if s["snapshot"] == "failed" or s["worker"] == "failed" or s["snap_age"] is None:
            return "dead"
        if s["snapshot"] == "stale" or s["worker"] == "stale":
            return "stale"
        return ""

    def topbar(self) -> str:
        ist, et = cal.to_ist(self.now).strftime("%a %d %b %Y, %H:%M IST"), self.now.astimezone(cal.NY).strftime("%H:%M ET")
        mk = {"open": "ok", "pre": "info", "closed": "idle", "unknown": "idle"}[self.mkt[0]]
        s = self.sys
        sk = self.strip_kind()
        live = ""
        if sk == "dead":
            live = '<span class="live">Not live: %s</span>' % ("no snapshot recorded" if s["snap_age"] is None else "data cannot be trusted")
        elif sk == "stale":
            live = '<span class="live">Not live: snapshot is %s old</span>' % esc(ago(s["snap_age"]).replace(" ago", "")) if s["snap_age"] is not None else ""
        entries = chip("ok", "Entries enabled") if self.entries else chip("warn", "Entries off")
        return ('<div class="clock"><strong>%s</strong> &middot; %s <span class="small">(data clock)</span> %s</div><div class="chips">%s%s%s%s%s</div>' % (
            esc(ist), esc(et), live, chip(mk, self.mkt[1]), chip("info", "Paper account – pretend money"),
            freshness_indicator(s["snap_age"], "Snapshot", ud.SNAP_OK_S), status_badge(s["worker"], "Worker: " + {"operational": "Operational", "stale": "Stale", "failed": "Failed", "unknown": "Unknown"}[s["worker"]]), entries))

    def page(self, title: str, body: str, active: str) -> str:
        who = {"karthik": "Karthik", "anand": "Anand", "family": "Family %s" % (self.family or "").upper()}[self.role]
        label = {"karthik": "Full operational view", "anand": "Executive summary", "family": "Simplified portfolio view"}[self.role]
        return shell(title, self.banners() + body, self.nav(), active, who, label, self.topbar(), strip_kind=self.strip_kind())

    def banners(self) -> str:
        c = self.c
        out = [alert("info", "Paper-trading pilot.", "Pretend money in an Alpaca paper account. Learning exercise, not investment advice. Data as of %s." % (fts(c["snap"]["ts"]) if c["snap"] else "no data yet"))]
        for s in c["stale"]:
            out.append(alert("warn", "Warning:", s, "alert"))
        return "".join(out)


def _arrow(v: Optional[Decimal]) -> str:
    return "" if v is None else ("▲ " if v > 0 else "▼ " if v < 0 else "● ")


def kpis(x: Ctx) -> str:
    p, rk = x.port, x.rk
    rows = x.rows
    inv_pct = (p["invested"] / p["equity"] * 100) if (p["equity"] and p["invested"] is not None) else None
    today = (p["equity"] - rk["day_start"]) if (p["equity"] is not None and rk["day_start"] is not None) else None
    today_pct = (today / rk["day_start"] * 100) if (today is not None and rk["day_start"]) else None
    eq_s, cash_s, inv_s = [r["equity"] for r in rows], [r["cash"] for r in rows], [ud.invested_of(r) for r in rows]
    big = rk["max_weight"]
    cells = [
        {"label": "Portfolio equity", "value": esc(money(p["equity"])), "detail": esc("Started at $100,000.00" if p["equity"] is not None else "No snapshot recorded yet"), "spark": sparkline(eq_s, "Equity trend")},
        {"label": "Today's P&L", "value": esc(smoney(today)) if today is not None else "n/a", "cls": cls_for(today),
         "detail": esc("%s%s since the first reading today" % (_arrow(today), pct(today_pct))) if today is not None else "Unknown: no reading recorded today yet"},
        {"label": "Overall P&L", "value": esc(smoney(p["total_pnl"])), "cls": cls_for(p["total_pnl"]),
         "detail": esc("Realized P&L %s · unrealized %s" % (smoney(p["realised"]), smoney(p["unrealised"]) if p["unrealised"] is not None else "unknown"))},
        {"label": "Total return", "value": esc(pct(p["total_return_pct"])), "cls": cls_for(p["total_return_pct"]), "detail": esc("%ssince start" % _arrow(p["total_pnl"]))},
        {"label": "Available cash", "value": esc(money(p["cash"])), "detail": esc(("%s of equity" % pct_plain(rk["cash_pct"])) if rk["cash_pct"] is not None else ""), "spark": sparkline(cash_s, "Cash trend")},
        {"label": "Invested capital", "value": esc(money(p["invested"])), "detail": esc(("%s of equity" % pct_plain(inv_pct)) if inv_pct is not None else ""), "spark": sparkline(inv_s, "Invested capital trend")},
        {"label": "Open positions", "value": esc(p["n_open"]), "detail": esc(("Largest is %s of equity" % pct_plain(big)) if p["n_open"] and big is not None else "Nothing is held")},
        {"label": "Completed trades (target 20)", "value": esc(p["n_closed"]), "detail": esc("%d of 20 · a target, not a promise" % p["n_closed"])},
    ]
    return kpi_strip(cells)


def equity_card(x: Ctx, scale: Decimal = D(1), title: str = "Portfolio equity", base_label: str = "start", sub: str = "") -> str:
    rows = x.rows
    avail = ud.available_ranges(rows)
    rng = x.q.get("range", "all")
    if rng not in avail:
        rng = "all"
    pts = ud.equity_points(ud.window_rows(rows, rng))
    ctl = seg_links([("?range=%s" % k, lab, k == rng) for k, lab in ud.RANGES if k in avail], "Time range") if len(avail) > 1 else ""
    note = sub or "Real snapshots only. History is short while the pilot is young; nothing is back-filled."
    return chart_card(title, line_chart(pts, ud.START_EQUITY, title, scale, base_label), note, ctl)


def cash_invested_card(x: Ctx) -> str:
    p = x.port
    if p["equity"] is None or p["cash"] is None or p["invested"] is None:
        return chart_card("Cash versus invested capital", empty_state("Unknown", "No portfolio snapshot has been recorded, so the split cannot be drawn."))
    other = p["equity"] - p["cash"] - p["invested"]
    parts = [("Cash", p["cash"], money(p["cash"]), "#2d8f6b"), ("Invested", p["invested"], money(p["invested"]), "#1b4fb0")]
    note = ""
    if other.copy_abs() > D("0.5"):
        note = "Equity differs from cash + positions by %s (for example unsettled items)." % money(other)
    return chart_card("Cash versus invested capital", stacked_bar(parts, "Cash versus invested capital") + ('<p class="small">%s</p>' % esc(note) if note else ""),
                      "Cash reserve rule: at least %s%% of equity stays in cash." % dn(x.policy.cash_reserve_pct))


def allocation_card(x: Ctx) -> str:
    p = x.port
    items = [(r["symbol"], r["mv"], money(r["mv"])) for r in p["positions"] if r["mv"] is not None]
    if p["cash"] is not None:
        items.append(("Cash", p["cash"], money(p["cash"])))
    if not p["positions"] and p["cash"] is not None:
        body = donut(items, "Portfolio allocation", money(p["equity"]), "all cash") if items else empty_state("Nothing to allocate", "No cash figure recorded.")
        return chart_card("Portfolio allocation", body, "No open positions: the portfolio is entirely cash.")
    return chart_card("Portfolio allocation", donut(items, "Portfolio allocation", money(p["equity"]), "equity"), "Share of equity by position and cash. Sector split is not shown: no reliable sector classification is stored.")


def attention_card(x: Ctx) -> str:
    items = ud.attention(x.port, x.sys, x.rk, x.store, x.now, x.entries)
    if not items:
        return chart_card("Needs attention", '<p class="pos"><strong>Nothing needs attention right now.</strong></p><p class="small">Checks: snapshot age, worker heartbeat, holding deadlines, unknown positions, unresolved orders, held emails, failing jobs.</p>')
    kind = {"bad": "bad", "warn": "warn", "info": "info"}
    li = "".join('<li>%s<div class="t"><strong>%s</strong><div class="small">%s</div></div></li>' % (chip(kind[k], {"bad": "Act", "warn": "Check", "info": "Note"}[k]), esc(t), esc(d)) for k, t, d in items)
    return chart_card("Needs attention", '<ul class="attn">%s</ul>' % li, "Only real conditions are listed; routine events do not create alerts.")


def funnel_card(x: Ctx, compact: bool = False) -> str:
    pl = ud.pipeline(x.store)
    return chart_card("News-to-trade decision pipeline", funnel_chart(pl["stages"]), "Every count comes from stored rows. A decision is not a trade until an order is filled.")


def activity_card(x: Ctx) -> str:
    rows = []
    for a in x.store.audit_events()[-60:][::-1]:
        rows.append((nw(fts(a["ts"])), '<span class="tag">%s</span>' % esc(a["kind"].replace("_", " ")), esc(("trade #%s" % a["trade_id"]) if a["trade_id"] else "")))
    for i in x.store.incidents()[-10:]:
        rows.append((nw(fts(i["ts"])), '<span class="tag">incident</span>', esc(i["kind"])))
    rows.sort(key=lambda r: r[0], reverse=True)
    if not rows:
        return chart_card("Recent system activity", empty_state("No activity recorded yet", "The audit log has no entries."))
    return chart_card("Recent system activity", data_table([("", "When", False), ("", "Event", False), ("", "Ref", False)], rows[:12], "Latest audit and incident entries"), "Latest entries from the immutable audit log.")


def health_summary_card(x: Ctx, link: bool = True) -> str:
    s = x.sys
    rows = [("Dashboard", "operational", "This page loaded."), ("Snapshot freshness", s["snapshot"], ago(s["snap_age"]) if s["snap_age"] is not None else "no snapshot"),
            ("Worker health", s["worker"], ago(s["worker_age"]) if s["worker_age"] is not None else "no heartbeat"), ("Broker connectivity", s["broker"], "inferred from the last snapshot")]
    li = "".join("<tr><td>%s</td><td>%s</td><td class='small'>%s</td></tr>" % (esc(a), status_badge(b), esc(c)) for a, b, c in rows)
    more = '<p><a href="/system">Open System Monitor</a></p>' if link and x.role != "family" else ""
    return chart_card("System health", '<div class="wrap"><table><caption>Four separate checks</caption><tbody>%s</tbody></table></div>%s' % (li, more),
                      "Four different things: the page loading does not mean the data is fresh or the worker is alive.")


def sessions_card(x: Ctx) -> str:
    sess = pilot_sessions(x.now)
    rows = [(esc(s.date.strftime("%a %d %b")), chip(STATE_KIND.get(s.state.value, "idle"), s.state.value.replace("_", " ")), esc(s.reason or "")) for s in sess]
    return chart_card("Pilot sessions", data_table([("", "Session", False), ("", "State", False), ("", "Note", False)], rows, "Pilot sessions"), "14–18 Dec 2026. Missed sessions are never back-filled.")


def positions_table(x: Ctx, drill: bool) -> str:
    rows = []
    for r in x.port["positions"]:
        sym = ('<a class="ticker" href="/portfolio/position/%d">%s</a>' % (r["trade"]["id"], esc(r["symbol"]))) if drill else '<span class="ticker">%s</span>' % esc(r["symbol"])
        rows.append((sym, esc(r["company"] or "n/a"), esc(qty(r["held"])), esc(money(r["avg"])), esc(money(r["price"])), esc(money(r["mv"])),
                     '<span class="%s">%s</span>' % (cls_for(r["upnl"]), esc(smoney(r["upnl"]))), '<span class="%s">%s</span>' % (cls_for(r["ret"]), esc(pct(r["ret"]))),
                     nw(fts(r["entry_time"])), esc("Session %s of %d" % (r["session_n"], IMMUTABLE_MAX_HOLD_SESSIONS) if r["session_n"] else "n/a"),
                     esc("Sell by close of %s" % r["deadline"] if r["deadline"] else "n/a"), esc(pct_plain(r["weight"], 2))))
    cols = [("", "Ticker", False), ("", "Company", False), ("", "Qty", True), ("", "Avg entry", True), ("", "Latest price", True), ("", "Market value", True), ("", "Unrealized P&L", True),
            ("", "Return", True), ("", "Entry", False), ("", "Holding session", False), ("", "Exit deadline", False), ("", "Weight", True)]
    return data_table(cols, rows, "Open positions", "No open positions. Nothing is held at the moment.")


# ---------------------------------------------------------------------------------------------
# OVERVIEW (role homes)
# ---------------------------------------------------------------------------------------------
def _pipeline_status(e: Dict[str, Any], s: Optional[Dict[str, Any]]) -> str:
    if e["status"] == "rejected":
        return chip("bad", "Stopped at intake: " + (e["reject_reason"] or "rejected").replace("_", " "))
    if not s:
        return chip("info", "Accepted, awaiting AI analysis")
    return chip("ok" if (s["decision"] or "") in ("candidate", "submitted", "filled", "entered") else "idle", "Entered AI pipeline")


def news_list(x: Ctx, events: List[Dict[str, Any]], sigs: Dict[Any, Dict[str, Any]]) -> str:
    if not events:
        return empty_state("No news ingested yet", "Headlines appear here once the worker has fetched and stored them. Nothing is invented.")
    out = []
    for e in events:
        s = sigs.get(e["id"])
        body = (e["body"] or "").strip().replace("\n", " ")
        summ = ('<p class="sm">%s</p>' % esc(body[:220] + ("…" if len(body) > 220 else ""))) if body else ""
        tick = '<span class="ticker">%s</span>' % esc(e["symbol"]) if e["symbol"] else '<span class="tag">no ticker</span>'
        out.append('<li><div class="meta">%s<span>%s</span><span>%s</span></div><a class="hl" href="/market/news/%d">%s</a>%s<div class="ft">%s%s<span>%s</span></div></li>' % (
            tick, esc(e["publisher"] or e["source_id"]), nw(fts(e["published_at"])), e["id"], esc(e["title"]), summ,
            _pipeline_status(e, s), _direction_chip(s) if s else "", safe_link(e["original_url"]) if e["original_url"] else ""))
    return '<ul class="news">%s</ul>' % "".join(out)


def decision_cards(x: Ctx, sigs: List[Dict[str, Any]], filled: Any) -> str:
    if not sigs:
        return empty_state("No candidates logged yet", "A candidate is created when the AI reads an accepted news item. None exist yet; nothing is invented.")
    repo = NewsRepo(x.store)
    out = []
    for s in sigs:
        code = ud.classify_signal(s, s["trade_id"] in filled if s["trade_id"] else False)
        try:
            ev = repo.get_event(s["event_id"])
        except Exception:
            ev = None
        reason = s["reject_reason"] or s["last_gate"] or ""
        out.append('<div class="cand"><div class="ch"><a class="ticker" href="/decisions/%d">%s</a>%s<span class="small">%s &middot; %s</span><span class="sc">Score <strong>%s</strong> / threshold %s</span></div>'
                   '<div class="hl">%s</div>%s%s%s<div class="why">%s %s</div></div>' % (
                       s["id"], esc(s["symbol"]), decision_badge(code), esc((ev["publisher"] or ev["source_id"]) if ev else "source n/a"), nw(fts(s["published_at"])),
                       esc(s["score"] or "not scored"), esc(s["threshold"] or "0.70"), esc((ev["title"] if ev else s["claim"]) or ""),
                       ('<div class="ev"><strong>Evidence:</strong> &ldquo;%s&rdquo;</div>' % esc(s["evidence_excerpt"])) if s["evidence_excerpt"] else "",
                       ('<div class="ev"><strong>Counter-argument:</strong> %s</div>' % esc(s["counter_thesis"])) if s["counter_thesis"] else "",
                       "", ("<strong>Reason:</strong> " + esc(reason.replace("_", " "))) if reason else "", ("&middot; " + safe_link(s["url"])) if s["url"] else ""))
    return "".join(out)


def positions_mini(x: Ctx) -> str:
    rows = []
    for r in x.port["positions"]:
        sym = ('<a class="ticker" href="/portfolio/position/%d">%s</a>' % (r["trade"]["id"], esc(r["symbol"]))) if x.role == "karthik" else '<span class="ticker">%s</span>' % esc(r["symbol"])
        rows.append((sym, esc(money(r["mv"])), '<span class="%s">%s</span>' % (cls_for(r["upnl"]), esc(smoney(r["upnl"]))), esc(pct_plain(r["weight"], 1))))
    return chart_card("Open positions", data_table([("", "Ticker", False), ("", "Value", True), ("", "Unrealized", True), ("", "Weight", True)], rows, "Open positions", "Nothing is held. The portfolio is entirely cash.") +
                      ('<p class="small"><a href="/portfolio">All holdings</a></p>' if x.role != "family" else ""))


def overview_karthik(x: Ctx) -> str:
    repo = NewsRepo(x.store)
    sigs = {s["event_id"]: s for s in repo.signals()}
    latest = sorted(repo.all_events(), key=lambda e: e["first_seen_at"], reverse=True)[:5]
    cands = sorted(repo.signals(), key=lambda s: s["created_at"], reverse=True)[:4]
    filled = ud.pipeline(x.store)["filled_trades"]
    p, rk = x.port, x.rk
    today = (p["equity"] - rk["day_start"]) if (p["equity"] is not None and rk["day_start"] is not None) else None
    head = hero(("Anchorline Capital", "Paper-trading pilot", "Long-only US equities"),
                "Quiet capital, <em>loud evidence.</em>",
                "Every candidate carries a written reason, a verbatim quote and a counter-thesis. Pretend money, real discipline.",
                (("Portfolio equity", esc(money(p["equity"])), esc("Started at $100,000.00"), ""),
                 ("Today", esc(smoney(today)) if today is not None else "n/a", esc("%sso far today" % _arrow(today)) if today is not None else "No reading yet today", cls_for(today) if today is not None else ""),
                 ("Open positions", esc(p["n_open"]), esc("Nothing is held" if not p["n_open"] else "Currently held"), "")),
                '<a class="pill glass" href="/news">Open News Intelligence &rarr;</a>')
    top = '<div class="grid g-main mt">%s%s</div>' % (equity_card(x), positions_mini(x) + '<div class="mt">%s</div>' % attention_card(x))
    mid = '<div class="grid g-side mt">%s%s</div>' % (funnel_card(x), '<div>%s<div class="mt">%s</div></div>' % (allocation_card(x), risk_snapshot_card(x)))
    two = '<div class="grid g-2 mt">%s%s</div>' % (
        chart_card("Latest news", news_list(x, latest, sigs) + '<p class="small"><a href="/market">All news and filings</a></p>', "Newest first. The badge shows whether the item entered the AI pipeline."),
        chart_card("Recent AI decisions", decision_cards(x, cands, filled) + '<p class="small"><a href="/decisions">All decisions</a></p>', "Rejections are shown too; nothing is hidden."))
    deadl = chart_card("Upcoming holding deadlines", _deadline_body(x), "Entry session counts as day 1; the last holding session is day 3, capped at 18 Dec.")
    inc = chart_card("Recent incidents", _incident_body(x, 5))
    three = '<div class="grid g-3 mt">%s%s%s</div>' % (deadl, activity_card(x), inc)
    four = '<div class="grid g-2 mt">%s%s</div>' % (health_summary_card(x), cash_invested_card(x))
    return head + kpis(x) + top + mid + two + three + four + '<div class="mt">%s</div>' % ledger_section(x)


def risk_snapshot_card(x: Ctx) -> str:
    rk, pol = x.rk, x.policy
    body = (gauge("Largest position", rk["max_weight"], pol.max_position_pct, "max", scale_max=D(20)) + gauge("Cash reserve", rk["cash_pct"], pol.cash_reserve_pct, "min", scale_max=D(100)))
    return chart_card("Risk limits at a glance", body + '<p class="small"><a href="/risk">Open Risk &amp; Compliance</a></p>')


def _deadline_body(x: Ctx) -> str:
    sess = [(s.date.strftime("%a %d %b"), s.state.value.replace("_", " "), STATE_KIND.get(s.state.value, "idle")) for s in pilot_sessions(x.now)]
    dates = [s.date for s in pilot_sessions(x.now)]
    markers = []
    for r in x.rk["deadlines"]:
        if r["deadline"]:
            from datetime import date as _d
            dd = _d.fromisoformat(r["deadline"])
            if dd in dates:
                markers.append((r["symbol"], dates.index(dd), "%s: sell by close of %s" % (r["symbol"], r["deadline"])))
    return deadline_timeline(sess, markers, "Holding deadlines across pilot sessions")


def _risk_warnings(x: Ctx) -> str:
    rk, w = x.rk, []
    if rk["cash_pct"] is not None and rk["cash_pct"] < x.policy.cash_reserve_pct * D("1.2"):
        w.append("Cash is %s of equity; the reserve requirement is %s%%." % (pct_plain(rk["cash_pct"]), dn(x.policy.cash_reserve_pct)))
    if rk["max_weight"] is not None and rk["max_weight"] > x.policy.max_position_pct * D("0.8"):
        w.append("Largest position is %s of equity; the cap is %s%%." % (pct_plain(rk["max_weight"]), dn(x.policy.max_position_pct)))
    if rk["day_loss_pct"] is not None and rk["day_loss_pct"] > x.policy.daily_loss_halt_pct * D("0.5"):
        w.append("Equity is down %s today; entries halt at %s%%." % (pct_plain(rk["day_loss_pct"], 2), dn(x.policy.daily_loss_halt_pct)))
    if not w:
        return '<p class="pos"><strong>No limit is close to being breached.</strong></p><p class="small">Position cap, cash reserve and daily-loss halt are all well inside their limits (or no position is held).</p>'
    return '<ul class="attn">%s</ul>' % "".join("<li>%s<div class='t'>%s</div></li>" % (chip("warn", "Close"), esc(t)) for t in w)


def _incident_body(x: Ctx, n: int) -> str:
    inc = x.store.incidents()[-n:][::-1]
    if not inc:
        return empty_state("No incidents recorded", "Nothing has been flagged by the reconciler or risk engine.")
    return data_table([("", "When", False), ("", "Kind", False)], [(nw(fts(i["ts"])), esc(i["kind"])) for i in inc], "Incidents")


def ledger_section(x: Ctx) -> str:
    """Karthik-only audit blocks: every trade with its reason, running costs, source reliability, email audit, policy versions."""
    c, store = x.c, x.store
    trows = "".join(
        "<tr><td>%s</td><td>%s</td><td>%s</td><td class='n'>%s</td><td class='n'>%s</td><td class='n'>%s</td><td class='%s n'>%s</td><td>%s</td><td>%s</td></tr>" % (
            esc(r["t"]["symbol"]), esc(r["t"]["state"].replace("_", " ")), nw(fts(r["t"]["entry_time"])), esc(qty(r["buy_qty"])),
            esc(money(r["avg_buy"]) if r["avg_buy"] is not None else "n/a"), esc(money(r["avg_sell"]) if r["avg_sell"] is not None else "-"),
            cls_for(r["pnl"]), esc(smoney(r["pnl"]) if r["pnl"] is not None else "open"), _why_cell(r), safe_link(r["t"]["event_ref"]))
        for r in reversed(c["trades"]))
    ledger = ('<div class="wrap" tabindex="0" role="region" aria-label="Every trade"><table><thead><tr><th scope="col">Stock</th><th scope="col">State</th><th scope="col">Entered</th><th scope="col" class="n">Qty</th>'
              '<th scope="col" class="n">Avg buy</th><th scope="col" class="n">Avg sell</th><th scope="col" class="n">P&amp;L</th><th scope="col">Why</th><th scope="col">News link</th></tr></thead><tbody>%s</tbody></table></div>' % trows) if trows else empty_state("No trades yet", "Nothing was bought or sold.")
    cost_rows = [(esc(r["day"].strftime("%a %d %b")), esc(describe_day(r))) for r in daily_costs(store, [s.date for s in pilot_sessions(x.now)])]
    repo2 = PhaseCRepo(store)
    sw = [(esc(r["source_id"]), "%.2f" % (D(r["alpha"]) / (D(r["alpha"]) + D(r["beta"]))), "%.2f" % multiplier(D(r["alpha"]), D(r["beta"]), D(r["n_obs"])), esc("%.1f" % D(r["n_obs"])), esc(r["n_trades"])) for r in repo2.all_stats()]
    em = [(nw(fts(e["received_at"])), esc(e["from_addr"] or "?"), esc(e["subject"]), esc(e["auth_status"]), esc(e["status"])) for e in reversed(store.inbound_all()[-15:])]
    q = store.quarantine_list()
    return ('<section class="card"><header><div><h2>Audit ledger (Karthik)</h2><p>Transparency first: every trade with its reason and evidence, costs, source weights and email audit.</p></div></header>'
            '<h3>Every trade, with its reason and evidence</h3>%s'
            '<details><summary>Running cost per day</summary><p class="small">Measured, estimated and unknown costs are kept apart. Unknown is never shown as zero.</p>%s</details>'
            '<details><summary>Policy versions</summary><p class="small">Every accepted policy change with its sender-authentication evidence. Full history is on Risk &amp; Compliance.</p>%s</details>'
            '<details><summary>Source reliability (learning)</summary><p class="small">Small samples: weights stay neutral until 3 effective observations and are bounded 0.70 to 1.20.</p>%s</details>'
            '<details><summary>Email audit</summary><p class="small">Message bodies are not shown.</p>%s</details>'
            '<details><summary>Quarantined (unknown) positions: %d</summary>%s</details></section>') % (
        ledger, data_table([("", "Session", False), ("", "Cost", False)], cost_rows, "Running cost per day"),
        data_table([("", "Version", False), ("", "Effective", False), ("", "Change", False), ("", "Sender evidence", False)],
                   [("v%d" % r["version"], nw(fts(r["effective"])), esc("; ".join("%s: %s to %s" % (k.replace("_", " "), a, b) for k, (a, b) in r["changes"].items()) or "initial defaults"), esc(r["evidence"]))
                    for r in ud.policy_rows(store)], "Policy versions", "No policy versions recorded."),
        data_table([("", "Source", False), ("", "Reliability", True), ("", "Weight multiplier", True), ("", "Observations", True), ("", "Trades", True)], sw, "Source reliability",
                   "No source has been scored from a closed trade yet; all weights are neutral (1.00)."),
        data_table([("", "Received", False), ("", "From", False), ("", "Subject", False), ("", "Authentication", False), ("", "Outcome", False)], em, "Inbound email audit", "No inbound email recorded."),
        len(q), data_table([("", "Symbol", False), ("", "Qty", True), ("", "First seen", False), ("", "Note", False)], [(esc(r["symbol"]), esc(r["qty"]), nw(fts(r["first_seen"])), esc(r["note"])) for r in q], "Quarantine", "No unknown positions."))


def _why_cell(r: Dict[str, Any]) -> str:
    t, sig = r["t"], r["sig"]
    if not sig:
        return "No structured reason is recorded for this trade."
    return ("<strong>%s</strong><br>Evidence: &ldquo;%s&rdquo;<br>Thesis: %s<br>Counter-thesis: %s<br>Score %s (threshold %s)<br><span class=\"small\">Sell by close of %s. Exit: %s</span>" % (
        esc(sig["claim"]), esc(sig["evidence_excerpt"]), esc(sig["thesis"]), esc(sig["counter_thesis"]), esc(sig["score"]), esc(sig["threshold"]), esc(t["deadline_session"]), esc(t["exit_reason"] or t["close_reason"] or "-")))


def overview_anand(x: Ctx) -> str:
    f = ud.pipeline(x.store)
    st = {s["label"]: s for s in f["stages"]}
    conv = '<p class="num"><strong>%d</strong> news items &rarr; <strong>%d</strong> analysed by AI &rarr; <strong>%d</strong> passed quality scoring &rarr; <strong>%d</strong> orders filled.</p>' % (
        st["News ingested"]["n_in"], st["Extracted"]["n_pass"], st["Threshold passed"]["n_pass"], st["Filled / rejected"]["n_pass"])
    conv_card = chart_card("Candidate conversion", conv + '<p class="small">Quality threshold is 0.70 and is never lowered to reach a trade target.</p>')
    risk_s = chart_card("Risk summary", _risk_warnings(x) + '<p><a href="/risk">Open Risk &amp; Compliance</a></p>')
    inc = chart_card("Important incidents", _incident_body(x, 5))
    pos = chart_card("Holdings", positions_table(x, drill=False) + '<p><a href="/portfolio">Open Portfolio</a></p>')
    trades = _trades_per_day_card(x)
    body = (page_head("Executive summary", "Performance, allocation, trading activity and health, without the technical detail.") + kpis(x) + '<div class="mt"></div>' +
            '<div class="grid g-main">%s%s</div>' % (equity_card(x), attention_card(x)) +
            '<div class="grid g-2 mt">%s%s</div>' % (allocation_card(x), cash_invested_card(x)) +
            '<div class="grid g-2 mt">%s%s</div>' % (trades, conv_card) +
            '<div class="mt">%s</div>' % pos +
            '<div class="grid g-3 mt">%s%s%s</div>' % (risk_s, health_summary_card(x), inc) +
            '<div class="mt">%s</div>' % sessions_card(x) +
            '<p class="small">Realized profit/loss on closed trades: %s. Value changes also include open positions not yet sold. Paper account only.</p>' % esc(smoney(x.port["realised"])))
    return body


def _trades_per_day_card(x: Ctx) -> str:
    from collections import Counter
    cnt: Counter = Counter()
    for r in x.c["trades"]:
        if r["t"]["entry_time"]:
            cnt[datetime.fromisoformat(r["t"]["entry_time"]).astimezone(cal.NY).strftime("%a %d %b")] += 1
    days = [s.date.strftime("%a %d %b") for s in pilot_sessions(x.now)]
    items = [(d, D(cnt.get(d, 0)), "%d trade(s) entered" % cnt.get(d, 0)) for d in days]
    return chart_card("Daily trading activity", columns(items, "Trades entered per pilot session", "No trades have been entered in any session."), "Entries per session. Missed or future sessions show no bar because nothing happened (or has happened yet).")


def overview_family(x: Ctx, fid: str) -> str:
    n = D(N_FAMILIES)
    c, p = x.c, x.port
    share = (c["equity"] / n) if c["equity"] is not None else None
    start = ud.START_EQUITY / n
    chg = (share - start) if share is not None else None
    cash_share = (p["cash"] / n) if p["cash"] is not None else None
    cards = '<div class="grid g-kpi">%s</div>' % "".join([
        metric_card("Illustrative share of portfolio", esc(money(share))), metric_card("Change since start (%s)" % money(start), esc(smoney(chg)), "", cls_for(chg)),
        metric_card("Return", esc(pct(c["ret_pct"])), "", cls_for(c["ret_pct"])), metric_card("Share of cash", esc(money(cash_share))), metric_card("Completed trades", esc(c["n_closed"]))])
    split = alert("warn", "Illustrative split.", "").replace("<div><strong>Illustrative split.</strong></div>", "")
    note = ('<div class="alert warn" role="note"><span class="ic" aria-hidden="true"><span>i</span></span><div><strong>Illustrative split.</strong> This view assumes the pilot portfolio is shared equally by the %d '
            'families (1/%d each). It is <em>not</em> this family\'s actual balance or entitlement.</div></div>' % (N_FAMILIES, N_FAMILIES))
    items = [(r["symbol"], r["mv"] / n, money(r["mv"] / n)) for r in p["positions"] if r["mv"] is not None]
    if cash_share is not None:
        items.append(("Cash", cash_share, money(cash_share)))
    alloc = chart_card("Illustrative allocation", donut(items, "Illustrative family allocation", money(share), "family share") if items else empty_state("Nothing to allocate", "No figures yet."),
                       "Each holding divided by %d. Not actual family balances." % N_FAMILIES)
    hold_rows = [('<span class="ticker">%s</span>' % esc(r["symbol"]), esc(qty(r["held"])), esc(money(r["price"])), '<span class="%s">%s</span>' % (cls_for(r["ret"]), esc(pct(r["ret"]))), esc("Sell by close of %s" % r["deadline"] if r["deadline"] else "n/a")) for r in p["positions"]]
    holds = chart_card("Holdings (whole portfolio)", data_table([("", "Stock", False), ("", "Qty (whole portfolio)", True), ("", "Price", True), ("", "Return", True), ("", "Exit deadline", False)], hold_rows, "Holdings", "No open positions. Nothing is held at the moment."))
    trows = []
    for r in reversed(c["trades"]):
        pnl = (r["pnl"] / n) if r["pnl"] is not None else None
        trows.append(('<span class="ticker">%s</span>' % esc(r["t"]["symbol"]), esc(r["t"]["state"].replace("_", " ")), nw(fts(r["t"]["entry_time"])), esc(qty(r["buy_qty"])), esc(money(r["avg_buy"]) if r["avg_buy"] is not None else "n/a"),
                      esc(money(r["avg_sell"]) if r["avg_sell"] is not None else "-"), '<span class="%s">%s</span>' % (cls_for(pnl), esc(smoney(pnl) if pnl is not None else "open"))))
    trades = chart_card("Trades made for the pilot portfolio", data_table([("", "Stock", False), ("", "State", False), ("", "Entered", False), ("", "Qty (whole portfolio)", True), ("", "Avg buy", True), ("", "Avg sell", True), ("", "Family share of P&L", True)],
                                                                         trows, "Trades", "No trades yet. Nothing was bought or sold."))
    insight = ("The portfolio is all cash at the moment, so nothing can gain or lose until a trade is made." if not p["positions"] and p["cash"] is not None
               else "%d position(s) held; the largest is %s of the portfolio." % (len(p["positions"]), pct_plain(x.rk["max_weight"])) if p["positions"] else "No portfolio figures yet.")
    body = (page_head("Family view", "A simple picture of the pilot portfolio, divided equally for illustration.") + note + cards +
            '<div class="grid g-main" style="margin-top:12px">%s%s</div>' % (equity_card(x, D(1) / n, "Illustrative family share", "start", "Family share over time"), alloc) +
            '<div class="grid g-2 mt">%s%s</div>' % (holds, chart_card("In plain words", "<p>%s</p><p class='small'>Paper money in a practice account; this is not advice.</p>" % esc(insight))) +
            '<div class="mt">%s</div>' % trades)
    return body


# ---------------------------------------------------------------------------------------------
# PORTFOLIO
# ---------------------------------------------------------------------------------------------
def page_portfolio(x: Ctx, q: Dict[str, str]) -> str:
    p, drill = x.port, x.role == "karthik"
    pnl_card = chart_card("Realized versus unrealized P&L", _pnl_chart(x), "Realized comes from closed trades; unrealized from open positions at the latest price.")
    expo = chart_card("Position exposure", hbars([(r["symbol"], r["weight"], pct_plain(r["weight"], 2)) for r in p["positions"] if r["weight"] is not None], "Position weight by holding",
                                                 "No open positions, so there is no exposure."), "Share of equity per position. The cap is %s%%." % dn(x.policy.max_position_pct))
    hist = trade_history_card(x, q)
    summary = chart_card("Portfolio summary", '<dl class="kv"><dt>Portfolio equity</dt><dd class="num">%s</dd><dt>Starting capital</dt><dd class="num">%s</dd><dt>Current cash</dt><dd class="num">%s</dd><dt>Invested capital</dt><dd class="num">%s</dd>'
                         '<dt>Realized P&amp;L</dt><dd class="num %s">%s</dd><dt>Unrealized P&amp;L</dt><dd class="num %s">%s</dd><dt>Total return</dt><dd class="num %s">%s</dd></dl>' % (
                             esc(money(p["equity"])), esc(money(p["start"])), esc(money(p["cash"])), esc(money(p["invested"])), cls_for(p["realised"]), esc(smoney(p["realised"])),
                             cls_for(p["unrealised"]), esc(smoney(p["unrealised"])), cls_for(p["total_return_pct"]), esc(pct(p["total_return_pct"]))))
    unm = ""
    if p["unmanaged"]:
        unm = error_state("Broker positions without a recorded trade", "%s. These are quarantined and never traded." % ", ".join("%s x%s" % (u["symbol"], u["qty"]) for u in p["unmanaged"]))
    body = (page_head("Portfolio", "Holdings, performance and every trade the system has made.") + unm +
            kpis(x) + '<div class="grid g-main mt">%s%s</div>' % (equity_card(x), summary) +
            '<div class="mt">%s</div>' % chart_card("Holdings", positions_table(x, drill), "Open positions at the latest snapshot." + (" Select a ticker for the full thesis and audit trail." if drill else "")) +
            '<div class="grid g-2 mt">%s%s</div>' % (allocation_card(x), expo) +
            '<div class="grid g-2 mt">%s%s</div>' % (cash_invested_card(x), pnl_card) +
            '<div class="mt">%s</div>' % hist)
    return body


def _pnl_chart(x: Ctx) -> str:
    p = x.port
    items = [("Realized", p["realised"] if p["realised"] is not None else D(0), smoney(p["realised"]))]
    if p["unrealised"] is not None:
        items.append(("Unrealized", p["unrealised"], smoney(p["unrealised"])))
    vals = [abs(i[1]) for i in items]
    if not vals or max(vals) == 0:
        return empty_state("No profit or loss yet", "No trade has closed and no position is held, so both are zero. No performance is invented." + ("" if p["unrealised"] is not None else " Unrealized is unknown because no snapshot exists."))
    top = max(vals)
    W = 520
    rows = []
    for n, (lab, v, txt) in enumerate(items):
        y = 10 + n * 40
        w = float(abs(v) / top) * 200
        x0 = 260 if v >= 0 else 260 - w
        col = "#17653d" if v >= 0 else "#a52a22"
        rows.append('<text x="90" y="%d" font-size="12" text-anchor="end">%s</text><rect x="%.1f" y="%d" width="%.1f" height="22" rx="3" fill="%s"><title>%s: %s</title></rect><text x="%.1f" y="%d" font-size="12">%s</text>' % (y + 16, lab, x0, y, max(w, 1.5), col, lab, esc(txt), (260 + w + 6) if v >= 0 else 266, y + 16, esc(txt)))
    return '<svg class="chart" viewBox="0 0 %d %d" role="img" aria-label="Realized versus unrealized P&amp;L"><desc>%s</desc><line x1="260" x2="260" y1="4" y2="%d" stroke="#5d6675"/>%s</svg>' % (
        W, 20 + 40 * len(items), esc("; ".join("%s %s" % (a, c) for a, _, c in items)), 14 + 40 * len(items), "".join(rows))


def trade_history_card(x: Ctx, q: Dict[str, str]) -> str:
    hist = ud.trade_history(x.store, x.c)
    sym, st, pl, src, d0, d1 = (q.get(k, "").strip() for k in ("ticker", "status", "pnl", "source", "from", "to"))

    def ok(h: Dict[str, Any]) -> bool:
        if sym and sym.upper() not in h["symbol"]:
            return False
        if st and h["state"] != st:
            return False
        if pl == "win" and not (h["pnl"] is not None and h["pnl"] > 0):
            return False
        if pl == "loss" and not (h["pnl"] is not None and h["pnl"] < 0):
            return False
        if pl == "open" and h["pnl"] is not None:
            return False
        if src and (h["source"] or "") != src:
            return False
        day = h["entry_time"][:10] if h["entry_time"] else ""
        if d0 and (not day or day < d0):
            return False
        if d1 and (not day or day > d1):
            return False
        return True
    rows = [h for h in hist if ok(h)]
    keys = {"symbol": lambda h: h["symbol"], "entry": lambda h: h["entry_time"], "qty": lambda h: h["qty"], "pnl": lambda h: h["pnl"], "state": lambda h: h["state"]}
    rows, k, desc = sort_items(rows, keys, q.get("sort"), "-entry")
    states = sorted({h["state"] for h in hist})
    sources = sorted({h["source"] for h in hist if h["source"]})
    opt = lambda vals, cur: "".join('<option value="%s"%s>%s</option>' % (esc(v), " selected" if v == cur else "", esc(l)) for v, l in vals)
    form = ('<form class="filters" method="get" action="/portfolio" aria-label="Filter trades">'
            '<label>Ticker<input name="ticker" value="%s" maxlength="8" autocomplete="off"></label>'
            '<label>Status<select name="status">%s</select></label><label>Profit / loss<select name="pnl">%s</select></label>'
            '<label>News source type<select name="source">%s</select></label><label>From<input type="date" name="from" value="%s"></label><label>To<input type="date" name="to" value="%s"></label>'
            '<button class="btn" type="submit">Apply filters</button><a class="btn ghost" href="/portfolio">Clear</a></form>') % (
        esc(sym), opt([("", "Any")] + [(s, s.replace("_", " ")) for s in states], st), opt([("", "Any"), ("win", "Profit"), ("loss", "Loss"), ("open", "Not yet closed")], pl),
        opt([("", "Any")] + [(s, s.replace("_", " ")) for s in sources], src), esc(d0), esc(d1))
    drill = x.role == "karthik"
    out = [(('<a class="ticker" href="/portfolio/position/%d">%s</a>' % (h["id"], esc(h["symbol"]))) if drill else '<span class="ticker">%s</span>' % esc(h["symbol"]), esc(h["state"].replace("_", " ")), nw(fts(h["entry_time"])),
            nw(fts(h["closed_at"]) or "–"), esc(qty(h["qty"])), esc(money(h["avg_buy"]) if h["avg_buy"] is not None else "n/a"), esc(money(h["avg_sell"]) if h["avg_sell"] is not None else "–"),
            '<span class="%s">%s</span>' % (cls_for(h["pnl"]), esc(smoney(h["pnl"]) if h["pnl"] is not None else "open")), esc((h["source"] or "n/a").replace("_", " "))) for h in rows]
    cols = [("symbol", "Ticker", False), ("state", "Status", False), ("entry", "Entered", False), ("", "Closed", False), ("qty", "Qty", True), ("", "Avg buy", True), ("", "Avg sell", True), ("pnl", "P&L", True), ("", "Source type", False)]
    body = form + data_table(cols, out, "Trade history (%d of %d shown)" % (len(rows), len(hist)), "No trade matches these filters." if hist else "No trades yet. Nothing was bought or sold.", k, desc, {kk: vv for kk, vv in q.items() if vv})
    return chart_card("Trade history", body, "Filter by date, ticker, status, profit/loss and news source type. Sort by clicking a heading.")


def page_position(x: Ctx, tid: int) -> Optional[str]:
    d = ud.position_detail(x.store, tid, x.now, x.port["equity"])
    if d is None:
        return None
    t, sig, ev = d["trade"], d["sig"], d["event"]
    held_row = next((r for r in x.port["positions"] if r["trade"]["id"] == tid), None)
    thesis = ('<div class="ai-box"><h3>AI-generated interpretation (not source text)</h3><dl class="kv"><dt>Claim</dt><dd>%s</dd><dt>Thesis</dt><dd>%s</dd><dt>Counter-thesis</dt><dd>%s</dd><dt>Classification</dt><dd>%s</dd>'
              '<dt>Score / threshold</dt><dd class="num">%s / %s</dd></dl></div>' % (esc(sig["claim"]), esc(sig["thesis"]), esc(sig["counter_thesis"]), esc((sig["direction"] or "n/a")), esc(sig["score"]), esc(sig["threshold"]))) if sig else empty_state("No structured thesis recorded", "This trade has no linked signal row.")
    source = ('<div class="src-box"><h3>Original source</h3><dl class="kv"><dt>Headline</dt><dd>%s</dd><dt>Source</dt><dd>%s</dd><dt>Link</dt><dd>%s</dd><dt>Published</dt><dd>%s</dd><dt>Verbatim evidence</dt><dd>&ldquo;%s&rdquo;</dd></dl></div>' % (
        esc(ev["title"] if ev else "n/a"), esc(ev["source_id"] if ev else "n/a"), safe_link(t["event_ref"]), nw(fts(ev["published_at"]) if ev else ""), esc(sig["evidence_excerpt"] if sig else "n/a")))
    ord_rows = [(esc(o["purpose"]), esc(o["side"]), esc(o["qty"]), esc(money(D(o["limit_price"]))), esc(o["status"]), esc(o["filled_qty"]), esc(money(D(o["filled_avg_price"])) if o["filled_avg_price"] else "–"), nw(fts(o["created_at"]))) for o in d["orders"]]
    orders = data_table([("", "Purpose", False), ("", "Side", False), ("", "Qty", True), ("", "Limit", True), ("", "Status", False), ("", "Filled", True), ("", "Avg fill", True), ("", "Created", False)], ord_rows, "Order history", "No orders recorded.")
    fill_rows = [(esc(f["side"]), esc(f["qty"]), esc(money(D(f["price"]))), nw(fts(f["time"]))) for f in d["fills"]]
    fills = data_table([("", "Side", False), ("", "Qty", True), ("", "Price", True), ("", "Time", False)], fill_rows, "Fills (entry and exit history)", "No fills yet.")
    aud = data_table([("", "When", False), ("", "Event", False), ("", "Detail", False)], [(nw(fts(a["ts"])), esc(a["kind"].replace("_", " ")), esc(json.dumps(a["detail"], sort_keys=True)[:200])) for a in d["audit"]], "Audit events for this trade", "No audit events.")
    exposure = ('<dl class="kv"><dt>Market value</dt><dd class="num">%s</dd><dt>Weight in portfolio</dt><dd class="num">%s (cap %s%%)</dd><dt>Unrealized P&amp;L</dt><dd class="num %s">%s</dd></dl>' % (
        esc(money(held_row["mv"])), esc(pct_plain(held_row["weight"], 2)), dn(x.policy.max_position_pct), cls_for(held_row["upnl"]), esc(smoney(held_row["upnl"])))) if held_row else '<p class="small">Position is not currently held.</p>'
    head = page_head("%s – trade #%d" % (t["symbol"], tid), "State: %s. Entered %s. Sell by close of %s (entry session counts as day 1)." % (t["state"].replace("_", " "), fts(t["entry_time"]) or "n/a", t["deadline_session"] or "n/a"),
                     '<a class="btn ghost" href="/portfolio">&larr; Portfolio</a>')
    er = d["exit_request"]
    extra = alert("warn", "Exit requested", "Reason: %s." % er["reason"]) if er else ""
    ph = ud.price_history(x.rows, t["symbol"])
    avg = held_row["avg"] if held_row else None
    pchart = chart_card("Price since entry (from portfolio snapshots)", line_chart(ph, avg, "%s price" % t["symbol"], D(1), "entry price", money) if held_row else empty_state("Position is not held", "Price readings are recorded only while a position is open."),
                        "Each point is the broker price recorded in a portfolio snapshot. Volume and open-high-low-close bars are not stored, so no candlestick is drawn.")
    return head + extra + '<div class="mt">%s</div>' % pchart + '<div class="grid g-2 mt">%s%s</div>' % (source, thesis) + '<div class="grid g-2 mt">%s%s</div>' % (
        chart_card("Current risk exposure", exposure), chart_card("Holding deadline", "<p class='num'><strong>Sell by close of %s</strong></p><p class='small'>Entry session %s counts as day 1; maximum %d sessions; final liquidation 18 Dec 2026.</p>" % (esc(t["deadline_session"]), esc(t["entry_session"]), IMMUTABLE_MAX_HOLD_SESSIONS))) + \
        '<div class="mt">%s</div><div class="mt">%s</div><div class="mt">%s</div>' % (chart_card("Orders", orders), chart_card("Entry and exit history", fills), chart_card("Audit trail", aud))


# ---------------------------------------------------------------------------------------------
# MARKET & NEWS
# ---------------------------------------------------------------------------------------------
def page_market(x: Ctx, q: Dict[str, str]) -> str:
    repo = NewsRepo(x.store)
    evs = repo.all_events()
    sig_by_event = {s["event_id"]: s for s in repo.signals()}
    sym, srcf, stf, cat = (q.get(k, "").strip() for k in ("ticker", "source", "status", "category"))
    sources = sorted({e["source_id"] for e in evs})
    cats = sorted({s["event_type"] for s in sig_by_event.values() if s["event_type"]})
    rows = []
    for e in evs:
        s = sig_by_event.get(e["id"])
        st = ("rejected: " + (e["reject_reason"] or "")) if e["status"] == "rejected" else ("analysed" if s else "awaiting analysis")
        rows.append({"e": e, "s": s, "status": st, "cat": (s["event_type"] if s else None)})
    rows = [r for r in rows if (not sym or sym.upper() in (r["e"]["symbol"] or "")) and (not srcf or r["e"]["source_id"] == srcf) and (not stf or r["status"].startswith(stf)) and (not cat or r["cat"] == cat)]
    keys = {"published": lambda r: r["e"]["published_at"], "ticker": lambda r: r["e"]["symbol"], "source": lambda r: r["e"]["source_id"], "status": lambda r: r["status"]}
    rows, k, desc = sort_items(rows, keys, q.get("sort"), "-published")
    opt = lambda vals, cur: "".join('<option value="%s"%s>%s</option>' % (esc(v), " selected" if v == cur else "", esc(l)) for v, l in vals)
    form = ('<form class="filters" method="get" action="/market" aria-label="Filter news"><label>Ticker<input name="ticker" value="%s" maxlength="8"></label><label>Source<select name="source">%s</select></label>'
            '<label>Processing status<select name="status">%s</select></label><label>Event category<select name="category">%s</select></label><button class="btn" type="submit">Apply filters</button><a class="btn ghost" href="/market">Clear</a></form>') % (
        esc(sym), opt([("", "Any")] + [(s, s) for s in sources], srcf), opt([("", "Any"), ("rejected", "Rejected at intake"), ("analysed", "Analysed"), ("awaiting", "Awaiting analysis")], stf), opt([("", "Any")] + [(c, c.replace("_", " ")) for c in cats], cat))
    out = [('<a href="/market/news/%d">%s</a>' % (r["e"]["id"], esc(r["e"]["title"][:100])), ('<span class="ticker">%s</span>' % esc(r["e"]["symbol"])) if r["e"]["symbol"] else "–", esc(r["e"]["source_id"]), nw(fts(r["e"]["published_at"])),
            esc((r["cat"] or "n/a").replace("_", " ")), _direction_chip(r["s"]), chip({"a": "ok", "r": "bad"}.get(r["status"][0], "info"), r["status"])) for r in rows]
    cols = [("", "Headline", False), ("ticker", "Ticker", False), ("source", "Source", False), ("published", "Published", False), ("", "Category", False), ("", "AI view", False), ("status", "Processing", False)]
    table = data_table(cols, out, "News and filings (%d of %d)" % (len(rows), len(evs)), "No news has been ingested yet." if not evs else "Nothing matches these filters.", k, desc, {a: b for a, b in q.items() if b})
    mk = x.mkt
    idx_names = ("S&P 500", "Nasdaq Composite", "Dow Jones")
    tiles = "".join("<div><b>%s</b><span>Unavailable: no index feed is connected</span></div>" % esc(n) for n in ("Major US index 1", "Major US index 2", "Major US index 3"))
    ind = chart_card("Market indices", '<div class="idx">%s</div>' % tiles + error_state("Index data is unavailable", "No market-index feed is connected, so no index level is shown. Nothing here is estimated."), "Index levels appear only if a reliable feed exists.")
    status = chart_card("US market status", '<p><strong>%s</strong></p><p class="small">Derived from the NYSE calendar (09:30–16:00 ET), not from a live exchange feed.</p>' % esc(mk[1]), "")
    act = chart_card("News ingestion activity", columns([(k2, D(v), "%d item(s)" % v) for k2, v in ud.news_activity(evs, x.now)], "Items ingested per hour (ET)", "Nothing has been ingested yet."), "Hours with no item are not drawn. Source: first-seen time of each stored item.")
    wl = ud.watchlist(x.store, x.port, x.rows, x.now)
    wrows = []
    for w in wl:
        chg = '<span class="%s">%s%s (%s)</span>' % (cls_for(w["chg"]), _arrow(w["chg"]), esc(smoney(w["chg"])), esc(pct(w["chg_pct"]))) if w["chg"] is not None else '<span class="mute">Unavailable</span>'
        wrows.append(('<span class="ticker">%s</span>' % esc(w["symbol"]), esc(w["company"] or "n/a"), esc(money(w["price"])) if w["price"] is not None else '<span class="mute">Price unavailable</span>',
                      chg, '<span class="mute">Not recorded</span>', nw(fts(w["ts"].isoformat())) if w["ts"] else '<span class="mute">n/a</span>',
                      chip("ok", "Held") if w["held"] else chip("idle", "Candidate only"), esc(w["n_news"])))
    wcols = [("", "Ticker", False), ("", "Company", False), ("", "Latest price", True), ("", "Change since first reading today", True), ("", "Volume", True), ("", "Price as of", False), ("", "Status", False), ("", "News items", True)]
    watch = chart_card("Watchlist", data_table(wcols, wrows, "Tickers the system has held or read news about", "No ticker has been seen yet.") +
                       '<p class="small">Only held positions have a price, taken from the portfolio snapshot. The system does not store quotes, volume or daily change for other tickers, so they are shown as unavailable rather than estimated. Market status: %s.</p>' % esc(mk[1]),
                       "Held positions and every ticker named in ingested news.")
    cards_src = rows[:12]
    nl = news_list(x, [r["e"] for r in cards_src], sig_by_event)
    return (page_head("Market & News", "Public news and SEC filings the system has ingested, and what the AI made of them.", '<a class="btn" href="/news">Open News Intelligence Centre</a>') + '<div class="grid g-2">%s%s</div>' % (status, ind) +
            '<div class="mt">%s</div>' % watch + '<div class="grid g-side mt">%s%s</div>' % (chart_card("Latest news and filings", form + nl + ('<p class="small">Showing %d of %d matching items. Use the table below for the complete list.</p>' % (len(cards_src), len(rows))), "Select a headline for the original source text and the AI interpretation, kept apart."), act) +
            '<div class="mt">%s</div>' % chart_card("All news and filings (sortable)", table))


def _direction_chip(s: Optional[Dict[str, Any]]) -> str:
    if not s:
        return chip("idle", "Not analysed")
    d = s["direction"]
    return {"positive": chip("ok", "Bullish"), "negative": chip("bad", "Bearish"), "neutral": chip("idle", "Neutral")}.get(d, chip("warn", "Uncertain"))


def page_news(x: Ctx, eid: int) -> Optional[str]:
    repo = NewsRepo(x.store)
    try:
        e = repo.get_event(eid)
    except Exception:
        return None
    sigs = [s for s in repo.signals() if s["event_id"] == eid]
    s = sigs[0] if sigs else None
    src = ('<div class="src-box"><h3>Original source information</h3><dl class="kv"><dt>Headline</dt><dd>%s</dd><dt>Source</dt><dd>%s</dd><dt>Publisher</dt><dd>%s</dd><dt>Published</dt><dd>%s</dd><dt>First seen</dt><dd>%s</dd>'
           '<dt>Original link</dt><dd>%s</dd><dt>Company / ticker</dt><dd>%s</dd><dt>Intake status</dt><dd>%s</dd></dl></div>') % (
        esc(e["title"]), esc(e["source_id"]), esc(e["publisher"]), nw(fts(e["published_at"])), nw(fts(e["first_seen_at"])), safe_link(e["original_url"]), '<span class="ticker">%s</span>' % esc(e["symbol"]) if e["symbol"] else "not mapped",
        chip("ok", "accepted") if e["status"] == "accepted" else chip("bad", "rejected: %s" % (e["reject_reason"] or "")))
    if s:
        ai = ('<div class="ai-box"><h3>AI-generated interpretation (not source text)</h3><dl class="kv"><dt>Extracted event</dt><dd>%s</dd><dt>Event type</dt><dd>%s</dd><dt>Classification</dt><dd>%s</dd>'
              '<dt>Verbatim evidence</dt><dd>&ldquo;%s&rdquo;</dd><dt>Thesis</dt><dd>%s</dd><dt>Counter-thesis</dt><dd>%s</dd><dt>Score / threshold</dt><dd class="num">%s / %s</dd><dt>Model</dt><dd>%s</dd></dl>'
              '<p><a href="/decisions/%d">Open the full decision record</a></p></div>') % (esc(s["claim"]), esc(s["event_type"]), _direction_chip(s), esc(s["evidence_excerpt"]), esc(s["thesis"]), esc(s["counter_thesis"]), esc(s["score"] or "not scored"), esc(s["threshold"] or "0.70"), esc(s["model"] or "n/a"), s["id"])
        if s["reject_reason"]:
            ai = ai.replace("</dl>", "<dt>Rejection reason</dt><dd>%s</dd></dl>" % esc(s["reject_reason"]), 1)
    else:
        ai = '<div class="ai-box"><h3>AI-generated interpretation</h3>%s</div>' % empty_state("No AI analysis exists for this item", "It was rejected at intake or has not been evaluated yet.")
    body = e["body"] or ""
    excerpt = '<details><summary>Show the stored source text excerpt</summary><div class="src-box"><p>%s</p><p class="small">First 1,500 characters of the stored text.</p></div></details>' % esc(body[:1500])
    return page_head("News item #%d" % eid, "", '<a class="btn ghost" href="/market">&larr; Market &amp; News</a>') + '<div class="grid g-2">%s%s</div>' % (src, ai) + '<div class="mt">%s</div>' % excerpt


# ---------------------------------------------------------------------------------------------
# AI DECISIONS
# ---------------------------------------------------------------------------------------------
def page_decisions(x: Ctx, q: Dict[str, str]) -> str:
    pl = ud.pipeline(x.store)
    sg = pl["signals"]
    codes = {s["id"]: ud.classify_signal(s, bool(s["trade_id"]) and s["trade_id"] in pl["filled_trades"]) for s in sg}
    sym, dec, mn = q.get("ticker", "").strip(), q.get("decision", "").strip(), q.get("min", "").strip()
    rows = [s for s in sg if (not sym or sym.upper() in s["symbol"]) and (not dec or codes[s["id"]] == dec)]
    if mn:
        try:
            lo = float(mn)
            rows = [s for s in rows if s["score"] not in (None, "") and float(s["score"]) >= lo]
        except ValueError:
            pass
    keys = {"created": lambda s: s["created_at"], "ticker": lambda s: s["symbol"], "score": lambda s: float(s["score"]) if s["score"] not in (None, "") else None}
    rows, k, desc = sort_items(rows, keys, q.get("sort"), "-created")
    opt = lambda vals, cur: "".join('<option value="%s"%s>%s</option>' % (esc(v), " selected" if v == cur else "", esc(l)) for v, l in vals)
    form = ('<form class="filters" method="get" action="/decisions" aria-label="Filter decisions"><label>Ticker<input name="ticker" value="%s" maxlength="8"></label><label>Decision<select name="decision">%s</select></label>'
            '<label>Minimum score<input name="min" value="%s" inputmode="decimal" size="5"></label><button class="btn" type="submit">Apply filters</button><a class="btn ghost" href="/decisions">Clear</a></form>') % (
        esc(sym), opt([("", "Any")] + [(c, l) for c, (_, l) in __import__("anchorline.ui_kit", fromlist=["x"]).DECISION_BADGE.items()], dec), esc(mn))
    out = [('<a href="/decisions/%d"><span class="ticker">%s</span></a>' % (s["id"], esc(s["symbol"])), esc((s["claim"] or "")[:80]), esc((s["event_type"] or "n/a").replace("_", " ")), esc(s["score"] or "–"),
            decision_badge(codes[s["id"]]), esc(s["reject_reason"] or s["last_gate"] or "")) for s in rows]
    cols = [("ticker", "Ticker", False), ("", "Claim", False), ("", "Event", False), ("score", "Score", True), ("", "Decision", False), ("", "Reason", False)]
    table = data_table(cols, out, "Candidates (%d of %d)" % (len(rows), len(sg)), "No candidates logged yet." if not sg else "Nothing matches these filters.", k, desc, {a: b for a, b in q.items() if b})
    buckets, n_sc = ud.score_buckets(sg)
    dist = chart_card("Signal quality distribution", columns([(lab, D(n), "%d signal(s)" % n) for lab, n in buckets], "Scores of evaluated signals", "No signal has been scored yet, so there is no distribution.", marker=(7, "0.70 threshold")) if n_sc else empty_state("No scored signals yet", "Neutral and negative events are rejected before scoring, so a chart would be empty. No scores are invented."),
                      "%d scored signal(s). Threshold 0.70 is the immutable minimum for this assignment." % n_sc)
    rej: Dict[str, int] = {}
    for s in sg:
        if codes[s["id"]] in ("rejected", "blocked", "skipped", "expired"):
            key = (s["reject_reason"] or s["last_gate"] or s["decision"]).split(":")[0]
            rej[key] = rej.get(key, 0) + 1
    for r_, n_ in list(pl["intake_rej"].items()) + list(pl["map_rej"].items()):
        rej["intake: " + str(r_)] = rej.get("intake: " + str(r_), 0) + n_
    rb = chart_card("Candidate rejection breakdown", hbars([(k2.replace("_", " "), D(v), str(v)) for k2, v in sorted(rej.items(), key=lambda kv: -kv[1])], "Why items were rejected", "Nothing has been rejected yet."), "Reasons counted from stored rows.")
    key = legend([("#c0392b", "Rejected"), ("var(--c3)", "Awaiting review / eligible"), ("var(--c1)", "Passed analysis / submitted"), ("var(--c2)", "Filled")])
    return (page_head("AI Decisions", "How each piece of news moves from headline to (maybe) an order, and why it stops where it stops.") +
            alert("info", "A decision is not a trade.", "Only candidates marked Filled became real paper trades. The minimum quality score is 0.70 and is not lowered.") +
            funnel_card(x) + '<div class="grid g-2 mt">%s%s</div>' % (dist, rb) + '<div class="mt">%s</div>' % chart_card("Candidate decisions", form + decision_cards(x, rows[:8], pl["filled_trades"]) + '<p class="small">Showing %d of %d.</p>' % (min(8, len(rows)), len(rows)), "Every candidate, including rejections, with its evidence and counter-argument.") + '<div class="mt">%s</div>' % chart_card("All candidates (sortable)", table))


def page_candidate(x: Ctx, sid: int) -> Optional[str]:
    repo = NewsRepo(x.store)
    try:
        s = repo.get_signal(sid)
    except Exception:
        return None
    pl_filled = {t["id"] for t in x.store.all_trades() if any(f["side"] == "buy" for f in x.store.fills_for_trade(t["id"]))}
    code = ud.classify_signal(s, bool(s["trade_id"]) and s["trade_id"] in pl_filled)
    try:
        ev = repo.get_event(s["event_id"])
    except Exception:
        ev = None
    src = ('<div class="src-box"><h3>Original source</h3><dl class="kv"><dt>Headline</dt><dd>%s</dd><dt>Source</dt><dd>%s</dd><dt>Link</dt><dd>%s</dd><dt>Published</dt><dd>%s</dd></dl></div>' % (
        esc(ev["title"] if ev else "n/a"), esc(ev["source_id"] if ev else "n/a"), safe_link(s["url"]), nw(fts(s["published_at"]))))
    comps = json.loads(s["components"]) if s["components"] else None
    comp_rows = [(esc(k.replace("_", " ")), esc(v)) for k, v in sorted(comps.items())] if comps else []
    ai = ('<div class="ai-box"><h3>AI-generated interpretation (not source text)</h3><dl class="kv"><dt>Event classification</dt><dd>%s &middot; %s</dd><dt>Verbatim evidence</dt><dd>&ldquo;%s&rdquo;</dd><dt>Thesis</dt><dd>%s</dd><dt>Counter-thesis</dt><dd>%s</dd></dl></div>' % (
        esc((s["event_type"] or "n/a").replace("_", " ")), _direction_chip(s), esc(s["evidence_excerpt"] or "none"), esc(s["thesis"] or "none"), esc(s["counter_thesis"] or "none")))
    scoring = ('<dl class="kv"><dt>Score</dt><dd class="num">%s</dd><dt>Threshold</dt><dd class="num">%s</dd><dt>Scoring version</dt><dd>%s</dd><dt>Source multiplier</dt><dd class="num">%s</dd></dl>%s' % (
        esc(s["score"] or "not scored"), esc(s["threshold"] or "0.70"), esc(s["scoring_version"] or "n/a"), esc(s["source_multiplier"] or "n/a"),
        data_table([("", "Component", False), ("", "Value", True)], comp_rows, "Score components") if comp_rows else ""))
    risk_dec = ('<dl class="kv"><dt>Last gate</dt><dd>%s</dd><dt>Final decision</dt><dd>%s</dd><dt>Rejection reason</dt><dd>%s</dd><dt>Link check</dt><dd>%s</dd></dl>' % (
        esc(s["last_gate"] or "n/a"), decision_badge(code), esc(s["reject_reason"] or "none"), esc(s["url_probe"] or "n/a")))
    trade = '<p><a href="/portfolio/position/%d">Open the linked trade #%d</a></p>' % (s["trade_id"], s["trade_id"]) if s["trade_id"] else '<p class="small">No order was created for this candidate.</p>'
    return (page_head("%s – decision #%d" % (s["symbol"], sid), "", '<a class="btn ghost" href="/decisions">&larr; AI Decisions</a>') + '<div class="grid g-2">%s%s</div>' % (src, ai) +
            '<div class="grid g-2 mt">%s%s</div>' % (chart_card("Quality score", scoring), chart_card("Risk decision and outcome", risk_dec + trade)))


# ---------------------------------------------------------------------------------------------
# RISK & COMPLIANCE
# ---------------------------------------------------------------------------------------------
def page_risk(x: Ctx) -> str:
    rk, p, pol = x.rk, x.port, x.policy
    limits = [("Maximum single position", "%s%% of equity (immutable ceiling %d%%)" % (dn(pol.max_position_pct), HARD_CAP_PCT)), ("Cash reserve", "at least %s%% of equity stays in cash" % dn(pol.cash_reserve_pct)),
              ("Maximum holding period", "%d trading sessions (entry session = day 1)" % pol.max_hold_days), ("Direction", "Long-only (no short selling)"), ("Leverage", "No margin"), ("Trading hours", "Regular hours only (no extended hours)"),
              ("Daily loss halt", "New entries stop at a %s%% loss on the day" % dn(pol.daily_loss_halt_pct)), ("Final liquidation", "Flat by the close of %s" % PILOT_END.strftime("%d %B %Y"))]
    rules = chart_card("Active limits", '<dl class="kv">%s</dl>' % "".join("<dt>%s</dt><dd>%s</dd>" % (esc(a), esc(b)) for a, b in limits), "Policy version %d. These limits cannot be bypassed from this dashboard." % pol.version)
    cash_ok = rk["cash_pct"]
    fee = "Largest position market value / portfolio equity, from the latest snapshot."
    meters = (gauge("Maximum single stock", rk["max_weight"], pol.max_position_pct, "max", scale_max=D(20), calc=fee, note="No position is held." if not p["positions"] and p["equity"] else "") +
              gauge("Minimum cash reserve", cash_ok, pol.cash_reserve_pct, "min", scale_max=D(100), calc="Cash / portfolio equity, from the latest snapshot. This is a floor: lower is worse.", note="Cash must stay at or above the reserve.") +
              gauge("Gross exposure", rk["gross"], D(100) - pol.cash_reserve_pct, "max", scale_max=D(100), calc="Invested capital / equity. The maximum follows from the cash reserve: 100% minus the reserve.") +
              gauge("Daily loss halt", (max(rk["day_loss_pct"], D(0)) if rk["day_loss_pct"] is not None else None), pol.daily_loss_halt_pct, "max", scale_max=D(5),
                    calc="(First snapshot of the day minus current equity) / first snapshot of the day.", note="Measured from the first snapshot of the day." if rk["day_start"] else "No snapshot yet today, so the day's loss is unknown."))
    util = chart_card("Limit utilisation", meters, "Dark tick is the limit; hatched area is the forbidden side. Status is always written, not colour only.")
    fixed = chart_card("Fixed rules", '<ul class="attn"><li>%s<div class="t"><strong>Long-only</strong><div class="small">No short selling.</div></div></li><li>%s<div class="t"><strong>No margin</strong><div class="small">No borrowed money.</div></div></li><li>%s<div class="t"><strong>Regular hours only</strong><div class="small">No extended-hours orders.</div></div></li><li>%s<div class="t"><strong>Maximum %d sessions</strong><div class="small">Entry session is day 1.</div></div></li><li>%s<div class="t"><strong>Flat by %s close</strong><div class="small">Final liquidation.</div></div></li></ul>' % (
        chip("ok", "Enforced"), chip("ok", "Enforced"), chip("ok", "Enforced"), chip("ok", "Enforced"), pol.max_hold_days, chip("ok", "Enforced"), PILOT_END.strftime("%d %b %Y")), "Structural rules of the pilot; they are not thresholds that drift.")
    rh = ud.risk_history(x.rows)
    hist_body = ""
    if len(rh["cash"]) >= 3:
        hist_body = ("<h3>Cash as %% of equity (minimum %s%%)</h3>" % dn(pol.cash_reserve_pct) + line_chart(rh["cash"], None, "Cash share of equity", D(1), "", lambda v: "%.1f%%" % v, [(pol.cash_reserve_pct, "minimum")], "#1f4fd1") +
                     "<h3 class=\"mt\">Largest position as %% of equity (maximum %s%%)</h3>" % dn(pol.max_position_pct) + line_chart(rh["largest"], None, "Largest position share", D(1), "", lambda v: "%.1f%%" % v, [(pol.max_position_pct, "maximum")], "#7a5aa6"))
    else:
        hist_body = empty_state("Not enough history", "Risk history is drawn from stored snapshots and needs at least three readings. Only the current values above are shown.")
    risk_hist = chart_card("Risk history", hist_body, "Computed from every stored snapshot; nothing is back-filled.")
    conc = chart_card("Position concentration", hbars([(r["symbol"], r["weight"], pct_plain(r["weight"], 2)) for r in p["positions"] if r["weight"] is not None], "Position weights", "No open positions, so nothing is concentrated.", limit=pol.max_position_pct, limit_label="%s%% cap" % dn(pol.max_position_pct)), "Each position as a share of equity; the dashed line is the cap.")
    dl = chart_card("Holding deadline timeline", _deadline_body(x), "Positions approaching liquidation appear on their deadline session.")
    blocked = [s for s in NewsRepo(x.store).signals() if (s["last_gate"] or "").startswith("risk:") or (s["reject_reason"] or "") == "daily_loss_halt"]
    bl = chart_card("Risk-blocked candidates", data_table([("", "Ticker", False), ("", "Score", True), ("", "Blocked by", False)], [('<a href="/decisions/%d"><span class="ticker">%s</span></a>' % (s["id"], esc(s["symbol"])) if x.role == "karthik" else '<span class="ticker">%s</span>' % esc(s["symbol"]), esc(s["score"] or "–"), esc(s["last_gate"] or s["reject_reason"])) for s in blocked], "Risk-blocked candidates", "No candidate has been blocked by a risk rule."))
    pv = ud.policy_rows(x.store)
    pol_rows = [("v%d" % r["version"], nw(fts(r["effective"])), esc("; ".join("%s: %s → %s" % (k.replace("_", " "), a, b) for k, (a, b) in r["changes"].items()) or "initial defaults"),
                 esc(r["evidence"]), chip("ok" if r["validation"] in ("ok", "valid", "accepted") else "info", r["validation"])) for r in pv]
    pol_t = chart_card("Policy versions", data_table([("", "Version", False), ("", "Effective", False), ("", "Previous → new value", False), ("", "Sender authentication evidence", False), ("", "Status", False)], pol_rows, "Policy versions", "No policy versions recorded."),
                       "Policy changes are accepted only from the authorised sender, are prospective, and never exceed the immutable limits.")
    tr = ud.audit_trail(x.store)

    def arows(rows: List[Dict[str, Any]], kind: str) -> List[Tuple[str, ...]]:
        return [(nw(fts(r.get("received_at") or r.get("ts"))), esc(r.get("subject") or r.get("kind") or ""), esc(r.get("auth_status") or r.get("detail") if isinstance(r.get("detail"), str) else r.get("auth_status") or "")) for r in rows]
    hist = chart_card("Compliance audit history", "<h3>Authentication failures</h3>" + data_table([("", "When", False), ("", "Subject", False), ("", "Auth result", False)], arows(tr["auth_failures"][-10:], "auth"), "Authentication failures", "None recorded.") +
                      "<h3 style='margin-top:12px'>Rejected policy requests</h3>" + data_table([("", "When", False), ("", "Subject", False), ("", "Auth result", False)], arows(tr["rejected_policy"][-10:], "policy"), "Rejected policy requests", "None recorded.") +
                      "<h3 style='margin-top:12px'>Risk incidents, unknown positions and deadline breaches</h3>" + data_table([("", "When", False), ("", "Kind", False)], [(nw(fts(i["ts"])), esc(i["kind"])) for i in tr["incidents"][-15:]], "Incidents", "No incidents recorded.") +
                      "<p class='small'>Unknown positions currently quarantined: %d. Deadline breaches recorded: %d.</p>" % (len(tr["quarantine"]), len(tr["breaches"])))
    return (page_head("Risk & Compliance", "The rules the system must obey, how close it is to each, and the record of changes and incidents.") + '<div class="grid g-main">%s%s</div>' % (util, '<div>%s<div class="mt">%s</div></div>' % (fixed, rules)) +
            '<div class="grid g-2 mt">%s%s</div>' % (conc, dl) + '<div class="mt">%s</div>' % risk_hist + '<div class="mt">%s</div>' % bl + '<div class="mt">%s</div>' % pol_t + '<div class="mt">%s</div>' % hist)


# ---------------------------------------------------------------------------------------------
# SYSTEM MONITOR
# ---------------------------------------------------------------------------------------------
def page_system(x: Ctx) -> str:
    s = x.sys
    four = [("Dashboard availability", "operational", "This page was served. It says nothing about freshness or the worker.", "now"),
            ("Snapshot freshness", s["snapshot"], ("Last portfolio snapshot %s." % ago(s["snap_age"])) if s["snap_age"] is not None else "No snapshot has been recorded.", ago(s["snap_age"])),
            ("Worker health", s["worker"], ("Last worker heartbeat %s (alive if under %d s)." % (ago(s["worker_age"]), ud.WORKER_OK_S)) if s["worker_age"] is not None else "No worker heartbeat has been recorded.", ago(s["worker_age"])),
            ("Broker connectivity", s["broker"], "Inferred from the last successful broker read that produced a snapshot; there is no separate live probe.", ago(s["snap_age"]))]
    cards = "".join('<div class="card metric"><div class="k">%s</div><div style="margin:6px 0">%s</div><div class="d">%s</div></div>' % (esc(a), status_badge(b), esc(c)) for a, b, c, _ in four)
    stale_alert = ""
    if s["snapshot"] in ("stale", "failed"):
        stale_alert = alert("bad", "The snapshot is stale", "The newest portfolio snapshot is %s old. Equity, cash and positions on every page may be out of date." % ago(s["snap_age"]).replace(" ago", ""), "alert")
    comp = [("Database availability", s["db"], "Queried successfully." if s["db"] == "operational" else "Query failed."), ("News ingestion", s["news"], ("Last item fetched %s." % ago(s["news_age"])) if s["news_age"] is not None else "No item has been ingested."),
            ("LLM provider", s["llm"], ("%d analyses stored; %d invalid outputs; last %s." % (s["llm_n"], s["llm_bad"], fts(s["llm_last"]))) if s["llm_last"] else "No LLM analysis has run yet."),
            ("Email polling", s["email"], "From the email_poll job state."), ("Outbox", s["outbox"], ", ".join("%s %d" % kv for kv in sorted(s["outbox_counts"].items())) or "No messages queued."),
            ("New entries", "operational" if s["entries_enabled"] else "pending", "Entries are enabled." if s["entries_enabled"] else "Entries are switched off (exits still run).")]
    comp_rows = [(esc(a), status_badge(b), esc(c)) for a, b, c in comp]
    jobs = [(esc(j["job"]), esc(j["key"]), status_badge({"ok": "operational", "done": "operational", "retry": "degraded", "error": "failed", "failed": "failed"}.get(j["status"], "unknown"), j["status"]), esc(j["attempts"]), nw(fts(j["updated_at"])), nw(fts(j["next_attempt_at"]) or "–"), esc((j["last_result"] or "")[:80])) for j in s["jobs"]]
    snaps = s["snaps"]
    hb = chart_card("Snapshot and worker activity timeline", timeline_dots([(t, lab) for t, lab in snaps], snaps[0][0], max(x.now, snaps[-1][0]), "Snapshot publication timeline") if len(snaps) >= 1 else empty_state("No observations", "No snapshot has been recorded."),
                    "One mark per recorded portfolio snapshot (the worker writes one each cycle). Red spans are gaps longer than 15 minutes. Individual worker heartbeats are not stored, only the latest.")
    news_act = chart_card("News ingestion activity", columns([(k, D(v), "%d item(s)" % v) for k, v in ud.news_activity(NewsRepo(x.store).all_events(), x.now)], "Items ingested per hour (ET)", "No news has been ingested yet."), "")
    fails = chart_card("Recent failures", data_table([("", "Job", False), ("", "Status", False), ("", "Detail", False)], [(esc(j["job"]), esc(j["status"]), esc((j["last_result"] or "")[:120])) for j in s["failing"]], "Failing jobs", "No job is currently failing.") +
                       "<h3 style='margin-top:12px'>System incidents</h3>" + (data_table([("", "When", False), ("", "Kind", False)], [(nw(fts(i["ts"])), esc(i["kind"])) for i in s["incidents"][-10:][::-1]], "Incidents") if s["incidents"] else empty_state("No incidents recorded", "Nothing has been flagged.")))
    return (page_head("System Monitor", "Is the system alive, is the data current, and is every part doing its job? Four different questions.") + stale_alert +
            '<div class="grid g-kpi" style="grid-template-columns:repeat(auto-fit,minmax(230px,1fr))">%s</div>' % cards +
            '<div class="mt">%s</div>' % hb + '<div class="grid g-2 mt">%s%s</div>' % (
                chart_card("Components", data_table([("", "Component", False), ("", "Status", False), ("", "Detail", False)], comp_rows, "Component status", "Nothing to show.")), news_act) +
            '<div class="mt">%s</div>' % chart_card("Scheduled jobs", data_table([("", "Job", False), ("", "Key", False), ("", "Status", False), ("", "Attempts", True), ("", "Last run", False), ("", "Next attempt", False), ("", "Last result", False)], jobs, "Scheduled jobs", "No job has run yet.")) +
            '<div class="mt">%s</div>' % fails + '<p class="small">Hosted note: on the hosted copy the clock is pinned to the snapshot time, so ages are measured at publication; the banner at the top shows the true age of the copy.</p>')
