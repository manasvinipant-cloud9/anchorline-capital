"""Presentation kit for the dashboards: design tokens, page shell, components and server-rendered SVG charts.

Nothing here touches the database or business rules; it only turns already-computed values into HTML.
No scripts are used (the dashboards ship a strict CSP with no script source), so every interaction is a link,
a `<details>` panel or a GET form. Every chart is inline SVG with a title, a description, hover tooltips
(`<title>` children) and a table alternative.
"""
from __future__ import annotations

import html
import math
import urllib.parse
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from . import calendar_xnys as cal

D = Decimal


# ---------------------------------------------------------------------------------------------
# formatting (single source of truth; dashboard.py imports these)
# ---------------------------------------------------------------------------------------------
def esc(x: Any) -> str:
    return html.escape("" if x is None else str(x), quote=True)


def money(v: Optional[Decimal]) -> str:
    return "n/a" if v is None else ("-" if v < 0 else "") + "${:,.2f}".format(abs(v))


def smoney(v: Optional[Decimal]) -> str:
    return "n/a" if v is None else ("+" if v > 0 else "") + money(v)


def pct(v: Optional[Decimal]) -> str:
    return "n/a" if v is None else "{:+.2f}%".format(v)


def pct_plain(v: Optional[Decimal], places: int = 1) -> str:
    return "n/a" if v is None else ("{:.%df}%%" % places).format(v)


def qty(q: Decimal) -> str:
    return str(int(q)) if q == q.to_integral_value() else format(q.normalize(), "f")


def fts(s: Optional[str]) -> str:
    if not s:
        return ""
    return datetime.fromisoformat(s).astimezone(cal.NY).strftime("%a %d %b %H:%M ET")


def fts_ist(s: Optional[str]) -> str:
    if not s:
        return ""
    return cal.to_ist(datetime.fromisoformat(s)).strftime("%a %d %b %H:%M IST")


def safe_link(url: str, label: Optional[str] = None) -> str:
    u = esc(url)
    if url.lower().startswith("https://"):
        return '<a href="%s" rel="noopener noreferrer nofollow" target="_blank">%s</a>' % (u, esc(label) if label else u)
    return u + " (not a verified https link)"


def dn(v: Decimal) -> str:
    """Plain decimal text (Decimal('10').normalize() would print 1E+1)."""
    return format(v.normalize(), "f")


def nw(text: Any) -> str:
    return '<span style="white-space:nowrap">%s</span>' % esc(text)


def cls_for(v: Optional[Decimal]) -> str:
    return "" if v is None or v == 0 else ("pos" if v > 0 else "neg")


