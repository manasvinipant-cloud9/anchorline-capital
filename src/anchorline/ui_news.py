"""News Intelligence Centre pages (read-only, server-rendered, no scripts). Every external string goes through esc(); source evidence is kept
visually and textually separate from AI interpretation; unknown values are shown as 'Not recorded', never as zero."""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from . import ui_data as ud
from .news_classify import CATEGORIES
from .news_intel_store import NewsIntelRepo
from .news_providers import PROVIDERS
from .news_store import NewsRepo
from .ui_kit import (chart_card, chip, cls_for, data_table, empty_state, esc, fts, funnel_chart, hbars, line_chart, money, nw, page_head, pct, safe_link,
                     seg_links, sort_items, alert, metric_card)

D = Decimal
VIEWS = (("overview", "Overview"), ("feed", "News feed"), ("pipeline", "Pipeline"), ("providers", "Providers"))
MUTE = '<span class="mute">Not recorded</span>'
BASE_SOURCES = {"sec_edgar": "SEC EDGAR filings", "prnewswire": "PR Newswire (issuer releases)"}
IMP = {"high": "bad", "medium": "warn", "low": "idle"}
STATUS_TXT = {"ok": ("ok", "Active"), "not_configured": ("warn", "NOT CONFIGURED"), "disabled": ("idle", "Disabled"), "failed": ("bad", "Failing"),
              "rate_limited": ("warn", "Rate limited")}


class Data:
    def __init__(self, x: Any) -> None:
        self.x = x
        self.repo, self.intel = NewsRepo(x.store), NewsIntelRepo(x.store)
        self.evs = self.repo.all_events()
        self.meta, self.cls, self.rx = self.intel.all_meta(), self.intel.classes(), self.intel.reactions()
        self.sigs = self.repo.signals()
        self.sig_by_event: Dict[int, Dict[str, Any]] = {}
        for s in self.sigs:
            self.sig_by_event[s["event_id"]] = s
        self.clusters = {c["id"]: c for c in self.repo.all_clusters()}
        self.by_id = {e["id"]: e for e in self.evs}

    def ai_status(self, e: Dict[str, Any]) -> Tuple[str, str]:
        if e["status"] == "rejected":
            return "bad", "Rejected at intake"
        s = self.sig_by_event.get(e["id"])
        if not s:
            return "info", "Awaiting AI analysis"
        d = s["decision"]
        return {"candidate": ("ok", "Passed threshold"), "entered": ("ok", "Paper order placed"), "rejected": ("idle", "Rejected by AI review"),
                "skipped": ("warn", "Skipped"), "expired": ("idle", "Expired")}.get(d, ("idle", d or "n/a"))

    def dup_text(self, e: Dict[str, Any]) -> str:
        c = self.clusters.get(e["cluster_id"]) if e["cluster_id"] else None
        if c and c["n_events"] > 1:
            return "Also reported by %d other item(s)" % (c["n_events"] - 1)
        return "Unique" if e["status"] == "accepted" else "n/a"


def _utc_date(s: Optional[str]) -> str:
    try:
        return datetime.fromisoformat(s).astimezone(timezone.utc).date().isoformat()
    except (TypeError, ValueError):
        return ""


def _cat(cls: Optional[Dict[str, Any]]) -> str:
    return CATEGORIES.get(cls["category"], cls["category"]) if cls else "Not classified"


def _imp_chip(cls: Optional[Dict[str, Any]]) -> str:
    return chip(IMP.get(cls["importance"], "idle"), cls["importance"].capitalize()) if cls else chip("idle", "n/a")


def _pct_cell(v: Optional[str]) -> str:
    if v in (None, ""):
        return MUTE
    d = D(v)
    return '<span class="%s">%s</span>' % (cls_for(d), esc(pct(d)))


def _tick(sym: Optional[str]) -> str:
    return '<a class="ticker" href="/news/ticker/%s">%s</a>' % (esc(sym), esc(sym)) if sym else '<span class="tag">no ticker</span>'


def _reaction_cell(d: Data, e: Dict[str, Any]) -> str:
    r = d.rx.get(e["id"])
    if not r:
        return MUTE
    if r["status"] == "pending":
        return '<span class="mute">Pending</span>'
    if r["status"] != "ok":
        return '<span class="mute">Insufficient data</span>'
    return _pct_cell(r["after_60m_pct"])


def _nav(view: str) -> str:
    return seg_links([("/news?view=%s" % v, t, v == view) for v, t in VIEWS], "News Intelligence views")


def _item_list(d: Data, evs: List[Dict[str, Any]], empty_why: str) -> str:
    if not evs:
        return empty_state("Nothing here yet", empty_why)
    out = []
    for e in evs:
        c = d.cls.get(e["id"])
        out.append('<li><div class="meta">%s<span>%s</span><span>%s</span></div><a class="hl" href="/news/event/%d">%s</a><div class="ft">%s%s%s</div></li>' % (
            _tick(e["symbol"]), esc(e["original_publisher"] or e["publisher"] or e["source_id"]), nw(fts(e["published_at"])), e["id"], esc(e["title"]),
            chip("info", _cat(c)), _imp_chip(c), chip(*d.ai_status(e))))
    return '<ul class="news">%s</ul>' % "".join(out)


# ---------------------------------------------------------------------------------------------
def provider_rows(d: Data) -> List[Dict[str, Any]]:
    """One row per known source. Counts are measured from stored data; anything the system does not record is None (shown as Not recorded)."""
    x = d.x
    runs: Dict[str, List[Dict[str, Any]]] = {}
    for r in d.intel.runs():
        runs.setdefault(r["source_id"], []).append(r)
    costs = x.store._q("SELECT * FROM cost_event WHERE category='news_api'")
    out = []
    known = [(sid, name, None, ()) for sid, name in BASE_SOURCES.items()] + [(c.source_id, c.display_name, c.env_flag, c.env_keys) for c in PROVIDERS]
    for sid, name, flag, keys in known:
        ev = [e for e in d.evs if e["source_id"] == sid]
        rr = runs.get(sid, [])
        last = rr[-1] if rr else None
        polled = sum(r["polled"] for r in rr if r["status"] in ("ok", "rate_limited", "failed"))
        dups = sum(r["duplicates"] for r in rr)
        lat = [r["latency_ms"] for r in rr if r["latency_ms"] is not None]
        calls = sum(r["calls"] for r in rr)
        ids = {e["id"] for e in ev}
        clustered = [e for e in ev if e["cluster_id"] and d.clusters.get(e["cluster_id"], {}).get("n_events", 1) > 1]
        cost = [c for c in costs if c["provider"] == "news:" + sid]
        measured = sum((D(c["amount_usd"]) for c in cost if c["kind"] == "measured"), D(0))
        out.append({
            "id": sid, "name": name, "flag": flag, "keys": keys, "last": last, "events": len(ev),
            "unique": len({e["cluster_id"] for e in ev if e["cluster_id"]}), "mapped": sum(1 for e in ev if e["symbol"]),
            "accepted": sum(1 for e in ev if e["status"] == "accepted"), "classified": sum(1 for e in ev if e["id"] in d.cls),
            "reviewed": sum(1 for s in d.sigs if s["event_id"] in ids and s["decision"] in ("candidate", "entered")),
            "errors": sum(1 for r in rr if r["status"] in ("failed", "rate_limited")) if rr else None,
            "dup_rate": (D(dups) / D(polled) * 100) if (rr and polled) else None, "overlap": len(clustered),
            "latency": (sum(lat) // len(lat)) if lat else None, "calls": calls if rr else None,
            "cost_kind": ("measured" if any(c["kind"] == "measured" for c in cost) else "unknown") if cost else None, "cost": measured,
        })
    return out


def _state_chip(p: Dict[str, Any]) -> str:
    if p["last"]:
        return chip(*STATUS_TXT.get(p["last"]["status"], ("idle", p["last"]["status"])))
    if p["id"] in BASE_SOURCES:
        return chip("ok", "Active") if p["events"] else chip("idle", "No items yet")
    return chip("idle", "No run recorded")


def providers_view(d: Data) -> str:
    rows = provider_rows(d)
    nr = lambda v, suf="": esc("%s%s" % (v, suf)) if v is not None else MUTE  # noqa: E731
    cells = []
    for p in rows:
        need = ""
        if p["last"] and p["last"]["status"] == "not_configured" and p["flag"]:
            need = '<div class="small">Needs %s=true and %s set in the worker host environment.</div>' % (esc(p["flag"]), esc(" and ".join(p["keys"])) if p["keys"] else "a key")
        elif p["last"] and p["last"]["error"]:
            need = '<div class="small">Last error: %s</div>' % esc(p["last"]["error"])
        cost = MUTE if p["cost_kind"] is None else ("Unknown (price not recorded)" if p["cost_kind"] == "unknown" else esc(money(p["cost"])))
        cells.append(('<strong>%s</strong>%s' % (esc(p["name"]), need), _state_chip(p), nw(fts(p["last"]["ts"])) if p["last"] else MUTE, esc(p["events"]), esc(p["unique"]),
                      nr(None if p["dup_rate"] is None else "%.1f" % p["dup_rate"], "%"), esc(p["overlap"]), esc(p["mapped"]), esc(p["accepted"]), esc(p["classified"]),
                      esc(p["reviewed"]), nr(p["errors"]), nr(p["latency"], " ms"), nr(p["calls"]), cost))
    cols = [("", "Source", False), ("", "State", False), ("", "Last run", False), ("", "Articles stored", True), ("", "Unique stories", True), ("", "Duplicate rate", True),
            ("", "Overlap with other sources", True), ("", "Mapped to a ticker", True), ("", "Accepted (relevant)", True), ("", "Classified", True), ("", "Accepted for AI review", True),
            ("", "Errors", True), ("", "Avg latency", True), ("", "API calls", True), ("", "Cost", True)]
    t = data_table(cols, cells, "Provider performance comparison", "No sources are registered.")
    note = ('<p class="small"><strong>How to read this.</strong> Counts and latency are <em>measured</em> by this system from what it stored. "Not recorded" means the system has no measurement '
            '(for example SEC EDGAR and PR Newswire are not run through the provider logger), and is never shown as zero. Cost is shown only when a price was recorded; an API call is counted '
            'but its price is not assumed, so cost stays "Unknown" until a plan price is entered. Duplicate rate is duplicates the system already held divided by items fetched; overlap is '
            'stored articles that other sources also reported.</p>'
            '<p class="small"><strong>Licensing.</strong> Provider terms differ and some limit displaying their data to other people. See docs/NEWS_PROVIDER_EVALUATION.md before enabling any provider.</p>')
    return chart_card("Provider performance comparison", t + note, "Every integrated and planned source, side by side.")


def overview_view(d: Data) -> str:
    acc = [e for e in d.evs if e["status"] == "accepted"]
    kpis = '<div class="grid g-4">%s%s%s%s</div>' % (
        metric_card("Articles stored", str(len(d.evs)), "All sources, including rejected"), metric_card("Accepted and mapped", str(len(acc)), "One tradable ticker each"),
        metric_card("Classified", str(len(d.cls)), "Rule-based event category"), metric_card("With price reaction", str(sum(1 for r in d.rx.values() if r["status"] == "ok")),
                                                                                           "Observed move after publication"))
    moving = sorted([e for e in acc if (d.cls.get(e["id"]) or {}).get("importance") == "high"], key=lambda e: e["published_at"], reverse=True)[:8]
    tickers = Counter(e["symbol"] for e in acc if e["symbol"])
    cats = Counter((d.cls[e["id"]]["category"]) for e in acc if e["id"] in d.cls)

    def by(*names: str) -> List[Dict[str, Any]]:
        return sorted([e for e in acc if (d.cls.get(e["id"]) or {}).get("category") in names], key=lambda e: e["published_at"], reverse=True)[:5]
    sector = sorted([e for e in acc if (d.meta.get(e["id"]) or {}).get("sector")], key=lambda e: e["published_at"], reverse=True)[:5]
    prov = [(p["name"], p) for p in provider_rows(d)]
    stat = data_table([("", "Source", False), ("", "State", False), ("", "Articles", True)], [(esc(n), _state_chip(p), esc(p["events"])) for n, p in prov],
                      "Source status", "No sources.")
    sec_html = (_item_list(d, sector, "") if sector else empty_state("No sector data", "No connected source supplies a sector, so none is shown. Nothing is guessed."))
    g1 = '<div class="grid g-side mt">%s%s</div>' % (
        chart_card("Latest market-moving news", _item_list(d, moving, "Items the rules rate as high importance (earnings, guidance, M&A, FDA, investigations) appear here."),
                   "High-importance events by the rule-based classifier; importance is about the kind of event, not a forecast."),
        chart_card("Source status", stat))
    g2 = '<div class="grid g-2 mt">%s%s</div>' % (
        chart_card("Most discussed tickers", hbars([(k, D(v), "%d article(s)" % v) for k, v in tickers.most_common(8)], "Accepted articles per ticker", "No ticker has been mapped yet.")),
        chart_card("Events by category", hbars([(CATEGORIES[k], D(v), "%d" % v) for k, v in cats.most_common(8)], "Classified articles per category", "Nothing has been classified yet.")))
    g3 = '<div class="grid g-3 mt">%s%s%s</div>' % (
        chart_card("Earnings", _item_list(d, by("earnings", "guidance"), "No earnings or guidance news yet.")),
        chart_card("Regulatory and legal", _item_list(d, by("regulatory", "fda", "legal", "sec_filing"), "No regulatory, FDA, legal or filing news yet.")),
        chart_card("Sector news", sec_html))
    latest = sorted(acc, key=lambda e: e["published_at"], reverse=True)[:8]
    g4 = '<div class="mt">%s</div>' % chart_card("Latest articles (all categories)", _item_list(d, latest, "Accepted articles appear here once a source has been polled."),
                                                 "Newest accepted articles from every source; open one for the source evidence, classification and price reaction.")
    return kpis + g1 + g4 + g2 + g3


def feed_view(d: Data, q: Dict[str, str]) -> str:
    sym, sector, cat, pub, prov, status, df, dt_ = (q.get(k, "").strip() for k in ("ticker", "sector", "category", "publisher", "provider", "ai", "from", "to"))
    rows = []
    for e in d.evs:
        c, m = d.cls.get(e["id"]), d.meta.get(e["id"]) or {}
        rows.append({"e": e, "c": c, "m": m, "ai": d.ai_status(e)})

    def ok(r: Dict[str, Any]) -> bool:
        e = r["e"]
        return ((not sym or sym.upper() == (e["symbol"] or "")) and (not sector or (r["m"].get("sector") or "").lower() == sector.lower()) and
                (not cat or (r["c"] and r["c"]["category"] == cat)) and (not pub or pub.lower() in ((e["original_publisher"] or e["publisher"] or "").lower())) and
                (not prov or e["source_id"] == prov) and (not status or r["ai"][1] == status) and (not df or _utc_date(e["published_at"]) >= df) and (not dt_ or _utc_date(e["published_at"]) <= dt_))
    rows = [r for r in rows if ok(r)]
    keys = {"published": lambda r: r["e"]["published_at"], "ticker": lambda r: r["e"]["symbol"], "provider": lambda r: r["e"]["source_id"]}
    rows, k, desc = sort_items(rows, keys, q.get("sort"), "-published")
    opt = lambda vals, cur: "".join('<option value="%s"%s>%s</option>' % (esc(v), " selected" if v == cur else "", esc(l)) for v, l in vals)  # noqa: E731
    sources = sorted({e["source_id"] for e in d.evs})
    sectors = sorted({m["sector"] for m in d.meta.values() if m.get("sector")})
    ai_opts = ["Rejected at intake", "Awaiting AI analysis", "Passed threshold", "Paper order placed", "Rejected by AI review", "Skipped", "Expired"]
    form = ('<form class="filters" method="get" action="/news" aria-label="Filter news"><input type="hidden" name="view" value="feed"><label>Ticker<input name="ticker" value="%s" maxlength="8"></label>'
            '<label>Sector<select name="sector">%s</select></label><label>Event category<select name="category">%s</select></label><label>Publisher<input name="publisher" value="%s" maxlength="30"></label>'
            '<label>Provider<select name="provider">%s</select></label><label>AI decision status<select name="ai">%s</select></label>'
            '<label>From (UTC date)<input name="from" value="%s" maxlength="10" placeholder="YYYY-MM-DD"></label><label>To<input name="to" value="%s" maxlength="10" placeholder="YYYY-MM-DD"></label>'
            '<button class="btn" type="submit">Apply filters</button><a class="btn ghost" href="/news?view=feed">Clear</a></form>') % (
        esc(sym), opt([("", "Any")] + [(s, s) for s in sectors], sector), opt([("", "Any")] + [(c, l) for c, l in CATEGORIES.items()], cat), esc(pub),
        opt([("", "Any")] + [(s, s) for s in sources], prov), opt([("", "Any")] + [(s, s) for s in ai_opts], status), esc(df), esc(dt_))
    cells = [('<a href="/news/event/%d">%s</a>' % (r["e"]["id"], esc(r["e"]["title"][:110])), _tick(r["e"]["symbol"]), esc(_cat(r["c"])), _imp_chip(r["c"]),
              esc(r["e"]["source_id"]), esc(r["e"]["original_publisher"] or r["e"]["publisher"] or ""), nw(fts(r["e"]["published_at"])), esc(d.dup_text(r["e"])),
              chip(*r["ai"]), _reaction_cell(d, r["e"])) for r in rows[:200]]
    cols = [("", "Headline", False), ("ticker", "Ticker", False), ("", "Event", False), ("", "Importance", False), ("provider", "Provider", False), ("", "Original publisher", False),
            ("published", "Published", False), ("", "Duplicate status", False), ("", "AI decision", False), ("", "Move 60 min after", True)]
    t = data_table(cols, cells, "News feed (%d of %d)" % (len(rows), len(d.evs)), "No news has been stored yet." if not d.evs else "Nothing matches these filters.", k, desc,
                   dict({a: b for a, b in q.items() if b}, view="feed"))
    return chart_card("News feed", form + t + '<p class="small">Showing up to 200 rows. "Move 60 min after" is an observed price change after publication, not proof the news caused it.</p>')


def pipeline_view(d: Data) -> str:
    ev, cl = d.evs, d.cls
    intake = sum(1 for e in ev if e["status"] == "rejected" and e["reject_reason"] in ud.INTAKE_REASONS)
    mapped = [e for e in ev if e["status"] == "accepted"]
    rej_map = Counter((e["reject_reason"] or "unmapped") for e in ev if e["status"] == "rejected" and e["reject_reason"] not in ud.INTAKE_REASONS)
    stories = {e["cluster_id"] for e in mapped if e["cluster_id"]}
    sg = d.sigs
    llm_bad = [s for s in sg if (s["reject_reason"] or "").startswith("llm_invalid_output")]
    scored = [s for s in sg if s["score"] not in (None, "")]
    passed = [s for s in scored if s["decision"] != "rejected"]

    def st(label: str, n_in: int, n_pass: int, n_rej: int, reasons: Any = None, hint: str = "", wait: int = 0) -> Dict[str, Any]:
        return {"label": label, "hint": hint, "n_in": n_in, "n_pass": n_pass, "n_rej": n_rej, "n_wait": wait, "reasons": dict(reasons or {})}
    stages = [st("Received (stored)", len(ev), len(ev), 0, hint="Every item a source returned and the system stored"),
              st("Normalised", len(ev), len(ev) - intake, intake, Counter(e["reject_reason"] for e in ev if e["status"] == "rejected" and e["reject_reason"] in ud.INTAKE_REASONS),
                 "Valid timestamp, https link and content"),
              st("Deduplicated", len(mapped), len(stories), 0, hint="Same story grouped into one cluster (%d stories from %d articles)" % (len(stories), len(mapped))),
              st("Ticker mapped", len(ev) - intake, len(mapped), len(ev) - intake - len(mapped), rej_map, "Exactly one tradable company; ambiguity is rejected"),
              st("Classified", len(mapped), len([e for e in mapped if e["id"] in cl]), 0, hint="Rule-based event category and importance", wait=len([e for e in mapped if e["id"] not in cl])),
              st("Evidence checked", len(sg), len(sg) - len(llm_bad), len(llm_bad), Counter(s["reject_reason"] for s in llm_bad), "AI quote must appear word for word in the source"),
              st("Scored", len(sg) - len(llm_bad), len(scored), len(sg) - len(llm_bad) - len(scored), hint="Deterministic score; direction filters apply first"),
              st("Accepted for review", len(scored), len(passed), len(scored) - len(passed), Counter((s["reject_reason"] or "below_threshold").split(":")[0] for s in scored if s["decision"] == "rejected"),
                 "Score at or above the 0.70 threshold (never lowered)")]
    flow = funnel_chart(stages)
    runs = d.intel.runs()
    health = []
    for p in provider_rows(d):
        if p["last"] is None and p["id"] in BASE_SOURCES:
            continue
        health.append((esc(p["name"]), _state_chip(p), esc(p["events"]), esc(p["errors"]) if p["errors"] is not None else MUTE,
                       esc("%d ms" % p["latency"]) if p["latency"] is not None else MUTE))
    ht = data_table([("", "Provider", False), ("", "State", False), ("", "Articles", True), ("", "Failed or limited runs", True), ("", "Avg latency", True)], health,
                    "Provider ingestion health", "No provider has run yet. Providers stay off until their flag and key are set.")
    return chart_card("News processing pipeline", flow, "Real counts at each stage; a stage with nothing in it shows 0, not a guess.") + '<div class="mt">%s</div>' % chart_card(
        "Provider-level ingestion health", ht, "%d provider run(s) recorded." % len(runs))


# ---------------------------------------------------------------------------------------------
def page_centre(x: Any, q: Dict[str, str]) -> str:
    d = Data(x)
    view = q.get("view", "overview")
    view = view if view in dict(VIEWS) else "overview"
    body = {"overview": lambda: overview_view(d), "feed": lambda: feed_view(d, q), "pipeline": lambda: pipeline_view(d), "providers": lambda: providers_view(d)}[view]()
    return (page_head("News Intelligence Centre", "What the system read, how it was classified, what it did to the price, and what the AI made of it.") + _nav(view) +
            alert("info", "Reading news is not a trade signal.", "Positive wording does not mean a stock will rise. Price moves shown are observed after publication, not proven to be caused by it.") +
            '<div class="mt">%s</div>' % body)


def page_event(x: Any, eid: int) -> Optional[str]:
    d = Data(x)
    e = d.by_id.get(eid)
    if e is None:
        return None
    m, c, r, s = d.meta.get(eid) or {}, d.cls.get(eid), d.rx.get(eid), d.sig_by_event.get(eid)
    related_syms = ", ".join(json.loads(m["related_tickers"])) if m.get("related_tickers") else ""
    cl = d.clusters.get(e["cluster_id"]) if e["cluster_id"] else None
    same = [o for o in d.evs if cl and o["cluster_id"] == e["cluster_id"] and o["id"] != eid]
    src = ('<div class="src-box"><h3>Source evidence (as received)</h3><dl class="kv"><dt>Headline</dt><dd>%s</dd><dt>Provider</dt><dd>%s</dd><dt>Original publisher</dt><dd>%s</dd>'
           '<dt>Published (shown in ET; stored in UTC)</dt><dd>%s</dd><dt>Ingested (shown in ET)</dt><dd>%s</dd><dt>Original link</dt><dd>%s</dd><dt>Ticker</dt><dd>%s</dd><dt>Other tickers named by provider</dt><dd>%s</dd>'
           '<dt>Language</dt><dd>%s</dd><dt>Provider summary</dt><dd>%s</dd><dt>Provider sentiment</dt><dd>%s</dd><dt>Data quality</dt><dd>%s</dd><dt>Duplicate status</dt><dd>%s</dd></dl></div>') % (
        esc(e["title"]), esc(e["source_id"]), esc(e["original_publisher"] or e["publisher"] or "not stated"), nw(fts(e["published_at"])), nw(fts(e["first_seen_at"])),
        safe_link(e["original_url"]) if e["original_url"] else MUTE, _tick(e["symbol"]), esc(related_syms) or MUTE, esc(m.get("language") or "not stated"),
        esc(m["summary"]) if m.get("summary") else MUTE, ("%s <span class=\"small\">(supplied by the provider, not by this system)</span>" % esc(m["provider_sentiment"])) if m.get("provider_sentiment") else "None supplied",
        chip("ok", "accepted") if e["status"] == "accepted" else chip("bad", "rejected: %s" % (e["reject_reason"] or "")) + (" " + chip("warn", "possible prompt-injection wording") if e["injection_flag"] else ""),
        esc(d.dup_text(e)) + (" (syndicated copy)" if e["syndicated"] else ""))
    if c:
        matched = json.loads(c["matched"]) if c["matched"] else []
        status = next((mm for mm in matched if mm in ("confirmed_by_issuer", "unverified")), "unverified")
        phrases = [mm for mm in matched if mm not in ("confirmed_by_issuer", "unverified")]
        cbox = ('<div class="src-box"><h3>Classification (rule-based, no AI)</h3><dl class="kv"><dt>Event category</dt><dd>%s</dd><dt>Importance</dt><dd>%s</dd><dt>Scope</dt><dd>%s</dd>'
                '<dt>Confirmation</dt><dd>%s</dd><dt>Matched wording</dt><dd>%s</dd><dt>Rules version</dt><dd>%s</dd></dl><p class="small">A category describes what the text says happened. It is not a forecast, '
                'and a positive-sounding event is not a trading opportunity.</p></div>') % (
            esc(_cat(c)), _imp_chip(c), "Market-wide" if c["scope"] == "market_wide" else "Company-specific",
            "Stated by the issuer in a primary source" if status == "confirmed_by_issuer" else "Unverified: not a primary source, or hedged wording", esc(", ".join(phrases)) or MUTE, esc(c["version"]))
    else:
        cbox = '<div class="src-box"><h3>Classification</h3>%s</div>' % empty_state("Not classified yet", "Items are classified after intake; rejected items are not.")
    if s:
        ev_rows = d.intel.evidence(s["id"])
        trail = "".join('<li>%s &middot; <a href="/news/event/%d">%s</a></li>' % (esc(rw["role"]), rw["event_id"], esc((d.by_id.get(rw["event_id"]) or {}).get("title", "item")[:90])) for rw in ev_rows)
        ai = ('<div class="ai-box"><h3>AI-generated interpretation (not source text)</h3><dl class="kv"><dt>What happened</dt><dd>%s</dd><dt>Which company</dt><dd>%s</dd>'
              '<dt>Verbatim evidence from the source</dt><dd>&ldquo;%s&rdquo;</dd><dt>Why it may matter (thesis)</dt><dd>%s</dd><dt>Counter-argument</dt><dd>%s</dd>'
              '<dt>Score / threshold</dt><dd class="num">%s / %s</dd><dt>Outcome</dt><dd>%s</dd></dl><p><strong>Evidence trail</strong></p><ul class="small">%s</ul>'
              '<p><a href="/decisions/%d">Open the full decision record</a></p></div>') % (
            esc(s["claim"] or "n/a"), _tick(s["symbol"]), esc(s["evidence_excerpt"] or "n/a"), esc(s["thesis"] or "n/a"), esc(s["counter_thesis"] or "n/a"), esc(s["score"] or "not scored"),
            esc(s["threshold"] or "0.70"), esc(s["reject_reason"] or s["decision"] or "n/a"), trail or "<li>No trail recorded (decision predates tracing).</li>", s["id"])
    else:
        ai = '<div class="ai-box"><h3>AI-generated interpretation</h3>%s</div>' % empty_state("No AI analysis exists for this item", "It was rejected at intake or has not been evaluated yet.")
    if r and r["status"] == "ok":
        rx = ('<dl class="kv"><dt>Price at publication</dt><dd>%s</dd><dt>Move in the hour before</dt><dd>%s</dd><dt>Move 15 min after</dt><dd>%s</dd><dt>Move 60 min after</dt><dd>%s</dd>'
              '<dt>Benchmark (SPY) 60 min</dt><dd>%s</dd><dt>Stock minus benchmark</dt><dd>%s</dd><dt>Volume after vs before (IEX only)</dt><dd>%s</dd><dt>First move of 0.5%% or more</dt><dd>%s</dd>'
              '<dt>Pattern</dt><dd>%s</dd></dl>') % (
            esc(money(D(r["ref_price"]))) if r["ref_price"] else MUTE, _pct_cell(r["pre_pct"]), _pct_cell(r["after_15m_pct"]), _pct_cell(r["after_60m_pct"]), _pct_cell(r["bench_after_60m_pct"]),
            _pct_cell(r["excess_60m_pct"]), esc("%sx" % r["volume_ratio"]) if r["volume_ratio"] else MUTE, ("%d min after publication" % r["reaction_min"]) if r["reaction_min"] is not None else "No such move",
            esc({"moved_before_news": "Moved before the news (may already have been priced in)", "moved_after_news": "Moved after the news", "no_notable_move": "No notable move"}.get(r["pattern"] or "", "n/a")))
        if s and s["direction"] in ("positive", "negative") and r["after_60m_pct"] not in (None, ""):
            up = D(r["after_60m_pct"]) > 0
            rx += '<p class="small">Compared with the AI\'s stated direction (%s), the 60-minute move was %s it. This is an observation only.</p>' % (
                esc(s["direction"]), "consistent with" if (up and s["direction"] == "positive") or (not up and s["direction"] == "negative") else "against")
    elif r and r["status"] == "pending":
        rx = empty_state("Pending", "The hour after publication is not complete yet, so no move is shown.")
    elif r:
        rx = empty_state("Insufficient data", r["note"] or "No usable price bars around the publication time.")
    else:
        rx = empty_state("Not measured", "No price reaction has been computed for this item (no ticker, rejected at intake, or the reaction job has not reached it).")
    price = chart_card("Price movement around the event", rx + '<p class="small">Observed association in time only. Other news, the wider market and ordinary noise also move prices; this does not show the article caused the move.</p>')
    rel = sorted([o for o in d.evs if o["symbol"] and o["symbol"] == e["symbol"] and o["id"] != eid], key=lambda o: o["published_at"], reverse=True)[:6]
    related = chart_card("Related news for this ticker", _item_list(d, same + [o for o in rel if o not in same][:5], "No other items for this ticker."))
    return (page_head("News event #%d" % eid, "", '<a class="btn ghost" href="/news?view=feed">&larr; News feed</a>') + '<div class="grid g-2">%s%s</div>' % (src, cbox) +
            '<div class="mt">%s</div>' % ai + '<div class="grid g-2 mt">%s%s</div>' % (price, related))


def page_ticker(x: Any, sym: str) -> Optional[str]:
    d = Data(x)
    sym = sym.upper()
    evs = sorted([e for e in d.evs if e["symbol"] == sym], key=lambda e: e["published_at"], reverse=True)
    sigs = [s for s in d.sigs if s["symbol"] == sym]
    if not evs and not sigs:
        return None
    wl = {w["symbol"]: w for w in ud.watchlist(x.store, x.port, x.rows, x.now)}.get(sym)
    company = (wl or {}).get("company") or next((ud._company(d.repo, s) for s in sigs if ud._company(d.repo, s)), None) or "Company name not recorded"
    ph = ud.price_history(x.rows, sym)
    if wl and wl["price"] is not None:
        chg = ('<span class="%s">%s</span>' % (cls_for(wl["chg_pct"]), esc(pct(wl["chg_pct"]))) if wl.get("chg_pct") is not None else MUTE)
        head = '<dl class="kv"><dt>Latest price</dt><dd>%s <span class="small">(from the portfolio snapshot, held position)</span></dd><dt>Change since first reading today</dt><dd>%s</dd><dt>Volume</dt><dd>%s</dd></dl>' % (
            esc(money(wl["price"])), chg, MUTE)
    else:
        head = empty_state("No live price stored", "The system stores prices only for held positions. Price moves around individual news items are shown on each event page when they could be measured.")
    chart = line_chart(ph, None, "%s price" % sym, D(1), "", money) if ph else empty_state("No price history for this ticker", "Only held positions are snapshotted; nothing is estimated.")
    tl = _item_list(d, evs[:20], "No news.")
    ass = data_table([("", "When", False), ("", "Claim", False), ("", "Score", True), ("", "Outcome", False)],
                     [(nw(fts(s["created_at"])), '<a href="/decisions/%d">%s</a>' % (s["id"], esc((s["claim"] or "n/a")[:80])), esc(s["score"] or "–"), esc(s["reject_reason"] or s["decision"] or "")) for s in sigs[:20]],
                     "AI assessments", "The AI has not assessed any item for this ticker.")
    rr = [(nw(fts(d.by_id[i]["published_at"])), '<a href="/news/event/%d">%s</a>' % (i, esc(d.by_id[i]["title"][:70])), _pct_cell(r["after_60m_pct"]), _pct_cell(r["excess_60m_pct"]))
          for i, r in d.rx.items() if i in d.by_id and d.by_id[i]["symbol"] == sym and r["status"] == "ok"]
    mv = data_table([("", "Published", False), ("", "Headline", False), ("", "60 min after", True), ("", "vs benchmark", True)], rr, "Observed moves after each news item", "No price reaction has been measured for this ticker yet.")
    return (page_head("%s news" % sym, company, '<a class="btn ghost" href="/news">&larr; News Intelligence</a>') + '<div class="grid g-2">%s%s</div>' % (
        chart_card("Price", head + chart), chart_card("Observed moves after news", mv, "Observed association, not proof of cause.")) +
        '<div class="grid g-2 mt">%s%s</div>' % (chart_card("News timeline", tl), chart_card("AI assessments", ass)))