def ago(seconds: Optional[float]) -> str:
    if seconds is None:
        return "never"
    s = int(max(seconds, 0))
    if s < 90:
        return "%ds ago" % s
    if s < 5400:
        return "%d min ago" % (s // 60)
    if s < 172800:
        return "%.1f h ago" % (s / 3600)
    return "%d days ago" % (s // 86400)


# ---------------------------------------------------------------------------------------------
# design tokens + stylesheet
# ---------------------------------------------------------------------------------------------
CSS = """
:root{
--bg:#f6f5f2;--surface:#fff;--surface-2:#f1f0ec;--ink:#0f1b2d;--ink-2:#46505f;--ink-3:#5d6675;--line:#dedbd3;--line-2:#ebe8e1;
--blue:#1b4fb0;--blue-bg:#e8effb;--pos:#17653d;--pos-bg:#e4f3ea;--neg:#a52a22;--neg-bg:#fbe9e7;--warn:#80500a;--warn-bg:#fdf0d5;
--neutral-bg:#ecebe7;--focus:#e08a00;
--c1:#1b4fb0;--c2:#2d8f6b;--c3:#c98a12;--c4:#7a5aa6;--c5:#4a8fb5;--c6:#a8563f;--c7:#6b7a8c;
--r:10px;--r-sm:6px;--sp1:4px;--sp2:8px;--sp3:12px;--sp4:16px;--sp5:24px;--sp6:32px;--side:236px;
--font:"Inter","SF Pro Text",system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;--mono:ui-monospace,"SF Mono",Menlo,Consolas,monospace}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 var(--font);font-feature-settings:"tnum" 1,"lnum" 1}
.num,.v,td.n,th.n{font-variant-numeric:tabular-nums lining-nums}
a{color:var(--blue);text-underline-offset:2px}a:hover{text-decoration-thickness:2px}
:focus-visible{outline:3px solid var(--focus);outline-offset:2px;border-radius:3px}
.skip{position:absolute;left:-999px;top:8px;background:var(--ink);color:#fff;padding:8px 12px;border-radius:6px;z-index:50}.skip:focus{left:8px}
h1{font-size:1.45rem;line-height:1.25;margin:0;letter-spacing:-.01em}h2{font-size:1.05rem;margin:0;letter-spacing:-.005em}h3{font-size:.95rem;margin:0}
.shell{display:grid;grid-template-columns:var(--side) minmax(0,1fr);min-height:100vh}
.side{background:#0f1b2d;color:#dfe5ee;padding:var(--sp4) var(--sp3);position:sticky;top:0;height:100vh;overflow:auto}
.brand{display:flex;align-items:center;gap:10px;padding:var(--sp2) var(--sp2) var(--sp4);color:#fff;text-decoration:none;font-weight:650;letter-spacing:.01em}
.brand .mark{width:30px;height:30px;border-radius:8px;background:#1b4fb0;display:grid;place-items:center;font-size:15px}
.brand small{display:block;font-weight:500;color:#aab6c7;font-size:.72rem;letter-spacing:.04em;text-transform:uppercase}
.side nav a{display:flex;align-items:center;gap:10px;color:#dfe5ee;text-decoration:none;padding:10px 12px;border-radius:8px;margin-bottom:2px;min-height:44px;font-weight:500}
.side nav a:hover{background:#1a2a44}.side nav a[aria-current=page]{background:#1b4fb0;color:#fff}
.side .nav-label{font-size:.7rem;text-transform:uppercase;letter-spacing:.08em;color:#8fa0b8;padding:var(--sp3) 12px 6px}
.side .who{margin-top:var(--sp5);padding:var(--sp3);border:1px solid #28395a;border-radius:8px;font-size:.85rem;color:#c3cddb}
.side .who strong{color:#fff;display:block}
.side button{margin-top:10px;width:100%;background:transparent;color:#fff;border:1px solid #4b5f82;border-radius:8px;padding:10px;min-height:44px;font:inherit;cursor:pointer}
.side button:hover{background:#1a2a44}
.main{min-width:0}
.topbar{display:flex;flex-wrap:wrap;gap:var(--sp2) var(--sp4);align-items:center;justify-content:space-between;padding:var(--sp3) var(--sp5);background:var(--surface);border-bottom:1px solid var(--line);position:sticky;top:0;z-index:20}
.topbar .chips{display:flex;flex-wrap:wrap;gap:var(--sp2);align-items:center}
.topbar .clock{font-size:.85rem;color:var(--ink-2)}
.content{padding:var(--sp5);max-width:1320px;margin:0 auto}
.pagehead{display:flex;flex-wrap:wrap;gap:var(--sp2) var(--sp4);justify-content:space-between;align-items:flex-end;margin-bottom:var(--sp4)}
.pagehead p{margin:4px 0 0;color:var(--ink-2);max-width:70ch}
.mobnav{display:none}
.grid{display:grid;gap:var(--sp3)}
.g-kpi{grid-template-columns:repeat(auto-fit,minmax(228px,1fr))}
.g-2{grid-template-columns:repeat(auto-fit,minmax(min(100%,420px),1fr))}
.g-3{grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr))}
.g-main{grid-template-columns:minmax(0,2fr) minmax(0,1fr)}
.stack>*+*{margin-top:var(--sp3)}
.card{background:var(--surface);border:1px solid var(--line);border-radius:var(--r);padding:var(--sp4);min-width:0}
.card>header{display:flex;flex-wrap:wrap;justify-content:space-between;gap:var(--sp2);align-items:baseline;margin-bottom:var(--sp3)}
.card>header p,.sub{margin:2px 0 0;color:var(--ink-3);font-size:.82rem}
.metric .k{color:var(--ink-3);font-size:.78rem;text-transform:uppercase;letter-spacing:.05em;font-weight:600}
.metric .v{font-size:clamp(1.2rem,1.1rem + .6vw,1.55rem);font-weight:650;letter-spacing:-.01em;margin-top:2px;white-space:nowrap}
.metric .d{font-size:.8rem;color:var(--ink-3);margin-top:2px}
.pos{color:var(--pos)}.neg{color:var(--neg)}.mute{color:var(--ink-3)}.small{font-size:.82rem;color:var(--ink-3)}
.chip{max-width:100%;display:inline-flex;align-items:center;gap:6px;padding:3px 10px;border-radius:999px;font-size:.78rem;font-weight:600;border:1px solid transparent;white-space:nowrap}
.chip::before{content:"";width:8px;height:8px;border-radius:50%;background:currentColor;flex:none}
.chip.ok{background:var(--pos-bg);color:var(--pos)}.chip.warn{background:var(--warn-bg);color:var(--warn)}
.chip.bad{background:var(--neg-bg);color:var(--neg)}.chip.info{background:var(--blue-bg);color:var(--blue)}
.chip.idle{background:var(--neutral-bg);color:var(--ink-2)}
.chip.warn::before{border-radius:2px;transform:rotate(45deg)}.chip.bad::before{border-radius:0;clip-path:polygon(50% 0,100% 100%,0 100%)}
.chip.idle::before{background:transparent;border:2px solid currentColor}
.alert{display:flex;gap:var(--sp3);padding:var(--sp3) var(--sp4);border-radius:var(--r);border:1px solid;margin-bottom:var(--sp3)}
.alert strong{display:block}.alert.warn{background:var(--warn-bg);border-color:#e6c27a;color:#5e3a05}
.alert.bad{background:var(--neg-bg);border-color:#e4aaa5;color:#7d1f19}.alert.info{background:var(--blue-bg);border-color:#b7caef;color:#163f8f}
.alert .ic{font-weight:800;flex:none;width:22px;height:22px;border-radius:50%;background:currentColor;display:grid;place-items:center}
.alert .ic span{color:#fff;font-size:.8rem}
.attn{list-style:none;margin:0;padding:0}.attn li{display:flex;gap:var(--sp3);padding:10px 0;border-top:1px solid var(--line-2);align-items:flex-start}
.attn li:first-child{border-top:0}.attn .t{flex:1}
.empty{border:1px dashed var(--line);border-radius:var(--r);padding:var(--sp4);color:var(--ink-2);background:var(--surface-2);font-size:.92rem}
.empty strong{display:block;color:var(--ink)}
.wrap{overflow-x:auto;-webkit-overflow-scrolling:touch}
table{border-collapse:collapse;width:100%;font-size:.9rem}
caption{text-align:left;color:var(--ink-3);font-size:.8rem;padding-bottom:6px;caption-side:top}
th,td{padding:9px 10px;border-bottom:1px solid var(--line-2);text-align:left;vertical-align:top}
th{font-size:.74rem;text-transform:uppercase;letter-spacing:.05em;color:var(--ink-3);font-weight:650;background:var(--surface-2);white-space:nowrap;position:sticky;top:0}
th a{color:inherit;text-decoration:none}th a:hover{text-decoration:underline}th[aria-sort] a::after{content:" \\2195";opacity:.5}th[aria-sort=ascending] a::after{content:" \\25B2";opacity:1}th[aria-sort=descending] a::after{content:" \\25BC";opacity:1}
td.n,th.n{text-align:right}tbody tr:hover{background:#faf9f6}
.tag{display:inline-block;background:var(--neutral-bg);border-radius:4px;padding:1px 7px;font-size:.78rem;color:var(--ink-2)}
.ticker{font-weight:700;font-family:var(--mono);letter-spacing:.02em}
.src-box{border-left:4px solid var(--ink-3);background:var(--surface-2);padding:var(--sp3);border-radius:0 var(--r-sm) var(--r-sm) 0}
.ai-box{border-left:4px solid var(--c4);background:#f3effa;padding:var(--sp3);border-radius:0 var(--r-sm) var(--r-sm) 0}
.src-box h3,.ai-box h3{font-size:.74rem;text-transform:uppercase;letter-spacing:.06em;color:var(--ink-3);margin-bottom:6px}
dl.kv{display:grid;grid-template-columns:minmax(120px,max-content) 1fr;gap:6px 16px;margin:0}dl.kv dt{color:var(--ink-3);font-size:.85rem}dl.kv dd{margin:0;overflow-wrap:anywhere}
.filters{display:flex;flex-wrap:wrap;gap:var(--sp2) var(--sp3);align-items:end;margin-bottom:var(--sp3)}
.filters label{display:flex;flex-direction:column;font-size:.76rem;color:var(--ink-3);gap:3px;font-weight:600;text-transform:uppercase;letter-spacing:.04em}
input,select,button.btn{font:inherit;font-size:.92rem;padding:8px 10px;border:1px solid #8b93a1;border-radius:var(--r-sm);background:#fff;color:var(--ink);min-height:40px}
button.btn,.btn{background:var(--blue);color:#fff;border-color:var(--blue);cursor:pointer;text-decoration:none;display:inline-flex;align-items:center;font-weight:600}
a.btn.ghost,.btn.ghost{background:#fff;color:var(--blue)}
details{margin-top:var(--sp2)}summary{cursor:pointer;color:var(--blue);font-weight:600;min-height:32px;padding:4px 0}
.meter{margin:10px 0}.meter .row{display:flex;justify-content:space-between;gap:8px;font-size:.88rem}
.meter .bar{height:10px;background:var(--neutral-bg);border-radius:6px;position:relative;margin-top:5px;overflow:hidden}
.meter .fill{height:100%;border-radius:6px}.meter .lim{position:absolute;top:-2px;bottom:-2px;width:2px;background:var(--ink)}
.fill.ok{background:var(--c2)}.fill.warn{background:#d19a1a}.fill.bad{background:#c0392b}.fill.info{background:var(--c1)}
.legend{display:flex;flex-wrap:wrap;gap:6px 14px;font-size:.82rem;color:var(--ink-2);margin-top:8px;list-style:none;padding:0}
.legend li{display:flex;align-items:center;gap:6px}.sw{width:12px;height:12px;border-radius:3px;display:inline-block;flex:none}
svg.chart{width:100%;height:auto;display:block}svg text{font-family:var(--font)}
.tl{display:grid;gap:8px}.tl .row{display:grid;grid-template-columns:90px 1fr;gap:10px;align-items:center;font-size:.85rem}
.footer{color:var(--ink-3);font-size:.78rem;padding:var(--sp5);border-top:1px solid var(--line);margin-top:var(--sp5)}
.pipeline{display:grid;gap:6px}.pipeline .st{display:grid;grid-template-columns:28px minmax(130px,200px) 1fr;gap:10px;align-items:center;font-size:.88rem}
.pipeline .st .no{width:24px;height:24px;border-radius:50%;background:var(--neutral-bg);display:grid;place-items:center;font-size:.75rem;font-weight:700;color:var(--ink-2)}
.pipeline .bars{position:relative;height:24px;background:var(--surface-2);border-radius:5px;overflow:hidden;display:flex}
.pipeline .bars i{display:block;height:100%}.pipeline .nums{font-size:.78rem;color:var(--ink-3);margin:2px 0 4px 38px}
.status-pill{font-size:.76rem}
@media (max-width:980px){
.shell{display:block}.side{display:none}
.mobnav{display:block;background:#0f1b2d;position:sticky;top:0;z-index:30}
.mobnav .brandrow{display:flex;justify-content:space-between;align-items:center;padding:10px 14px;color:#fff}
.mobnav .brandrow a{color:#fff;text-decoration:none;font-weight:650}
.mobnav ul{display:flex;gap:6px;list-style:none;margin:0;padding:0 10px 10px;overflow-x:auto;-webkit-overflow-scrolling:touch}
.mobnav li a{display:block;white-space:nowrap;color:#dfe5ee;text-decoration:none;padding:10px 14px;border-radius:999px;border:1px solid #33466a;min-height:44px;line-height:24px}
.mobnav li a[aria-current=page]{background:#1b4fb0;border-color:#1b4fb0;color:#fff}
.mobnav button{background:transparent;color:#fff;border:1px solid #4b5f82;border-radius:8px;padding:8px 12px;font:inherit;min-height:40px}
.topbar{position:static;padding:var(--sp3) var(--sp4)}.content{padding:var(--sp4)}
.g-main{grid-template-columns:minmax(0,1fr)}}
@media (max-width:560px){h1{font-size:1.25rem}.metric .v{font-size:1.2rem}.card{padding:var(--sp3)}.content{padding:var(--sp3)}
.pipeline .st{grid-template-columns:24px 1fr}.pipeline .st .bars{grid-column:1 / -1}dl.kv{grid-template-columns:1fr}
.g-kpi{grid-template-columns:repeat(2,minmax(0,1fr))}th,td{padding:8px 7px}}
@media (prefers-reduced-motion:no-preference){.meter .fill,.pipeline .bars i{transition:width .3s ease}}
@media print{.side,.mobnav,.topbar{display:none}.shell{display:block}}
"""

PAL = ["var(--c1)", "var(--c2)", "var(--c3)", "var(--c4)", "var(--c5)", "var(--c6)", "var(--c7)"]
PAL_HEX = ["#1b4fb0", "#2d8f6b", "#c98a12", "#7a5aa6", "#4a8fb5", "#a8563f", "#6b7a8c"]


# ---------------------------------------------------------------------------------------------
# status vocabulary (never colour alone: every chip carries a word and a distinct shape)
# ---------------------------------------------------------------------------------------------
STATUS = {
    "operational": ("ok", "Operational"), "degraded": ("warn", "Degraded"), "stale": ("warn", "Stale"),
    "failed": ("bad", "Failed"), "pending": ("info", "Pending"), "unknown": ("idle", "Unknown"),
}


def chip(kind: str, text: str) -> str:
    return '<span class="chip %s">%s</span>' % (esc(kind), esc(text))


def status_badge(state: str, text: Optional[str] = None) -> str:
    k, label = STATUS.get(state, STATUS["unknown"])
    return chip(k, text or label)


DECISION_BADGE = {
    "rejected": ("bad", "Rejected"), "awaiting": ("info", "Awaiting review / market data"), "passed": ("info", "Passed analysis"),
    "blocked": ("warn", "Blocked by risk"), "eligible": ("info", "Eligible for execution"),
    "submitted": ("info", "Order submitted"), "filled": ("ok", "Filled"), "expired": ("idle", "Expired"),
    "skipped": ("idle", "Skipped"),
}


def decision_badge(code: str) -> str:
    k, label = DECISION_BADGE.get(code, ("idle", code))
    return chip(k, label)


# ---------------------------------------------------------------------------------------------
# components
# ---------------------------------------------------------------------------------------------
def metric_card(label: str, value: str, detail: str = "", cls: str = "") -> str:
    d = '<div class="d">%s</div>' % detail if detail else ""
    return '<div class="card metric"><div class="k">%s</div><div class="v num %s">%s</div>%s</div>' % (esc(label), cls, value, d)


def chart_card(title: str, body: str, subtitle: str = "", extra: str = "") -> str:
    sub = "<p>%s</p>" % esc(subtitle) if subtitle else ""
    return '<section class="card" aria-label="%s"><header><div><h2>%s</h2>%s</div>%s</header>%s</section>' % (
        esc(title), esc(title), sub, extra, body)


def empty_state(title: str, why: str) -> str:
    return '<div class="empty" role="status"><strong>%s</strong>%s</div>' % (esc(title), esc(why))


def error_state(title: str, why: str) -> str:
    return '<div class="alert bad" role="alert"><span class="ic" aria-hidden="true"><span>!</span></span><div><strong>%s</strong>%s</div></div>' % (esc(title), esc(why))


def alert(kind: str, title: str, text: str, role: str = "") -> str:
    r = ' role="%s"' % role if role else ""
    sym = {"warn": "!", "bad": "!", "info": "i"}.get(kind, "i")
    return '<div class="alert %s"%s><span class="ic" aria-hidden="true"><span>%s</span></span><div><strong>%s</strong>%s</div></div>' % (
        kind, r, sym, esc(title), esc(text))


def freshness_indicator(age_s: Optional[float], label: str, ok_s: int = 600, stale_s: int = 900) -> str:
    if age_s is None:
        return status_badge("unknown", "%s: no data" % label)
    state = "operational" if age_s <= ok_s else "stale"
    return status_badge(state, "%s: %s" % (label, ago(age_s)))


def data_table(columns: Sequence[Tuple[str, str, bool]], rows: Sequence[Sequence[str]], caption: str = "",
               empty: str = "Nothing to show yet.", sort: Optional[str] = None, desc: bool = False,
               qs: Optional[Dict[str, str]] = None, sort_param: str = "sort") -> str:
    """columns: (sort_key or "", label, numeric). Cells are already-escaped HTML.
    Sortable headers are plain links that keep the other filters (no script)."""
    if not rows:
        return '<div class="empty" role="status">%s</div>' % esc(empty)
    base = {k: v for k, v in (qs or {}).items() if k != sort_param and v}
    head = []
    for key, label, numeric in columns:
        cls = ' class="n"' if numeric else ""
        if key:
            nxt = ("-" + key) if (sort == key and not desc) else key
            aria = ' aria-sort="%s"' % ("descending" if desc else "ascending") if sort == key else ""
            href = "?" + urllib.parse.urlencode(dict(base, **{sort_param: nxt}))
            head.append('<th scope="col"%s%s><a href="%s">%s</a></th>' % (cls, aria, esc(href), esc(label)))
        else:
            head.append('<th scope="col"%s>%s</th>' % (cls, esc(label)))
    body = []
    for r in rows:
        cells = "".join("<td%s>%s</td>" % (' class="n"' if columns[i][2] else "", c) for i, c in enumerate(r))
        body.append("<tr>%s</tr>" % cells)
    cap = "<caption>%s</caption>" % esc(caption) if caption else ""
    return '<div class="wrap" tabindex="0" role="region" aria-label="%s"><table>%s<thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>' % (
        esc(caption or "Data table"), cap, "".join(head), "".join(body))


def sort_items(items: List[Any], keys: Dict[str, Any], sort: Optional[str], default: str) -> Tuple[List[Any], str, bool]:
    """Sort by a whitelisted key; unknown keys fall back to the default. None values always sort last."""
    s = sort or default
    desc = s.startswith("-")
    k = s.lstrip("-")
    if k not in keys:
        k, desc = default.lstrip("-"), default.startswith("-")
    fn = keys[k]
    have = [i for i in items if fn(i) is not None]
    none = [i for i in items if fn(i) is None]
    have.sort(key=fn, reverse=desc)
    return have + none, k, desc


def meter(label: str, value: Optional[Decimal], limit: Decimal, unit: str = "%", higher_is_worse: bool = True,
          note: str = "", scale_max: Optional[Decimal] = None) -> str:
    """Utilisation bar: `value` against `limit`. Unknown stays unknown."""
    if value is None:
        return '<div class="meter"><div class="row"><span>%s</span><strong>unknown</strong></div><div class="bar" aria-hidden="true"></div><div class="small">%s</div></div>' % (esc(label), esc(note or "No data yet."))
    top = scale_max or max(limit * D("1.25"), value * D("1.05"), D(1))
    w = float(min(value / top, D(1)) * 100)
    lim = float(min(limit / top, D(1)) * 100)
    use = value / limit if limit else D(0)
    kind = "ok" if use < D("0.7") else ("warn" if use < D("1") else "bad")
    if not higher_is_worse:
        kind = "ok" if use >= D("1") else ("warn" if use >= D("0.9") else "bad")
    return ('<div class="meter"><div class="row"><span>%s</span><strong class="num">%s%s of %s%s limit</strong></div>'
            '<div class="bar" role="meter" aria-label="%s" aria-valuemin="0" aria-valuemax="%s" aria-valuenow="%s"><div class="fill %s" style="width:%.1f%%"></div>'
            '<div class="lim" style="left:%.1f%%" title="limit"></div></div><div class="small">%s</div></div>') % (
        esc(label), "{:.2f}".format(value), unit, "{:.2f}".format(limit), unit, esc(label), top, "{:.2f}".format(value), kind, w, lim, esc(note))


def legend(items: Sequence[Tuple[str, str]]) -> str:
    return '<ul class="legend">%s</ul>' % "".join('<li><span class="sw" style="background:%s"></span>%s</li>' % (c, esc(t)) for c, t in items)


# ---------------------------------------------------------------------------------------------
# charts (inline SVG, no script). Each returns a full figure with a table fallback.
# ---------------------------------------------------------------------------------------------
def _table_alt(caption: str, head: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    th = "".join('<th scope="col">%s</th>' % esc(h) for h in head)
    tb = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % esc(c) for c in r) for r in rows)
    return ('<details><summary>Show the chart as a table</summary><div class="wrap"><table><caption>%s</caption>'
            '<thead><tr>%s</tr></thead><tbody>%s</tbody></table></div></details>') % (esc(caption), th, tb)


def line_chart(series: List[Tuple[datetime, Decimal]], base: Optional[Decimal], label: str, scale: Decimal = D(1),
               base_label: str = "start") -> str:
    if len(series) < 2:
        return empty_state("Not enough history to draw a line", "Need at least two readings. %s reading%s so far; none are invented." % (
            len(series), "" if len(series) == 1 else "s"))
    vals = [v * scale for _, v in series]
    b = base * scale if base is not None else None
    lo, hi = min(vals + ([b] if b is not None else [])), max(vals + ([b] if b is not None else []))
    span = (hi - lo) or D(1)
    pad = span * D("0.1")
    lo, hi = lo - pad, hi + pad
    W, H, L, R, T, B = 640, 240, 84, 14, 12, 30
    t0, t1 = series[0][0].timestamp(), series[-1][0].timestamp()
    tspan = (t1 - t0) or 1

    def X(ts: datetime) -> float:
        return L + (ts.timestamp() - t0) / tspan * (W - L - R)

    def Y(v: Decimal) -> float:
        return T + float((hi - v) / (hi - lo)) * (H - T - B)
    pts = " ".join("%.1f,%.1f" % (X(ts), Y(v * scale)) for ts, v in series)
    area = "%.1f,%.1f %s %.1f,%.1f" % (X(series[0][0]), H - B, pts, X(series[-1][0]), H - B)
    summary = "%s from %s to %s over %d readings; lowest %s, highest %s%s. The vertical axis is zoomed to this range and does not start at zero." % (
        label, money(vals[0]), money(vals[-1]), len(vals), money(min(vals)), money(max(vals)),
        "; %s value %s" % (base_label, money(b)) if b is not None else "")
    ticks = "".join('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="#ebe8e1"/><text x="%d" y="%.1f" font-size="11" fill="#5d6675" text-anchor="end">%s</text>' % (
        L, W - R, Y(v), Y(v), L - 8, Y(v) + 4, esc(money(v))) for v in (lo + pad, (lo + hi) / 2, hi - pad))
    baseline = ""
    if b is not None:
        baseline = ('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="#5d6675" stroke-dasharray="5 4"/>'
                    '<text x="%d" y="%.1f" font-size="11" fill="#46505f">%s %s</text>') % (L, W - R, Y(b), Y(b), L + 4, Y(b) - 5, esc(base_label), esc(money(b)))
    step = max(1, len(series) // 40)
    dots = "".join('<circle cx="%.1f" cy="%.1f" r="9" fill="transparent" tabindex="-1"><title>%s: %s</title></circle>' % (
        X(ts), Y(v * scale), esc(fts(ts.isoformat())), esc(money(v * scale))) for ts, v in series[::step])
    last = series[-1]
    endpt = '<circle cx="%.1f" cy="%.1f" r="4" fill="#1b4fb0"/>' % (X(last[0]), Y(last[1] * scale))
    rng = "%s to %s" % (fts(series[0][0].isoformat()), fts(series[-1][0].isoformat()))
    svg = ('<svg class="chart" viewBox="0 0 %d %d" role="img" aria-labelledby="lc-t lc-d"><title id="lc-t">%s over time</title><desc id="lc-d">%s</desc>%s%s'
           '<polygon points="%s" fill="#1b4fb0" opacity=".07"/><polyline points="%s" fill="none" stroke="#1b4fb0" stroke-width="2.5" stroke-linejoin="round"/>%s%s'
           '<text x="%d" y="%d" font-size="11" fill="#5d6675">%s</text><text x="%d" y="%d" font-size="11" fill="#5d6675" text-anchor="end">%s</text></svg>') % (
        W, H, esc(label), esc(summary), ticks, baseline, area, pts, endpt, dots, L, H - 8, esc(fts(series[0][0].isoformat())), W - R, H - 8, esc(fts(series[-1][0].isoformat())))
    rows = [(fts(ts.isoformat()), money(v * scale)) for ts, v in series[:: max(1, len(series) // 30)]]
    return svg + '<p class="small">Range shown: %s. %d readings recorded.</p>' % (esc(rng), len(series)) + _table_alt(summary, ("Time", "Value"), rows)


def COL(label: str, n: int) -> str:
    return "#aab2bd" if label == "Cash" else PAL_HEX[n % 7]


def donut(items: Sequence[Tuple[str, Decimal, str]], title: str, centre: str = "", centre_sub: str = "") -> str:
    """items: (label, value, value_text). Only positive values are drawn."""
    items = [i for i in items if i[1] > 0]
    total = sum((i[1] for i in items), D(0))
    if total <= 0:
        return empty_state("Nothing to allocate", "No positions or cash to show.")
    cx = cy = 90
    r, w = 66, 26
    arcs, acc = [], D(0)
    for n, (lab, val, txt) in enumerate(items):
        frac = float(val / total)
        a0 = 2 * math.pi * float(acc / total) - math.pi / 2
        a1 = 2 * math.pi * float((acc + val) / total) - math.pi / 2
        acc += val
        if frac >= 0.9999:
            path = '<circle cx="%d" cy="%d" r="%d" fill="none" stroke="%s" stroke-width="%d"><title>%s: %s (%.1f%%)</title></circle>' % (cx, cy, r, COL(lab, n), w, esc(lab), esc(txt), frac * 100)
        else:
            x0, y0, x1, y1 = cx + r * math.cos(a0), cy + r * math.sin(a0), cx + r * math.cos(a1), cy + r * math.sin(a1)
            path = '<path d="M%.2f %.2f A%d %d 0 %d 1 %.2f %.2f" fill="none" stroke="%s" stroke-width="%d"><title>%s: %s (%.1f%%)</title></path>' % (
                x0, y0, r, r, 1 if frac > 0.5 else 0, x1, y1, COL(lab, n), w, esc(lab), esc(txt), frac * 100)
        arcs.append(path)
    desc = "; ".join("%s %s (%.1f%%)" % (lab, txt, float(val / total * 100)) for lab, val, txt in items)
    svg = ('<svg class="chart" viewBox="0 0 180 180" style="max-width:240px;margin:0 auto" role="img" aria-labelledby="dn-t dn-d"><title id="dn-t">%s</title><desc id="dn-d">%s</desc>%s'
           '<text x="90" y="88" text-anchor="middle" font-size="15" font-weight="700" fill="#0f1b2d">%s</text><text x="90" y="105" text-anchor="middle" font-size="9" fill="#5d6675">%s</text></svg>') % (
        esc(title), esc(desc), "".join(arcs), esc(centre), esc(centre_sub))
    lg = legend([(COL(lab, n), "%s: %s (%.1f%%)" % (lab, txt, float(val / total * 100))) for n, (lab, val, txt) in enumerate(items)])
    return svg + lg + _table_alt(title, ("Item", "Value", "Share"), [(lab, txt, "%.1f%%" % float(val / total * 100)) for lab, val, txt in items])


def stacked_bar(parts: Sequence[Tuple[str, Decimal, str, str]], title: str) -> str:
    """Single horizontal bar split into parts: (label, value, value_text, colour)."""
    parts = [p for p in parts if p[1] > 0]
    total = sum((p[1] for p in parts), D(0))
    if total <= 0:
        return empty_state("No value to split", "Equity is unknown or zero.")
    x, segs = 0.0, []
    for lab, val, txt, col in parts:
        w = float(val / total) * 100
        segs.append('<rect x="%.2f" y="6" width="%.2f" height="30" fill="%s"><title>%s: %s (%.1f%%)</title></rect>' % (x, w, col, esc(lab), esc(txt), w))
        x += w
    desc = "; ".join("%s %s (%.1f%%)" % (lab, txt, float(val / total * 100)) for lab, val, txt, _ in parts)
    svg = '<svg class="chart" viewBox="0 0 100 42" preserveAspectRatio="none" style="height:46px" role="img" aria-label="%s"><desc>%s</desc>%s</svg>' % (esc(title), esc(desc), "".join(segs))
    return svg + legend([(c, "%s %s (%.1f%%)" % (lab, txt, float(val / total * 100))) for lab, val, txt, c in parts])


def hbars(items: Sequence[Tuple[str, Decimal, str]], title: str, empty: str = "No data yet.", colour: str = "#1b4fb0") -> str:
    items = [i for i in items if i[1] >= 0]
    if not items or all(i[1] == 0 for i in items):
        return empty_state("Nothing to chart", empty)
    top = max(i[1] for i in items) or D(1)
    rowh, W, L = 30, 520, 190
    H = rowh * len(items) + 8
    out = []
    for n, (lab, val, txt) in enumerate(items):
        y = 4 + n * rowh
        bw = float(val / top) * (W - L - 70)
        out.append('<text x="%d" y="%d" font-size="12" fill="#0f1b2d" text-anchor="end">%s</text><rect x="%d" y="%d" width="%.1f" height="18" rx="3" fill="%s"><title>%s: %s</title></rect>'
                   '<text x="%.1f" y="%d" font-size="12" fill="#46505f">%s</text>' % (L - 8, y + 14, esc(lab[:30]), L, y + 1, max(bw, 1.5), colour, esc(lab), esc(txt), L + bw + 6, y + 14, esc(txt)))
    desc = "; ".join("%s %s" % (lab, txt) for lab, _, txt in items)
    return ('<svg class="chart" viewBox="0 0 %d %d" role="img" aria-label="%s"><desc>%s</desc>%s</svg>' % (W, H, esc(title), esc(desc), "".join(out))
            + _table_alt(title, ("Item", "Value"), [(lab, txt) for lab, _, txt in items]))


def columns(items: Sequence[Tuple[str, Decimal, str]], title: str, empty: str = "No data yet.", colour: str = "#1b4fb0",
            marker: Optional[Tuple[int, str]] = None) -> str:
    """Vertical bars for a small ordered series (days, hours, score buckets). marker=(index, label) draws a threshold line."""
    if not items or all(i[1] == 0 for i in items):
        return empty_state("Nothing to chart", empty)
    top = max(i[1] for i in items) or D(1)
    W, H, L, B, T = 560, 210, 34, 34, 26 if marker is not None else 14
    n = len(items)
    bw = (W - L - 10) / n
    out = ['<line x1="%d" x2="%d" y1="%d" y2="%d" stroke="#dedbd3"/>' % (L, W - 6, H - B, H - B),
           '<text x="%d" y="%d" font-size="10" fill="#5d6675" text-anchor="end">%s</text>' % (L - 5, T + 8, esc(str(int(top)) if top == int(top) else "%.1f" % top)),
           '<text x="%d" y="%d" font-size="10" fill="#5d6675" text-anchor="end">0</text>' % (L - 5, H - B)]
    for i, (lab, val, txt) in enumerate(items):
        h = float(val / top) * (H - B - T)
        x = L + i * bw + bw * 0.14
        out.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="2" fill="%s"><title>%s: %s</title></rect>' % (x, H - B - h, bw * 0.72, max(h, 0.0), colour, esc(lab), esc(txt)))
        if n <= 14 or i % max(1, n // 10) == 0:
            out.append('<text x="%.1f" y="%d" font-size="10" fill="#46505f" text-anchor="middle">%s</text>' % (x + bw * 0.36, H - B + 14, esc(lab)))
    if marker is not None:
        mx = L + marker[0] * bw
        out.append('<line x1="%.1f" x2="%.1f" y1="%d" y2="%d" stroke="#0f1b2d" stroke-width="2" stroke-dasharray="4 3"/><text x="%.1f" y="%d" font-size="11" font-weight="700" fill="#0f1b2d">%s</text>' % (mx, mx, T - 10, H - B, mx + 4, T - 14, esc(marker[1])))
    desc = "; ".join("%s %s" % (lab, txt) for lab, _, txt in items)
    return ('<svg class="chart" viewBox="0 0 %d %d" role="img" aria-label="%s"><desc>%s</desc>%s</svg>' % (W, H, esc(title), esc(desc), "".join(out))
            + _table_alt(title, ("Bucket", "Value"), [(lab, txt) for lab, _, txt in items]))


def funnel_chart(stages: Sequence[Dict[str, Any]]) -> str:
    """stages: label, n_in, n_pass, n_rej, n_wait, reasons{reason:count}. Pure HTML/CSS bars, with a table fallback."""
    if not stages or stages[0]["n_in"] == 0:
        return empty_state("No news has entered the pipeline", "Nothing has been ingested yet, so there is nothing to count. Counts below are never estimated.")
    top = max(s["n_in"] for s in stages) or 1
    out = []
    for i, s in enumerate(stages, 1):
        wp, wr, ww = (s["n_pass"] / top * 100, s["n_rej"] / top * 100, s["n_wait"] / top * 100)
        reasons = ", ".join("%s ×%d" % (k, v) for k, v in sorted(s["reasons"].items(), key=lambda kv: -kv[1])[:4])
        out.append('<div class="st"><span class="no">%d</span><strong>%s</strong><div class="bars" role="img" aria-label="%s: %d in, %d passed, %d rejected, %d waiting">'
                   '<i style="width:%.2f%%;background:var(--c2)" title="Passed %d"></i><i style="width:%.2f%%;background:#c0392b" title="Rejected %d"></i><i style="width:%.2f%%;background:#c98a12" title="Awaiting %d"></i></div></div>'
                   '<div class="nums">%d in &middot; <strong class="pos">%d passed</strong> &middot; <strong class="neg">%d rejected</strong>%s%s</div>' % (
                       i, esc(s["label"]), esc(s["label"]), s["n_in"], s["n_pass"], s["n_rej"], s["n_wait"], wp, s["n_pass"], wr, s["n_rej"], ww, s["n_wait"],
                       s["n_in"], s["n_pass"], s["n_rej"], (" &middot; %d awaiting" % s["n_wait"]) if s["n_wait"] else "", (" &middot; why: " + esc(reasons)) if reasons else ""))
    lg = legend([("var(--c2)", "Passed this stage"), ("#c0392b", "Rejected at this stage"), ("#c98a12", "Awaiting a decision")])
    tbl = _table_alt("News-to-trade decision pipeline", ("Stage", "In", "Passed", "Rejected", "Awaiting", "Rejection reasons"),
                     [(s["label"], str(s["n_in"]), str(s["n_pass"]), str(s["n_rej"]), str(s["n_wait"]), ", ".join("%s x%d" % kv for kv in sorted(s["reasons"].items(), key=lambda kv: -kv[1]))) for s in stages])
    return '<div class="pipeline">%s</div>%s%s' % ("".join(out), lg, tbl)


def deadline_timeline(sessions: Sequence[Tuple[str, str, str]], markers: Sequence[Tuple[str, int, str]], title: str) -> str:
    """sessions: (label, state_text, state_kind). markers: (ticker, session_index, text). Plain HTML grid."""
    cols = "".join('<div class="card" style="padding:8px 10px;min-width:0"><strong>%s</strong><div>%s</div></div>' % (esc(lab), chip(kind, st)) for lab, st, kind in sessions)
    rows = []
    for tick, idx, txt in markers:
        left = (idx / max(len(sessions) - 1, 1)) * 100 if len(sessions) > 1 else 0
        rows.append('<div class="row"><span class="ticker">%s</span><div style="position:relative;height:22px;background:var(--surface-2);border-radius:5px"><span title="%s" style="position:absolute;left:calc(%.1f%% - 6px);top:4px;width:12px;height:14px;background:var(--blue);border-radius:3px"></span></div></div><div class="small" style="margin:-4px 0 4px 100px">%s</div>' % (esc(tick), esc(txt), left, esc(txt)))
    return '<div role="group" aria-label="%s"><div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(104px,1fr));gap:6px">%s</div><div class="tl" style="margin-top:10px">%s</div></div>' % (
        esc(title), cols, "".join(rows) or empty_state("No open positions", "There is no holding deadline to show."))


def timeline_dots(points: Sequence[Tuple[datetime, str]], t0: datetime, t1: datetime, title: str, stale_after_s: int = 900) -> str:
    """Observation timeline: a dot per recorded observation; gaps longer than stale_after_s are drawn as red spans."""
    if not points:
        return empty_state("No observations recorded", "Nothing has been recorded in this period, so no timeline is drawn.")
    W, H, L, R = 640, 70, 10, 10
    span = (t1 - t0).total_seconds() or 1

    def X(ts: datetime) -> float:
        return L + max(0.0, min(1.0, (ts - t0).total_seconds() / span)) * (W - L - R)
    out = ['<rect x="%d" y="26" width="%d" height="14" rx="3" fill="#f1f0ec"/>' % (L, W - L - R)]
    pts = sorted(points, key=lambda p: p[0])
    prev = t0
    gaps = 0
    for ts, _ in pts + [(t1, "")]:
        if (ts - prev).total_seconds() > stale_after_s:
            gaps += 1
            out.append('<rect x="%.1f" y="26" width="%.1f" height="14" fill="#fbe9e7" stroke="#c0392b" stroke-dasharray="3 2"><title>No observation for %s (%s to %s)</title></rect>' % (
                X(prev), max(X(ts) - X(prev), 1), esc(ago((ts - prev).total_seconds()).replace(" ago", "")), esc(fts(prev.isoformat())), esc(fts(ts.isoformat()))))
        prev = ts
    step = max(1, len(pts) // 300)  # gaps above use every point; only the drawn marks are thinned so a long run stays light
    for ts, lab in pts[::step]:
        out.append('<rect x="%.1f" y="22" width="3" height="22" fill="#1b4fb0"><title>%s</title></rect>' % (X(ts) - 1.5, esc(lab or fts(ts.isoformat()))))
    out.append('<text x="%d" y="62" font-size="11" fill="#5d6675">%s</text><text x="%d" y="62" font-size="11" fill="#5d6675" text-anchor="end">%s</text>' % (L, esc(fts(t0.isoformat())), W - R, esc(fts(t1.isoformat()))))
    desc = "%d observations between %s and %s; %d gap(s) longer than %d minutes." % (len(pts), fts(t0.isoformat()), fts(t1.isoformat()), gaps, stale_after_s // 60)
    return '<svg class="chart" viewBox="0 0 %d %d" role="img" aria-label="%s"><desc>%s</desc>%s</svg><p class="small">%s</p>' % (W, H, esc(title), esc(desc), "".join(out), esc(desc))


# ---------------------------------------------------------------------------------------------
# shell
# ---------------------------------------------------------------------------------------------
def shell(title: str, body: str, nav: Sequence[Tuple[str, str, str]], active: str, who: str, role_label: str,
          topbar_html: str, sub: str = "", signout: bool = True) -> str:
    """nav: (href, label, key). `active` matches key. Returns a full HTML document."""
    side_links = "".join('<a href="%s"%s>%s</a>' % (esc(h), ' aria-current="page"' if k == active else "", esc(lab)) for h, lab, k in nav)
    mob_links = "".join('<li><a href="%s"%s>%s</a></li>' % (esc(h), ' aria-current="page"' if k == active else "", esc(lab)) for h, lab, k in nav)
    out = ('<form method="post" action="/logout"><button type="submit">Sign out</button></form>') if signout else ""
    mob_out = ('<form method="post" action="/logout" style="margin:0"><button type="submit">Sign out</button></form>') if signout else ""
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<meta name="color-scheme" content="light"><title>%s – Anchorline Capital</title><style>%s</style></head><body>'
            '<a class="skip" href="#main">Skip to content</a>'
            '<div class="mobnav"><div class="brandrow"><a href="/">Anchorline Capital</a>%s</div><nav aria-label="Sections"><ul>%s</ul></nav></div>'
            '<div class="shell"><aside class="side"><a class="brand" href="/"><span class="mark" aria-hidden="true">⚓</span><span>Anchorline Capital<small>Paper-trading pilot</small></span></a>'
            '<nav aria-label="Sections"><div class="nav-label">Workspaces</div>%s</nav>'
            '<div class="who"><strong>%s</strong>%s%s</div></aside>'
            '<div class="main"><div class="topbar" role="region" aria-label="System status">%s</div>'
            '<main id="main" class="content">%s</main>'
            '<div class="footer">Paper-trading pilot with pretend money in an Alpaca paper account. A learning exercise, not investment advice. '
            'Read-only dashboard: nothing on these pages can place, change or cancel an order or change a policy.%s</div></div></div></body></html>') % (
        esc(title), CSS, mob_out, mob_links, side_links, esc(who), esc(role_label), out, topbar_html, body, (" " + esc(sub)) if sub else "")


def page_head(title: str, lead: str = "", right: str = "") -> str:
    return '<div class="pagehead"><div><h1>%s</h1>%s</div><div>%s</div></div>' % (esc(title), "<p>%s</p>" % esc(lead) if lead else "", right)
