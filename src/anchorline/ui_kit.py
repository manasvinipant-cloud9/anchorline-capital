"""Presentation kit for the dashboards: design tokens, page shell, components and server-rendered SVG charts.

Nothing here touches the database or business rules; it only turns already-computed values into HTML.
No scripts are used (the dashboards ship a strict CSP with no script source), so every interaction is a link,
a `<details>` panel or a GET form. Every chart is inline SVG with a title, a description, hover tooltips
(`<title>` children) and a table alternative.
"""
from __future__ import annotations

import html
import math
import re
import urllib.parse
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from . import calendar_xnys as cal

D = Decimal


# ---------------------------------------------------------------------------------------------
# formatting (single source of truth; dashboard.py imports these)
# ---------------------------------------------------------------------------------------------
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")


def esc(x: Any) -> str:
    """HTML-escape for display. Email addresses are never shown on any dashboard page (stored job keys and results can contain them)."""
    return html.escape(_EMAIL.sub("[email hidden]", "" if x is None else str(x)), quote=True)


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
--bg:#f6f7f9;--surface:#fff;--surface-2:#f2f4f8;--ink:#0b1b33;--ink-2:#3e4d64;--ink-3:#586880;--line:#e0e5ed;--line-2:#ecf0f5;
--blue:#1f4fd1;--blue-bg:#e8eeff;--pos:#0a7347;--pos-bg:#e1f4ea;--neg:#b8261f;--neg-bg:#fdeceb;--warn:#845000;--warn-bg:#fff2d3;
--neutral-bg:#edf0f5;--focus:#e08a00;
--c1:#1f4fd1;--c2:#1a9a6b;--c3:#d19a1a;--c4:#7a5aa6;--c5:#3a8fb7;--c6:#c05a3f;--c7:#6b7a8c;
--r:8px;--r-sm:6px;--sp1:4px;--sp2:8px;--sp3:12px;--sp4:16px;--sp5:24px;--sp6:32px;
--sh:0 1px 2px rgba(11,27,51,.05),0 0 0 1px rgba(11,27,51,.01);--sh-pop:0 8px 24px rgba(11,27,51,.12);
--font:"Inter","SF Pro Text",system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;--mono:ui-monospace,"SF Mono",Menlo,Consolas,monospace}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:14.5px/1.5 var(--font);font-feature-settings:"tnum" 1,"lnum" 1;-webkit-font-smoothing:antialiased}
.num,.v,td.n,th.n{font-variant-numeric:tabular-nums lining-nums}
a{color:var(--blue);text-underline-offset:2px}a:hover{text-decoration-thickness:2px}
:focus-visible{outline:3px solid var(--focus);outline-offset:2px;border-radius:3px}
.skip{position:absolute;left:-999px;top:8px;background:var(--ink);color:#fff;padding:8px 12px;border-radius:6px;z-index:80}.skip:focus{left:8px}
h1{font-size:1.35rem;line-height:1.25;margin:0;letter-spacing:-.015em;font-weight:680}h2{font-size:.98rem;margin:0;letter-spacing:-.005em;font-weight:650}h3{font-size:.9rem;margin:0;font-weight:650}
.top{background:#fff;border-bottom:1px solid var(--line);position:sticky;top:0;z-index:60}
.bar{display:flex;align-items:center;gap:20px;max-width:1360px;margin:0 auto;padding:0 24px;height:56px}
.brand{display:flex;align-items:center;gap:10px;color:var(--ink);text-decoration:none;font-weight:700;letter-spacing:-.01em;flex:none}
.brand .mark{width:28px;height:28px;border-radius:7px;background:var(--ink);color:#fff;display:grid;place-items:center;font-size:14px}
.brand small{display:block;font-weight:550;color:var(--ink-3);font-size:.66rem;letter-spacing:.07em;text-transform:uppercase;line-height:1.1}
.nav{display:flex;gap:2px;height:100%;align-items:stretch;min-width:0}
.nav a,.more>summary{display:flex;align-items:center;padding:0 12px;color:var(--ink-2);text-decoration:none;font-weight:560;font-size:.88rem;border-bottom:2px solid transparent;border-top:2px solid transparent;white-space:nowrap;min-height:44px;cursor:pointer;margin:0}
.nav a:hover,.more>summary:hover{color:var(--ink);background:var(--surface-2)}
.nav a[aria-current=page]{color:var(--ink);border-bottom-color:var(--blue);font-weight:650}
.more{position:relative;margin:0}.more>summary{list-style:none;padding:0 12px}.more>summary::-webkit-details-marker{display:none}
.more>summary::after{content:"";width:6px;height:6px;border-right:1.5px solid currentColor;border-bottom:1.5px solid currentColor;transform:rotate(45deg);margin:-3px 0 0 8px}
.more[open]>summary{background:var(--surface-2);color:var(--ink)}
.more .pop{position:absolute;right:0;top:100%;min-width:200px;background:#fff;border:1px solid var(--line);border-radius:var(--r);box-shadow:var(--sh-pop);padding:6px;z-index:70}
.more .pop a{border:0;border-radius:6px;height:auto;min-height:40px}
.acct{margin-left:auto;display:flex;align-items:center;gap:10px;flex:none}
.acct .av{width:30px;height:30px;border-radius:50%;background:var(--blue-bg);color:var(--blue);display:grid;place-items:center;font-weight:700;font-size:.85rem}
.acct .who{line-height:1.2;font-size:.82rem}.acct .who strong{display:block;font-size:.85rem}.acct .who span{color:var(--ink-3)}
.acct button{font:inherit;font-size:.84rem;font-weight:600;padding:6px 12px;border:1px solid var(--line);border-radius:var(--r-sm);background:#fff;color:var(--ink-2);cursor:pointer;min-height:36px}
.acct button:hover{background:var(--surface-2);color:var(--ink)}
.menu{display:none;position:relative;margin:0}.menu>summary{list-style:none;cursor:pointer;font-weight:650;font-size:.88rem;border:1px solid var(--line);border-radius:var(--r-sm);padding:6px 12px;min-height:36px;display:flex;align-items:center;gap:8px;color:var(--ink)}
.menu>summary::-webkit-details-marker{display:none}
.menu .pop{position:absolute;left:0;top:calc(100% + 6px);width:min(86vw,320px);background:#fff;border:1px solid var(--line);border-radius:var(--r);box-shadow:var(--sh-pop);padding:6px;z-index:70}
.menu .pop a{display:flex;align-items:center;padding:10px 12px;text-decoration:none;color:var(--ink);border-radius:6px;min-height:44px;font-weight:560}
.menu .pop a[aria-current=page]{background:var(--blue-bg);color:var(--blue);font-weight:700}
.strip{background:var(--surface-2);border-bottom:1px solid var(--line)}
.strip .in{max-width:1360px;margin:0 auto;padding:7px 24px;display:flex;flex-wrap:wrap;gap:6px 16px;justify-content:space-between;align-items:center}
.strip .clock{font-size:.82rem;color:var(--ink-2)}.strip .chips{display:flex;flex-wrap:wrap;gap:6px;align-items:center}
.strip.stale{background:var(--warn-bg);border-bottom-color:#e6c27a}.strip.dead{background:var(--neg-bg);border-bottom-color:#e4aaa5}
.strip .live{font-weight:700;font-size:.82rem;color:var(--warn)}.strip.dead .live{color:var(--neg)}
.content{padding:var(--sp5);max-width:1360px;margin:0 auto}
.pagehead{display:flex;flex-wrap:wrap;gap:var(--sp2) var(--sp4);justify-content:space-between;align-items:flex-end;margin-bottom:var(--sp4)}
.pagehead p{margin:4px 0 0;color:var(--ink-2);max-width:72ch;font-size:.9rem}
.grid{display:grid;gap:var(--sp4)}
.g-2{grid-template-columns:repeat(auto-fit,minmax(min(100%,420px),1fr))}
.g-3{grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr))}
.g-4{grid-template-columns:repeat(auto-fit,minmax(min(100%,190px),1fr))}
.g-main{grid-template-columns:minmax(0,2fr) minmax(0,1fr)}
.g-side{grid-template-columns:minmax(0,3fr) minmax(0,2fr)}
.mt{margin-top:var(--sp4)}
.card{background:var(--surface);border:1px solid var(--line);border-radius:var(--r);box-shadow:var(--sh);padding:var(--sp4) 18px;min-width:0}
.card>header{display:flex;flex-wrap:wrap;justify-content:space-between;gap:var(--sp2);align-items:flex-start;margin-bottom:var(--sp3)}
.card>header p,.sub{margin:2px 0 0;color:var(--ink-3);font-size:.8rem}
.kpis{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:1px;background:var(--line);border:1px solid var(--line);border-radius:var(--r);overflow:hidden;box-shadow:var(--sh)}
.kpi{background:#fff;padding:14px 16px;min-width:0}
.kpi .k{color:var(--ink-3);font-size:.72rem;text-transform:uppercase;letter-spacing:.06em;font-weight:650}
.kpi .row{display:flex;justify-content:space-between;align-items:flex-end;gap:8px;margin-top:4px}
.kpi .v{font-size:clamp(1.25rem,1.05rem + .8vw,1.7rem);font-weight:680;letter-spacing:-.02em;white-space:nowrap;line-height:1.15}
.kpi .d{font-size:.78rem;color:var(--ink-3);margin-top:3px}.kpi .d.pos,.kpi .d.neg{font-weight:600}
.kpi svg{flex:none;width:84px;height:30px}
.metric .k{color:var(--ink-3);font-size:.72rem;text-transform:uppercase;letter-spacing:.06em;font-weight:650}
.metric .v{font-size:1.35rem;font-weight:680;letter-spacing:-.015em;margin-top:2px;white-space:nowrap}.metric .d{font-size:.8rem;color:var(--ink-3);margin-top:2px}
.pos{color:var(--pos)}.neg{color:var(--neg)}.mute{color:var(--ink-3)}.small{font-size:.8rem;color:var(--ink-3)}
.chip{max-width:100%;display:inline-flex;align-items:center;gap:6px;padding:2px 9px;border-radius:999px;font-size:.74rem;font-weight:620;border:1px solid transparent;white-space:nowrap;line-height:1.5}
.chip::before{content:"";width:7px;height:7px;border-radius:50%;background:currentColor;flex:none}
.chip.ok{background:var(--pos-bg);color:var(--pos)}.chip.warn{background:var(--warn-bg);color:var(--warn)}
.chip.bad{background:var(--neg-bg);color:var(--neg)}.chip.info{background:var(--blue-bg);color:var(--blue)}
.chip.idle{background:var(--neutral-bg);color:var(--ink-2)}
.chip.warn::before{border-radius:2px;transform:rotate(45deg)}.chip.bad::before{border-radius:0;clip-path:polygon(50% 0,100% 100%,0 100%)}
.chip.idle::before{background:transparent;border:2px solid currentColor}
.alert{display:flex;gap:var(--sp3);padding:10px var(--sp4);border-radius:var(--r);border:1px solid;margin-bottom:var(--sp3);font-size:.88rem}
.alert strong{display:block}.alert.warn{background:var(--warn-bg);border-color:#e6c27a;color:#5e3a05}
.alert.bad{background:var(--neg-bg);border-color:#e4aaa5;color:#7d1f19}.alert.info{background:var(--blue-bg);border-color:#c0d0f5;color:#163f8f}
.alert .ic{font-weight:800;flex:none;width:20px;height:20px;border-radius:50%;background:currentColor;display:grid;place-items:center}
.alert .ic span{color:#fff;font-size:.74rem}
.attn{list-style:none;margin:0;padding:0}.attn li{display:flex;gap:var(--sp3);padding:10px 0;border-top:1px solid var(--line-2);align-items:flex-start}
.attn li:first-child{border-top:0;padding-top:0}.attn .t{flex:1}
.empty{border:1px dashed #cfd6e2;border-radius:var(--r);padding:var(--sp4);color:var(--ink-2);background:var(--surface-2);font-size:.88rem;text-align:center}
.empty strong{display:block;color:var(--ink);margin-bottom:2px}
.wrap{overflow-x:auto;-webkit-overflow-scrolling:touch}
table{border-collapse:collapse;width:100%;font-size:.86rem}
caption{text-align:left;color:var(--ink-3);font-size:.78rem;padding-bottom:6px;caption-side:top}
th,td{padding:9px 10px;border-bottom:1px solid var(--line-2);text-align:left;vertical-align:middle}
th{font-size:.7rem;text-transform:uppercase;letter-spacing:.06em;color:var(--ink-3);font-weight:650;background:transparent;border-bottom:1px solid var(--line);white-space:nowrap}
th a{color:inherit;text-decoration:none}th a:hover{text-decoration:underline}th[aria-sort] a::after{content:" \2195";opacity:.5}th[aria-sort=ascending] a::after{content:" \25B2";opacity:1}th[aria-sort=descending] a::after{content:" \25BC";opacity:1}
td.n,th.n{text-align:right}tbody tr:hover{background:#fafbfd}tbody tr:last-child td{border-bottom:0}
.tag{display:inline-block;background:var(--neutral-bg);border-radius:4px;padding:1px 7px;font-size:.76rem;color:var(--ink-2)}
.ticker{font-weight:700;font-family:var(--mono);letter-spacing:.02em;font-size:.86rem}
.src-box{border-left:3px solid var(--ink-3);background:var(--surface-2);padding:var(--sp3) var(--sp4);border-radius:0 var(--r-sm) var(--r-sm) 0}
.ai-box{border-left:3px solid var(--c4);background:#f5f1fb;padding:var(--sp3) var(--sp4);border-radius:0 var(--r-sm) var(--r-sm) 0}
.src-box h3,.ai-box h3{font-size:.7rem;text-transform:uppercase;letter-spacing:.07em;color:var(--ink-3);margin-bottom:6px}
dl.kv{display:grid;grid-template-columns:minmax(120px,max-content) 1fr;gap:6px 16px;margin:0}dl.kv dt{color:var(--ink-3);font-size:.82rem}dl.kv dd{margin:0;overflow-wrap:anywhere}
.filters{display:flex;flex-wrap:wrap;gap:var(--sp2) var(--sp3);align-items:end;margin-bottom:var(--sp3)}
.filters label{display:flex;flex-direction:column;font-size:.7rem;color:var(--ink-3);gap:3px;font-weight:650;text-transform:uppercase;letter-spacing:.05em}
input,select,button.btn{font:inherit;font-size:.88rem;padding:7px 10px;border:1px solid #98a3b5;border-radius:var(--r-sm);background:#fff;color:var(--ink);min-height:38px}
button.btn,.btn{background:var(--blue);color:#fff;border-color:var(--blue);cursor:pointer;text-decoration:none;display:inline-flex;align-items:center;font-weight:600}
a.btn.ghost,.btn.ghost{background:#fff;color:var(--blue)}
.seg{display:inline-flex;border:1px solid var(--line);border-radius:var(--r-sm);overflow:hidden;background:#fff}
.seg a{padding:5px 12px;font-size:.78rem;font-weight:620;color:var(--ink-2);text-decoration:none;border-right:1px solid var(--line);min-height:30px;display:flex;align-items:center}
.seg a:last-child{border-right:0}.seg a:hover{background:var(--surface-2)}.seg a[aria-current=true]{background:var(--ink);color:#fff}
details{margin-top:var(--sp2)}summary{cursor:pointer;color:var(--blue);font-weight:600;min-height:32px;padding:4px 0;font-size:.86rem}
.legend{display:flex;flex-wrap:wrap;gap:6px 14px;font-size:.8rem;color:var(--ink-2);margin-top:8px;list-style:none;padding:0}
.legend li{display:flex;align-items:center;gap:6px}.sw{width:11px;height:11px;border-radius:3px;display:inline-block;flex:none}
svg.chart{width:100%;height:auto;display:block}svg text{font-family:var(--font)}
.pt .hit{fill:transparent}.pt .tip,.pt .guide,.pt .dot{opacity:0;pointer-events:none}.pt:hover .tip,.pt:hover .guide,.pt:hover .dot{opacity:1}
.tip rect{fill:#0b1b33}.tip text{fill:#fff}.tip .tv{font-weight:700}.tip .tm{fill:#cdd6e4}
.tl{display:grid;gap:8px}.tl .row{display:grid;grid-template-columns:90px 1fr;gap:10px;align-items:center;font-size:.85rem}
.footer{color:var(--ink-3);font-size:.76rem;padding:var(--sp5);border-top:1px solid var(--line);margin-top:var(--sp5);max-width:1360px;margin-left:auto;margin-right:auto}
.flow{display:grid;gap:0}.flow .st{display:grid;grid-template-columns:30px minmax(120px,190px) minmax(0,1fr) minmax(130px,auto);gap:12px;align-items:center;padding:9px 0;border-top:1px solid var(--line-2);font-size:.86rem}
.flow .st:first-child{border-top:0}
.flow .no{width:24px;height:24px;border-radius:50%;background:var(--ink);color:#fff;display:grid;place-items:center;font-size:.72rem;font-weight:700}
.flow .nm strong{display:block}.flow .nm span{color:var(--ink-3);font-size:.75rem}
.flow .bars{position:relative;height:22px;background:var(--surface-2);border-radius:5px;overflow:hidden;display:flex}.flow .bars i{display:block;height:100%}
.flow .cnt{text-align:right;font-variant-numeric:tabular-nums}.flow .cnt b{font-size:1.1rem}.flow .cnt span{display:block;font-size:.74rem;color:var(--ink-3)}
.flow .why{grid-column:3 / -1;font-size:.76rem;color:var(--ink-3);margin-top:-4px}
.gauge{padding:12px 0;border-top:1px solid var(--line-2)}.gauge:first-child{border-top:0;padding-top:0}
.gauge .gh{display:flex;justify-content:space-between;gap:8px;align-items:center;flex-wrap:wrap}.gauge .gh strong{font-size:.9rem}
.gauge .gv{display:flex;gap:16px;flex-wrap:wrap;font-size:.8rem;color:var(--ink-2);margin:6px 0 4px}.gauge .gv b{color:var(--ink)}
.gauge .gb{position:relative;height:12px;background:var(--neutral-bg);border-radius:6px;overflow:visible}
.gauge .gf{height:100%;border-radius:6px}.gf.ok{background:var(--c2)}.gf.warn{background:var(--c3)}.gf.bad{background:#d13b33}.gf.idle{background:var(--ink-3)}
.gauge .gz{position:absolute;top:0;bottom:0;background:repeating-linear-gradient(135deg,rgba(209,59,51,.18) 0 4px,rgba(209,59,51,.05) 4px 8px)}
.gauge .gl{position:absolute;top:-4px;bottom:-4px;width:2px;background:var(--ink)}
.gauge .gs{display:flex;justify-content:space-between;font-size:.7rem;color:var(--ink-3);margin-top:3px}
.news{list-style:none;margin:0;padding:0}.news li{padding:12px 0;border-top:1px solid var(--line-2)}.news li:first-child{border-top:0;padding-top:0}
.news .meta{display:flex;flex-wrap:wrap;gap:6px 10px;align-items:center;font-size:.76rem;color:var(--ink-3);margin-bottom:3px}
.news .hl{font-weight:640;color:var(--ink);text-decoration:none;font-size:.95rem;line-height:1.35}.news .hl:hover{text-decoration:underline}
.news .sm{color:var(--ink-2);font-size:.84rem;margin:3px 0}.news .ft{display:flex;flex-wrap:wrap;gap:6px 12px;align-items:center;font-size:.78rem;margin-top:4px}
.cand{padding:14px 0;border-top:1px solid var(--line-2)}.cand:first-child{border-top:0;padding-top:0}
.cand .ch{display:flex;flex-wrap:wrap;gap:6px 12px;align-items:center}.cand .sc{margin-left:auto;font-variant-numeric:tabular-nums;font-size:.84rem;color:var(--ink-2)}
.cand .hl{margin:4px 0;font-weight:620}.cand .ev{font-size:.84rem;color:var(--ink-2);border-left:3px solid var(--line);padding-left:10px;margin:6px 0}
.cand .why{font-size:.82rem;color:var(--ink-3)}
.idx{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px}
.idx div{border:1px dashed #cfd6e2;border-radius:var(--r-sm);padding:10px 12px;background:var(--surface-2)}.idx b{display:block;font-size:.84rem}.idx span{font-size:.76rem;color:var(--ink-3)}
@media (max-width:1100px){.kpis{grid-template-columns:repeat(2,minmax(0,1fr))}.nav a,.more>summary{padding:0 9px;font-size:.84rem}}
@media (max-width:900px){.nav{display:none}.menu{display:block}.acct .who{display:none}.bar{padding:0 14px;gap:10px;height:52px}
.strip .in{padding:7px 14px}.content{padding:var(--sp4)}.g-main,.g-side{grid-template-columns:minmax(0,1fr)}.brand small{display:none}}
@media (max-width:620px){h1{font-size:1.2rem}.card{padding:var(--sp3)}.content{padding:var(--sp3)}.kpi{padding:12px}.kpi svg{width:44px}.kpi .v{font-size:1.2rem}
.flow .st{grid-template-columns:26px minmax(0,1fr) auto}.flow .bars{grid-column:1 / -1;order:5}.flow .why{grid-column:1 / -1}
dl.kv{grid-template-columns:1fr}.strip .clock{width:100%}
.wrap table.stack,table.stack tbody,table.stack tr,table.stack td{display:block;width:100%}
table.stack thead{position:absolute;left:-9999px}
table.stack tr{border:1px solid var(--line);border-radius:var(--r-sm);padding:6px 10px;margin-bottom:8px;background:#fff}
table.stack td{display:flex;justify-content:space-between;gap:12px;padding:5px 0;border-bottom:1px dashed var(--line-2);text-align:right!important}
table.stack td:last-child{border-bottom:0}table.stack td::before{content:attr(data-label);color:var(--ink-3);font-size:.72rem;text-transform:uppercase;letter-spacing:.05em;font-weight:650;text-align:left;flex:none;max-width:45%}
svg.chart .ax{font-size:21px}svg.chart .xt.opt{display:none}svg.chart .tip text{font-size:20px}}
@media (max-width:420px){.acct .av{display:none}.bar{gap:8px;padding:0 10px}.brand{font-size:.86rem;gap:8px}.brand .mark{width:24px;height:24px}.acct button,.menu>summary{padding:6px 9px}}
@media (prefers-reduced-motion:no-preference){.gf,.flow .bars i{transition:width .3s ease}}
@media print{.top,.strip{display:none}}
/* ===== TRADING THEME (dark glass). Pure CSS: no scripts, strict CSP unchanged. Overrides the light tokens above. ===== */
:root{
color-scheme:dark;
--bg:#070a12;--surface:#0f1422;--surface-2:#151b2d;--ink:#eef1f8;--ink-2:#b4bdd0;--ink-3:#8f9ab2;--line:rgba(255,255,255,.09);--line-2:rgba(255,255,255,.06);
--blue:#9d8cff;--blue-bg:rgba(157,140,255,.14);--pos:#3fe0a0;--pos-bg:rgba(63,224,160,.13);--neg:#ff7676;--neg-bg:rgba(255,118,118,.13);--warn:#f6c15a;--warn-bg:rgba(246,193,90,.13);
--neutral-bg:rgba(255,255,255,.07);--focus:#f6c15a;
--c1:#9d8cff;--c2:#3fe0a0;--c3:#f6c15a;--c4:#c58bff;--c5:#59c7f2;--c6:#ff8f6b;--c7:#8f9ab2;
--r:16px;--r-sm:10px;
--sh:0 1px 0 rgba(255,255,255,.05) inset,0 12px 32px rgba(0,0,0,.35);--sh-pop:0 18px 48px rgba(0,0,0,.55);
--glow:0 0 0 1px rgba(157,140,255,.25),0 8px 40px rgba(157,140,255,.18)}
html{background:var(--bg)}
body{background:radial-gradient(900px 480px at 8% -8%,rgba(157,140,255,.16),transparent 60%),radial-gradient(800px 420px at 100% 0,rgba(63,224,160,.08),transparent 55%),var(--bg);background-attachment:fixed;letter-spacing:.003em}
a{color:#b9adff}
.top{background:rgba(10,14,25,.72);-webkit-backdrop-filter:blur(16px) saturate(1.4);backdrop-filter:blur(16px) saturate(1.4);border-bottom:1px solid var(--line)}
.brand .mark{background:linear-gradient(135deg,#9d8cff,#3fe0a0);color:#07101a;box-shadow:0 4px 18px rgba(157,140,255,.45)}
.nav a:hover,.more>summary:hover{background:rgba(255,255,255,.05);color:#fff}
.nav a[aria-current=page]{color:#fff;border-bottom-color:#9d8cff;box-shadow:0 10px 18px -12px rgba(157,140,255,.9)}
.more .pop,.menu .pop{background:#121827;border-color:var(--line)}
.menu>summary,.acct button{background:rgba(255,255,255,.05);color:var(--ink);border-color:var(--line)}
.acct button:hover,.menu .pop a:hover{background:rgba(255,255,255,.1);color:#fff}
.menu .pop a{color:var(--ink)}.menu .pop a[aria-current=page]{background:var(--blue-bg);color:#d8d1ff}
.acct .av{background:linear-gradient(135deg,rgba(157,140,255,.35),rgba(63,224,160,.25));color:#fff}
.strip{background:rgba(255,255,255,.025);border-bottom:1px solid var(--line)}
.strip.stale{background:var(--warn-bg);border-bottom-color:rgba(246,193,90,.35)}.strip.dead{background:var(--neg-bg);border-bottom-color:rgba(255,118,118,.35)}
.card,.kpis{background:linear-gradient(160deg,rgba(255,255,255,.045),rgba(255,255,255,.012) 55%),var(--surface);border:1px solid var(--line);box-shadow:var(--sh)}
.kpis{background:var(--line)}
.kpi{background:linear-gradient(160deg,rgba(157,140,255,.07),rgba(255,255,255,.01) 60%),var(--surface)}
.kpi .v{font-size:clamp(1.35rem,1.1rem + 1vw,1.95rem);background:linear-gradient(180deg,#fff,#c9c3ef);-webkit-background-clip:text;background-clip:text;-webkit-text-fill-color:transparent}
.kpi .v.pos,.kpi .v.neg{-webkit-text-fill-color:currentColor;background:none}
.metric .v{color:#fff}
.card:hover{border-color:rgba(157,140,255,.28)}
h1{font-size:1.6rem;font-weight:720;background:linear-gradient(90deg,#fff,#cfc8ff 70%);-webkit-background-clip:text;background-clip:text;-webkit-text-fill-color:transparent}
.chip{border:1px solid rgba(255,255,255,.08)}
.chip.ok{box-shadow:0 0 14px rgba(63,224,160,.12)}.chip.bad{box-shadow:0 0 14px rgba(255,118,118,.14)}
.alert.warn{background:var(--warn-bg);border-color:rgba(246,193,90,.35);color:#ffe3a6}
.alert.bad{background:var(--neg-bg);border-color:rgba(255,118,118,.35);color:#ffc2c2}
.alert.info{background:var(--blue-bg);border-color:rgba(157,140,255,.3);color:#d9d3ff}
.alert .ic span{color:#0b1020}
.empty{background:rgba(255,255,255,.03);border-color:rgba(255,255,255,.14);color:var(--ink-2)}.empty strong{color:#fff}
tbody tr:hover{background:rgba(157,140,255,.07)}
th{border-bottom-color:var(--line)}
.tag{background:rgba(255,255,255,.08);color:var(--ink-2)}
.ticker{color:#fff;background:rgba(157,140,255,.16);border:1px solid rgba(157,140,255,.3);border-radius:6px;padding:1px 7px}
a.ticker{text-decoration:none}a.ticker:hover{background:rgba(157,140,255,.3)}
.src-box{background:rgba(255,255,255,.04);border-left-color:#8f9ab2}
.ai-box{background:rgba(197,139,255,.08);border-left-color:#c58bff}
input,select{background:#0c1120;color:var(--ink);border-color:rgba(255,255,255,.18)}
input::placeholder{color:var(--ink-3)}
button.btn,.btn{background:linear-gradient(135deg,#8b7bff,#6a5cf0);border-color:transparent;color:#fff;box-shadow:0 6px 22px rgba(106,92,240,.4)}
a.btn.ghost,.btn.ghost{background:rgba(255,255,255,.05);color:#d4ccff;border:1px solid var(--line);box-shadow:none}
.seg{background:rgba(255,255,255,.04);border-color:var(--line)}.seg a{border-right-color:var(--line);color:var(--ink-2)}.seg a:hover{background:rgba(255,255,255,.08)}
.seg a[aria-current=true]{background:linear-gradient(135deg,#8b7bff,#6a5cf0);color:#fff}
summary{color:#b9adff}
.tip rect{fill:#1b2238;stroke:rgba(157,140,255,.4)}
.flow .no{background:linear-gradient(135deg,#9d8cff,#6a5cf0)}
.flow .bars{background:rgba(255,255,255,.06)}
.gauge .gb{background:rgba(255,255,255,.08)}.gauge .gl{background:#fff}
.gf.ok{background:linear-gradient(90deg,#1fb87f,#3fe0a0)}.gf.warn{background:linear-gradient(90deg,#d99a2b,#f6c15a)}.gf.bad{background:linear-gradient(90deg,#e0463f,#ff7676)}
.cand .ev{border-left-color:rgba(157,140,255,.4)}
.idx div{background:rgba(255,255,255,.03);border-color:rgba(255,255,255,.14)}
table.stack tr{background:rgba(255,255,255,.03)}
.footer{border-top-color:var(--line)}
.skip{background:#fff;color:#07101a}
svg text{fill:var(--ink-2)}
svg .ax,svg .xt{fill:var(--ink-3)}
/* chart colours are attributes in the generated SVG; remap them for the dark theme */
svg [fill="#0a7347"]{fill:#3fe0a0}svg [stroke="#0a7347"]{stroke:#3fe0a0}
svg [fill="#b8261f"]{fill:#ff7676}svg [stroke="#b8261f"]{stroke:#ff7676}
svg [fill="#1f4fd1"]{fill:#9d8cff}svg [stroke="#1f4fd1"]{stroke:#9d8cff}
svg [fill="#1b4fb0"]{fill:#9d8cff}svg [stroke="#1b4fb0"]{stroke:#9d8cff}
svg [fill="#2d8f6b"]{fill:#3fe0a0}svg [stroke="#2d8f6b"]{stroke:#3fe0a0}
svg [fill="#c98a12"]{fill:#f6c15a}svg [stroke="#c98a12"]{stroke:#f6c15a}
svg [fill="#7a5aa6"]{fill:#c58bff}svg [stroke="#7a5aa6"]{stroke:#c58bff}
svg [fill="#4a8fb5"]{fill:#59c7f2}svg [stroke="#4a8fb5"]{stroke:#59c7f2}
svg [fill="#a8563f"]{fill:#ff8f6b}svg [stroke="#a8563f"]{stroke:#ff8f6b}
svg [fill="#6b7a8c"]{fill:#8f9ab2}svg [stroke="#6b7a8c"]{stroke:#8f9ab2}
svg [fill="#d13b33"]{fill:#ff7676}svg [stroke="#d13b33"]{stroke:#ff7676}
svg [fill="#c0392b"]{fill:#ff7676}svg [stroke="#c0392b"]{stroke:#ff7676}
svg [fill="#1a9a6b"]{fill:#3fe0a0}svg [stroke="#1a9a6b"]{stroke:#3fe0a0}
svg [fill="#d19a1a"]{fill:#f6c15a}svg [stroke="#d19a1a"]{stroke:#f6c15a}
svg line[stroke="#e6eaf1"]{stroke:rgba(255,255,255,.07)}svg line[stroke="#3e4d64"]{stroke:rgba(255,255,255,.3)}svg line[stroke="#8a97ab"]{stroke:rgba(255,255,255,.35)}
svg [fill="#3e4d64"],svg [fill="#586880"]{fill:#8f9ab2}svg circle[stroke="#fff"]{stroke:#0f1422}
svg polyline{filter:drop-shadow(0 0 6px rgba(63,224,160,.45));stroke-width:2.4;stroke-linejoin:round}
/* ===== MOTION (CSS only; honours reduced-motion) ===== */
@view-transition{navigation:auto}
@media (prefers-reduced-motion:no-preference){
@keyframes rise{from{opacity:0;transform:translateY(14px)}to{opacity:1;transform:none}}
@keyframes grow{from{transform:scaleX(0)}to{transform:scaleX(1)}}
@keyframes pulse{0%,100%{box-shadow:0 0 0 0 rgba(63,224,160,.45)}60%{box-shadow:0 0 0 7px rgba(63,224,160,0)}}
@keyframes sheen{from{background-position:-200% 0}to{background-position:200% 0}}
.content>*{animation:rise .55s cubic-bezier(.2,.7,.2,1) both}
.content>*:nth-child(2){animation-delay:.05s}.content>*:nth-child(3){animation-delay:.1s}.content>*:nth-child(4){animation-delay:.15s}.content>*:nth-child(5){animation-delay:.2s}.content>*:nth-child(n+6){animation-delay:.25s}
.grid>.card{animation:rise .6s cubic-bezier(.2,.7,.2,1) both}.grid>.card:nth-child(2){animation-delay:.08s}.grid>.card:nth-child(3){animation-delay:.16s}
.kpi{animation:rise .6s cubic-bezier(.2,.7,.2,1) both}.kpi:nth-child(2){animation-delay:.05s}.kpi:nth-child(3){animation-delay:.1s}.kpi:nth-child(4){animation-delay:.15s}.kpi:nth-child(n+5){animation-delay:.2s}
.card{transition:transform .25s ease,border-color .25s ease,box-shadow .25s ease}
.card:hover{transform:translateY(-2px);box-shadow:var(--sh),var(--glow)}
.gf,.flow .bars i{transform-origin:left center;animation:grow .9s cubic-bezier(.2,.7,.2,1) both}
.nav a,.btn,button.btn,.seg a,tbody tr{transition:background .18s ease,color .18s ease,box-shadow .18s ease}
.btn:hover,button.btn:hover{box-shadow:0 8px 28px rgba(106,92,240,.6)}
.chip.ok::before{animation:pulse 2.4s infinite}
svg.chart polyline{stroke-dasharray:3000;stroke-dashoffset:3000;animation:draw 1.6s ease .2s forwards}
@keyframes draw{to{stroke-dashoffset:0}}
svg.chart polygon{animation:fade-in 1.2s ease .4s both}
::view-transition-old(root){animation:.18s ease both fade-out}::view-transition-new(root){animation:.28s ease both fade-in}
@keyframes fade-out{to{opacity:0}}@keyframes fade-in{from{opacity:0}}
}
/* ===== EDITORIAL TRADING LAYER: serif display, grain, orange accent, neon candle hero. CSS only (CSP allows no scripts/fonts/data URIs). ===== */
:root{--accent:#ff4500;--accent-2:#ff7a3d;--up:#2dff9a;--down:#ff4d5e;--serif:"Playfair Display","Iowan Old Style","Palatino Linotype",Palatino,Georgia,"Times New Roman",serif;
--bg:#050505;--surface:#0e0e10;--surface-2:#141416;--pos:#2dff9a;--neg:#ff5c6c;--blue:#ff7a3d;--blue-bg:rgba(255,69,0,.13);--focus:#ff7a3d;
--c1:#ff7a3d;--c2:#2dff9a;--c3:#f6c15a;--c4:#c58bff;--c5:#59c7f2;--c6:#ff5c6c;--c7:#8f9ab2;--glow:0 0 0 1px rgba(255,69,0,.35),0 10px 44px rgba(255,69,0,.16)}
body{background:radial-gradient(1000px 520px at 12% -10%,rgba(255,69,0,.14),transparent 60%),radial-gradient(900px 480px at 100% 4%,rgba(45,255,154,.07),transparent 55%),#050505;background-attachment:fixed}
::selection{background:var(--accent);color:#fff}
a{color:#ff9a6b}
h1,h2.serif,.hero h1,.kpi .v,.metric .v{font-family:var(--serif)}
h1{font-weight:500;letter-spacing:-.02em;background:linear-gradient(90deg,#fff,#ffd9c9 70%);-webkit-background-clip:text;background-clip:text;-webkit-text-fill-color:transparent}
.kpi .v{font-weight:500;letter-spacing:-.015em}
.grain{position:fixed;inset:0;z-index:90;pointer-events:none;opacity:.07;mix-blend-mode:overlay;width:100%;height:100%}
.top{background:rgba(5,5,5,.7);border-bottom-color:rgba(255,255,255,.07)}
.brand{font-family:var(--serif);font-size:1.12rem;font-weight:600}
.brand .mark{background:linear-gradient(135deg,#ff4500,#ff9a3d);color:#140700;box-shadow:0 4px 22px rgba(255,69,0,.5)}
.nav a[aria-current=page]{border-bottom-color:var(--accent);box-shadow:0 10px 20px -12px rgba(255,69,0,.9)}
.menu .pop a[aria-current=page]{background:var(--blue-bg);color:#ffc2a6}
button.btn,.btn,.seg a[aria-current=true],.flow .no{background:linear-gradient(135deg,#ff5a1f,#ff4500);box-shadow:0 6px 24px rgba(255,69,0,.4)}
a.btn.ghost,.btn.ghost{background:rgba(255,255,255,.05);color:#ffc2a6;box-shadow:none}
.card,.kpis{background:linear-gradient(160deg,rgba(255,255,255,.04),rgba(255,255,255,.008) 55%),#0c0c0e;border-color:rgba(255,255,255,.08)}
.card:hover{border-color:rgba(255,69,0,.4)}
.kpi{background:linear-gradient(160deg,rgba(255,69,0,.06),rgba(255,255,255,.005) 60%),#0c0c0e}
.ticker{background:rgba(255,69,0,.14);border-color:rgba(255,69,0,.35)}a.ticker:hover{background:rgba(255,69,0,.3)}
.alert.info{background:rgba(255,69,0,.1);border-color:rgba(255,69,0,.3);color:#ffd2bd}
svg .ax{font-family:var(--font)}
/* hero */
.hero{position:relative;overflow:hidden;border:1px solid rgba(255,255,255,.08);border-radius:28px;padding:clamp(28px,5vw,64px) clamp(20px,4vw,56px) clamp(28px,4vw,48px);margin-bottom:var(--sp5);background:#060606;isolation:isolate}
.hero .art{position:absolute;inset:0;z-index:-1;width:100%;height:100%;opacity:1}
.hero::after{content:"";position:absolute;inset:0;z-index:-1;background:linear-gradient(180deg,rgba(5,5,5,0) 45%,rgba(5,5,5,.8) 100%),radial-gradient(55% 90% at 18% 38%,rgba(5,5,5,.78),transparent 72%)}
.hero .eyebrow{font:600 .72rem/1 var(--mono);letter-spacing:.22em;text-transform:uppercase;color:rgba(255,255,255,.55);display:flex;gap:14px;align-items:center;flex-wrap:wrap}
.hero .eyebrow i{display:inline-block;width:1px;height:12px;background:rgba(255,255,255,.25)}
.hero h1{font-size:clamp(2.4rem,1.2rem + 5vw,5rem);line-height:1.04;margin:18px 0 8px;font-weight:500;max-width:14ch;-webkit-text-fill-color:transparent;text-shadow:none}
.hero h1 em{font-style:italic;font-weight:400}
.hero p.lead{max-width:46ch;color:rgba(255,235,225,.78);font-size:clamp(.95rem,.9rem + .3vw,1.12rem);font-weight:300;line-height:1.6;margin:0 0 26px}
.hero .big{display:flex;flex-wrap:wrap;gap:10px 34px;align-items:flex-end}
.hero .big .n{font:500 clamp(2rem,1.4rem + 2.6vw,3.6rem)/1 var(--serif);letter-spacing:-.02em;color:#fff}
.hero .big .k{display:block;font:600 .68rem/1.4 var(--font);letter-spacing:.16em;text-transform:uppercase;color:rgba(255,255,255,.5);margin-bottom:6px}
.hero .big .d{font-size:.92rem;font-weight:600;margin-top:6px}
.hero .cap{position:absolute;right:18px;bottom:10px;font:.62rem var(--mono);letter-spacing:.12em;text-transform:uppercase;color:rgba(255,255,255,.28)}
.glass{background:rgba(255,255,255,.05);border:1px solid rgba(255,255,255,.14);-webkit-backdrop-filter:blur(8px);backdrop-filter:blur(8px)}
.hero .pill{display:inline-flex;align-items:center;gap:8px;padding:7px 14px;border-radius:999px;font:600 .72rem/1 var(--font);letter-spacing:.16em;text-transform:uppercase;color:rgba(255,255,255,.85);text-decoration:none;margin-top:22px}
.hero .pill:hover{background:rgba(255,69,0,.18);border-color:rgba(255,69,0,.5)}
.hero .candle-up{fill:var(--up);stroke:var(--up)}.hero .candle-dn{fill:var(--down);stroke:var(--down)}
.hero .art g.c{filter:drop-shadow(0 0 5px currentColor)}
.hero .art .gridl{stroke:rgba(255,255,255,.06)}
.hero .art .trace{fill:none;stroke:var(--up);stroke-width:1.6;opacity:.7;filter:drop-shadow(0 0 6px rgba(45,255,154,.7))}
@media (prefers-reduced-motion:no-preference){
@keyframes drift{from{transform:translateX(0)}to{transform:translateX(-4%)}}
@keyframes flick{0%,100%{opacity:1}50%{opacity:.55}}
.hero .art{animation:drift 26s ease-in-out infinite alternate;width:108%}
.hero .art g.c:nth-child(3n){animation:flick 4.2s ease-in-out infinite}.hero .art g.c:nth-child(5n){animation:flick 6.1s ease-in-out .8s infinite}
.hero .eyebrow,.hero h1,.hero p.lead,.hero .big,.hero .pill{animation:rise .9s cubic-bezier(.22,1,.36,1) both}
.hero h1{animation-delay:.08s}.hero p.lead{animation-delay:.2s}.hero .big{animation-delay:.32s}.hero .pill{animation-delay:.44s}
}
@supports (animation-timeline:view()){@media (prefers-reduced-motion:no-preference){
@keyframes scrollin{from{opacity:0;transform:translateY(36px) scale(.985)}to{opacity:1;transform:none}}
.grid>.card,.mt>.card,.mt>.kpis{animation:scrollin linear both;animation-timeline:view();animation-range:entry 0% cover 28%}
.hero{animation:herofade linear both;animation-timeline:view();animation-range:exit 0% exit 100%}
@keyframes herofade{to{opacity:.35;transform:translateY(24px)}}
}}
@media (max-width:620px){.hero .art{opacity:.5}.hero{border-radius:20px}.hero .cap{display:none}.hero h1{max-width:none}}
/* ===== HEADER / STATUS STRIP POLISH (compact, calm, professional on phones and tablets) ===== */
.chip.info{background:rgba(255,255,255,.06);color:#d9d9de;border-color:rgba(255,255,255,.12)}
.chip.info::before{background:#9aa0ad}
.strip .chips{gap:6px}
.acct button,.menu>summary{border-radius:999px;font-weight:600;letter-spacing:.01em}
.menu>summary::before{content:"";width:14px;height:10px;border-top:2px solid currentColor;border-bottom:2px solid currentColor;background:linear-gradient(currentColor,currentColor) center/100% 2px no-repeat;flex:none}
@media (max-width:900px){
.bar{height:56px}
.brand{font-size:1rem;min-width:0}.brand span:last-child{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.menu{margin-left:auto}.acct{margin-left:0}
.strip .in{padding:8px 14px;gap:6px 10px;justify-content:flex-start}
.strip .clock{width:100%;font-size:.76rem;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;color:var(--ink-3)}
.strip .clock b,.strip .clock strong{color:var(--ink-2)}
.strip .chips{gap:5px}
.strip .chip{font-size:.68rem;padding:1px 8px;line-height:1.55}
.strip .chip::before{width:6px;height:6px}
}
@media (max-width:420px){.brand small{display:none}.acct button{padding:5px 11px;font-size:.8rem}}
/* ===== DEPTH LAYER: 5D-style numbers (extruded, tilting, glowing) + digit rain and rising gold line in the hero. CSS only. ===== */
.kpi .v,.hero .big .n,.metric .v{display:inline-block;color:#fff;transform-origin:50% 60%;-webkit-text-fill-color:currentColor;background:none;
text-shadow:0 1px 0 #cfd0d8,0 2px 0 #b5b6c0,0 3px 0 #9b9ca8,0 4px 0 #81828f,0 5px 0 #676874,0 6px 0 #4d4e59,0 7px 6px rgba(0,0,0,.55),0 14px 22px rgba(0,0,0,.45),0 0 26px rgba(255,255,255,.12)}
.kpi .v.pos,.hero .n.pos,.metric .v.pos{color:#c9ffe3;text-shadow:0 1px 0 #66f2b0,0 2px 0 #2fd486,0 3px 0 #22b36f,0 4px 0 #18925a,0 5px 0 #106f44,0 6px 0 #0a4f31,0 7px 6px rgba(0,0,0,.55),0 14px 24px rgba(0,0,0,.45),0 0 30px rgba(45,255,154,.38)}
.kpi .v.neg,.hero .n.neg,.metric .v.neg{color:#ffd3d8;text-shadow:0 1px 0 #ff8b97,0 2px 0 #ee5566,0 3px 0 #cc3a4a,0 4px 0 #a82c3a,0 5px 0 #801f2b,0 6px 0 #5a141d,0 7px 6px rgba(0,0,0,.55),0 14px 24px rgba(0,0,0,.45),0 0 30px rgba(255,77,94,.38)}
.kpi,.hero .big>div{perspective:700px}
.kpi .v,.hero .big .n{transform:rotateX(14deg) rotateY(-8deg);transition:transform .45s cubic-bezier(.2,.7,.2,1),text-shadow .45s}
.kpi:hover .v,.hero .big>div:hover .n{transform:rotateX(4deg) rotateY(0deg) translateZ(14px) scale(1.04)}
.hero .big .n{font-size:clamp(2.2rem,1.5rem + 3vw,4.2rem)}
.hero .rains{position:absolute;inset:0;z-index:-1;overflow:hidden;perspective:500px;pointer-events:none}
.rain{position:absolute;inset:-40% 0 -40% 0}
.rain span{position:absolute;top:0;font:600 1rem/1.9 var(--mono);color:#35e6a0;white-space:nowrap;text-align:center;transform:translateX(-50%)}
.rain.far span{font-size:.62rem;opacity:.16;filter:blur(1.2px)}
.rain.mid span{font-size:.86rem;opacity:.26;filter:blur(.4px)}
.rain.near span{font-size:1.5rem;opacity:.34;filter:blur(2px);color:#ff8a4a}
.hero .arrow{position:absolute;inset:0;z-index:-1;width:100%;height:100%;pointer-events:none;filter:drop-shadow(0 0 10px rgba(255,138,42,.9)) drop-shadow(0 0 28px rgba(255,69,0,.55))}
.arrow .rise{fill:none;stroke:url(#gold);stroke-width:5;stroke-linecap:round;stroke-linejoin:round;stroke-dasharray:1;stroke-dashoffset:0}
.arrow .tip{fill:#ffe29a}
@media (prefers-reduced-motion:no-preference){
@keyframes fall{from{transform:translate(-50%,-30%)}to{transform:translate(-50%,30%)}}
@keyframes drawarrow{0%{stroke-dashoffset:1;opacity:1}62%{stroke-dashoffset:0;opacity:1}88%{stroke-dashoffset:0;opacity:1}100%{stroke-dashoffset:0;opacity:0}}
@keyframes tipin{0%,58%{opacity:0;transform:translate(-30px,28px)}66%{opacity:1;transform:none}88%{opacity:1}100%{opacity:0}}
@keyframes bob{0%,100%{transform:rotateX(14deg) rotateY(-8deg) translateY(0)}50%{transform:rotateX(10deg) rotateY(-3deg) translateY(-3px)}}
.rain span{animation-name:fall;animation-timing-function:linear;animation-iteration-count:infinite}
.rain.near span{animation-direction:alternate}
.arrow .rise{animation:drawarrow 7s cubic-bezier(.5,0,.2,1) infinite}
.arrow .tip{animation:tipin 7s ease-out infinite}
.kpi .v,.hero .big .n{animation:bob 6s ease-in-out infinite}
.kpi:hover .v,.hero .big>div:hover .n{animation:none}
.kpi:nth-child(2n) .v{animation-delay:-1.5s}.kpi:nth-child(3n) .v{animation-delay:-3s}
}
@media (prefers-reduced-motion:reduce){.arrow .rise{stroke-dashoffset:0}.kpi .v,.hero .big .n{transform:rotateX(10deg) rotateY(-5deg)}}
@media (max-width:620px){.rain.near{display:none}.hero .arrow{opacity:.7}.kpi .v{text-shadow:0 1px 0 #b5b6c0,0 2px 0 #81828f,0 3px 0 #4d4e59,0 5px 8px rgba(0,0,0,.5)}.kpi .v.pos{text-shadow:0 1px 0 #2fd486,0 2px 0 #18925a,0 3px 0 #0a4f31,0 5px 8px rgba(0,0,0,.5),0 0 18px rgba(45,255,154,.3)}.kpi .v.neg{text-shadow:0 1px 0 #ee5566,0 2px 0 #a82c3a,0 3px 0 #5a141d,0 5px 8px rgba(0,0,0,.5),0 0 18px rgba(255,77,94,.3)}}
/* ===== NAV BREAKPOINT: collapse to the Menu button before the links can collide with the account block ===== */
@media (min-width:1501px){.nav a,.more>summary{padding:0 9px}.acct .who span{display:none}}
@media (max-width:1500px){.nav{display:none}.menu{display:block;margin-left:auto}.acct{margin-left:0}.brand small{display:block}}
@media (max-width:900px){.brand small{display:none}}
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
        cells = "".join('<td%s data-label="%s">%s</td>' % (' class="n"' if columns[i][2] else "", esc(columns[i][1]), c) for i, c in enumerate(r))
        body.append("<tr>%s</tr>" % cells)
    cap = "<caption>%s</caption>" % esc(caption) if caption else ""
    return '<div class="wrap" tabindex="0" role="region" aria-label="%s"><table class="stack">%s<thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>' % (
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
def page_head(title: str, lead: str = "", right: str = "") -> str:
    return '<div class="pagehead"><div><h1>%s</h1>%s</div><div>%s</div></div>' % (esc(title), "<p>%s</p>" % esc(lead) if lead else "", right)


def candle_art(n: int = 46, w: int = 1200, h: int = 420) -> str:
    """Decorative candlestick artwork. Deterministic pseudo-random shapes, NOT market data (the page says so)."""
    s, x, price, out, tr = 7, 0.0, h * 0.58, [], []
    step = w / n
    for _ in range(n):
        s = (s * 1103515245 + 12345) & 0x7FFFFFFF
        mv = ((s % 1000) / 1000.0 - 0.52) * 46
        o = price
        c = max(h * 0.18, min(h * 0.86, price + mv))
        s = (s * 1103515245 + 12345) & 0x7FFFFFFF
        hi = max(o, c) + (s % 26) + 4
        lo = min(o, c) - ((s >> 8) % 26) - 4
        up = c <= o
        cls = "candle-up" if up else "candle-dn"
        cx = x + step / 2
        bw = step * 0.5
        out.append('<g class="c" style="color:%s"><line x1="%.1f" x2="%.1f" y1="%.1f" y2="%.1f" class="%s" stroke-width="1.4"/><rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" class="%s" rx="1.5"/></g>' % (
            "var(--up)" if up else "var(--down)", cx, cx, hi, lo, cls, cx - bw / 2, min(o, c), bw, max(2.0, abs(c - o)), cls))
        tr.append("%.1f,%.1f" % (cx, c))
        price = c
        x += step
    grid = "".join('<line class="gridl" x1="0" x2="%d" y1="%d" y2="%d"/>' % (w, y, y) for y in range(60, h, 70))
    return ('<svg class="art" viewBox="0 0 %d %d" preserveAspectRatio="xMidYMid slice" aria-hidden="true" focusable="false">%s%s<polyline class="trace" points="%s"/></svg>' % (
        w, h, grid, "".join(out), " ".join(tr)))


def digit_rain() -> str:
    """Decorative drifting digits in three depth layers (far/mid/near). Pure pseudo-random filler, NOT market data."""
    s, layers = 11, []
    for depth, cols, n in (("far", 14, 9), ("mid", 9, 8), ("near", 5, 7)):
        out = []
        for c in range(cols):
            col = []
            for _ in range(n):
                s = (s * 1103515245 + 12345) & 0x7FFFFFFF
                col.append(str(s % 10000 if s % 3 else s % 100))
            out.append('<span style="left:%.1f%%;animation-delay:-%ds;animation-duration:%ds">%s</span>' % (
                (c + 0.5) * 100.0 / cols, s % 40, 26 + (s % 18) + {"far": 22, "mid": 8, "near": 0}[depth], "<br>".join(col)))
        layers.append('<div class="rain %s">%s</div>' % (depth, "".join(out)))
    return '<div class="rains" aria-hidden="true">%s</div>' % "".join(layers)


def rise_arrow() -> str:
    """Decorative glowing rising line with an arrowhead (draws itself on a loop). Not data."""
    return ('<svg class="arrow" viewBox="0 0 1200 420" preserveAspectRatio="xMidYMid slice" aria-hidden="true" focusable="false">'
            '<defs><linearGradient id="gold" x1="0" x2="1" y1="1" y2="0"><stop offset="0" stop-color="#ff4500" stop-opacity="0"/>'
            '<stop offset=".55" stop-color="#ff8a2a"/><stop offset="1" stop-color="#ffe29a"/></linearGradient></defs>'
            '<polyline class="rise" points="40,380 170,330 250,352 380,262 470,292 610,190 700,214 840,112 930,138 1090,36" pathLength="1"/>'
            '<polygon class="tip" points="1090,36 1052,48 1072,72"/></svg>')


def hero(eyebrow: Sequence[str], title_html: str, lead: str, figures: Sequence[Tuple[str, str, str, str]], link: str = "") -> str:
    """Editorial hero band. title_html is built by the caller from literals; figures are (label, value, detail, css-class), pre-escaped."""
    figs = "".join('<div><span class="k">%s</span><span class="n d3 %s">%s</span><div class="d %s">%s</div></div>' % (a, d, b, d, c) for a, b, c, d in figures)
    eb = "<i></i>".join("<span>%s</span>" % esc(e) for e in eyebrow)
    return ('<section class="hero" aria-label="Summary">%s<div class="eyebrow">%s</div><h1>%s</h1><p class="lead">%s</p><div class="big">%s</div>%s'
            '<span class="cap">Decorative artwork, not market data</span></section>') % (
        digit_rain() + candle_art() + rise_arrow(), eb, title_html, esc(lead), figs, link)


# ---- new chart + component code (spliced into ui_kit.py) ----------------------------------------------------------
_UID = [0]


def _uid(p: str = "c") -> str:
    _UID[0] += 1
    return "%s%d" % (p, _UID[0])


POS_HEX, NEG_HEX, FLAT_HEX = "#0a7347", "#b8261f", "#1f4fd1"


def _tick_time(ts: datetime, span_s: float) -> str:
    t = ts.astimezone(cal.NY)
    return t.strftime("%H:%M") if span_s <= 36 * 3600 else t.strftime("%d %b")


def line_chart(series: List[Tuple[datetime, Decimal]], base: Optional[Decimal], label: str, scale: Decimal = D(1),
               base_label: str = "start", fmt: Any = None, refs: Sequence[Tuple[Decimal, str]] = (), colour: Optional[str] = None) -> str:
    """Time-series line with axes, reference lines and CSS-only hover tooltips. Real readings only; `refs` are (value, label) in display units."""
    fmt = fmt or money
    if len(series) < 2:
        return empty_state("Not enough history to draw a line", "Need at least two readings. %s reading%s so far; none are invented." % (
            len(series), "" if len(series) == 1 else "s"))
    vals = [v * scale for _, v in series]
    b = base * scale if base is not None else None
    extra = ([b] if b is not None else []) + [r[0] for r in refs]
    lo, hi = min(vals + extra), max(vals + extra)
    flat = max(vals) == min(vals)
    span = (hi - lo) or max(abs(hi) * D("0.002"), D(1))
    pad = span * D("0.14")
    lo, hi = lo - pad, hi + pad
    W, H, L, R, T, B = 640, 300, 84, 22, 18, 38
    t0, t1 = series[0][0].timestamp(), series[-1][0].timestamp()
    tspan = (t1 - t0) or 1

    def X(ts: datetime) -> float:
        return L + (ts.timestamp() - t0) / tspan * (W - L - R)

    def Y(v: Decimal) -> float:
        return T + float((hi - v) / (hi - lo)) * (H - T - B)
    ref_base = b if b is not None else vals[0]
    col = colour or (POS_HEX if vals[-1] > ref_base else NEG_HEX if vals[-1] < ref_base else FLAT_HEX)
    uid = _uid("lc")
    pts = " ".join("%.1f,%.1f" % (X(ts), Y(v * scale)) for ts, v in series)
    area = "%.1f,%.1f %s %.1f,%.1f" % (X(series[0][0]), H - B, pts, X(series[-1][0]), H - B)
    summary = "%s from %s to %s over %d readings; lowest %s, highest %s%s. The vertical axis is zoomed to this range and does not start at zero.%s" % (
        label, fmt(vals[0]), fmt(vals[-1]), len(vals), fmt(min(vals)), fmt(max(vals)),
        "; %s value %s" % (base_label, fmt(b)) if b is not None else "", " Every reading is identical, so the line is flat." if flat else "")
    grid = []
    for i in range(5):
        v = lo + (hi - lo) * D(i) / D(4)
        grid.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="#e6eaf1"/><text class="ax" x="%d" y="%.1f" font-size="12" fill="#586880" text-anchor="end">%s</text>' % (L, W - R, Y(v), Y(v), L - 10, Y(v) + 4, esc(fmt(v))))
    xt = []
    for i in range(5):
        ts = datetime.fromtimestamp(t0 + tspan * i / 4, series[0][0].tzinfo)
        xt.append('<text class="ax xt%s" x="%.1f" y="%d" font-size="12" fill="#586880" text-anchor="%s">%s</text>' % (
            " opt" if i % 2 else "", L + (W - L - R) * i / 4, H - 12, "start" if i == 0 else ("end" if i == 4 else "middle"), esc(_tick_time(ts, tspan))))
    reflines = []
    for rv, rl in ([(b, "%s %s" % (base_label, fmt(b)))] if b is not None else []) + [(r[0], "%s %s" % (r[1], fmt(r[0]))) for r in refs]:
        reflines.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="#3e4d64" stroke-width="1.2" stroke-dasharray="5 4"/><text class="ax" x="%d" y="%.1f" font-size="12" fill="#3e4d64">%s</text>' % (
            L, W - R, Y(rv), Y(rv), L + 6, Y(rv) - 6, esc(rl)))
    step = max(1, len(series) // 70)
    idx = list(range(0, len(series), step))
    if idx[-1] != len(series) - 1:
        idx.append(len(series) - 1)
    bw = (W - L - R) / max(len(idx) - 1, 1)
    hover = []
    for j, i in enumerate(idx):
        ts, v = series[i][0], series[i][1] * scale
        px, py = X(ts), Y(v)
        d_txt = ""
        if b is not None and b:
            d_txt = "%s%s (%s%.2f%%) vs %s" % ("+" if v - b >= 0 else "-", fmt(abs(v - b)), "+" if v - b >= 0 else "-", abs(float((v - b) / b * 100)), base_label)
        tw, th = 196, 62 if d_txt else 44
        tx = px + 12 if px + 12 + tw <= W - R else px - 12 - tw
        ty = T + 4
        hover.append('<g class="pt" aria-hidden="true"><rect class="hit" x="%.1f" y="%d" width="%.1f" height="%d"/><line class="guide" x1="%.1f" x2="%.1f" y1="%d" y2="%d" stroke="#8a97ab" stroke-dasharray="3 3"/>'
                     '<circle class="dot" cx="%.1f" cy="%.1f" r="5" fill="%s" stroke="#fff" stroke-width="2"/><g class="tip"><rect x="%.1f" y="%d" width="%d" height="%d" rx="6"/>'
                     '<text class="tm" x="%.1f" y="%d" font-size="12">%s</text><text class="tv" x="%.1f" y="%d" font-size="15">%s</text>%s</g></g>' % (
                         px - bw / 2, T, bw, H - T - B, px, px, T, H - B, px, py, col, tx, ty, tw, th, tx + 10, ty + 18, esc(fts(ts.isoformat())), tx + 10, ty + 38, esc(fmt(v)),
                         ('<text class="tm" x="%.1f" y="%d" font-size="11.5">%s</text>' % (tx + 10, ty + 54, esc(d_txt))) if d_txt else ""))
    lastp = series[-1]
    endpt = '<circle cx="%.1f" cy="%.1f" r="4.5" fill="%s" stroke="#fff" stroke-width="2"/>' % (X(lastp[0]), Y(lastp[1] * scale), col)
    svg = ('<svg class="chart" viewBox="0 0 %d %d" role="img" aria-labelledby="%s-t %s-d"><title id="%s-t">%s over time</title><desc id="%s-d">%s</desc>'
           '<defs><linearGradient id="%s-g" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="%s" stop-opacity=".16"/><stop offset="1" stop-color="%s" stop-opacity="0"/></linearGradient></defs>%s%s'
           '<polygon points="%s" fill="url(#%s-g)"/><polyline points="%s" fill="none" stroke="%s" stroke-width="2.4" stroke-linejoin="round" stroke-linecap="round"/>%s%s%s</svg>') % (
        W, H, uid, uid, uid, esc(label), uid, esc(summary), uid, col, col, "".join(grid), "".join(reflines), area, uid, pts, col, endpt, "".join(hover), "".join(xt))
    rng = "%s to %s" % (fts(series[0][0].isoformat()), fts(series[-1][0].isoformat()))
    flat_note = ('<p class="small"><strong>No recorded movement.</strong> Every reading equals %s, so the line is flat because nothing changed, not because data is missing.</p>' % esc(fmt(vals[0]))) if flat else ""
    rows = [(fts(ts.isoformat()), fmt(v * scale)) for ts, v in series[:: max(1, len(series) // 30)]]
    return svg + flat_note + '<p class="small">Range shown: %s. %d readings recorded. Hover a point for the exact time and value.</p>' % (esc(rng), len(series)) + _table_alt(summary, ("Time", "Value"), rows)


def sparkline(values: Sequence[Decimal], label: str, fmt: Any = None) -> str:
    """Tiny trend line, drawn only when there are at least 3 real readings."""
    fmt = fmt or money
    if len(values) < 3:
        return ""
    vs = list(values)[-40:]
    lo, hi = min(vs), max(vs)
    W, H = 84, 30
    rng = (hi - lo) or D(1)
    pts = " ".join("%.1f,%.1f" % (2 + i * (W - 4) / (len(vs) - 1), 3 + float((hi - v) / rng) * (H - 6) if hi != lo else H / 2) for i, v in enumerate(vs))
    col = POS_HEX if vs[-1] > vs[0] else NEG_HEX if vs[-1] < vs[0] else "#8a97ab"
    return '<svg viewBox="0 0 %d %d" role="img" aria-label="%s: %d readings, from %s to %s"><polyline points="%s" fill="none" stroke="%s" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round"/></svg>' % (
        W, H, esc(label), len(vs), esc(fmt(vs[0])), esc(fmt(vs[-1])), pts, col)


def kpi_strip(cells: Sequence[Dict[str, Any]]) -> str:
    out = []
    for c in cells:
        d = '<div class="d %s">%s</div>' % (c.get("cls", ""), c["detail"]) if c.get("detail") else ""
        out.append('<div class="kpi"><div class="k">%s</div><div class="row"><div class="v num %s">%s</div>%s</div>%s</div>' % (esc(c["label"]), c.get("cls", ""), c["value"], c.get("spark", ""), d))
    return '<section class="kpis" aria-label="Key figures">%s</section>' % "".join(out)


def seg_links(items: Sequence[Tuple[str, str, bool]], label: str) -> str:
    """items: (href, text, current). Plain links (no script); the current one is marked."""
    return '<nav class="seg" aria-label="%s">%s</nav>' % (esc(label), "".join('<a href="%s"%s>%s</a>' % (esc(h), ' aria-current="true"' if cur else "", esc(t)) for h, t, cur in items))


def gauge(label: str, value: Optional[Decimal], limit: Decimal, kind: str = "max", unit: str = "%", scale_max: Optional[Decimal] = None, calc: str = "", note: str = "") -> str:
    """Limit gauge. kind="max": the value must stay at or below the limit. kind="min": it must stay at or above it (cash reserve).
    Shows value, limit, headroom and a state that is never colour alone. Unknown stays unknown."""
    lim_txt = ("Maximum " if kind == "max" else "Minimum ") + "{:.2f}{}".format(limit, unit)
    calc_html = '<details><summary>How this is calculated</summary><p class="small">%s</p></details>' % esc(calc) if calc else ""
    if value is None:
        return ('<div class="gauge"><div class="gh"><strong>%s</strong>%s</div><div class="gv"><span>%s</span><span>Current <b>unknown</b></span></div><div class="gb" aria-hidden="true"></div>'
                '<div class="small">%s</div>%s</div>') % (esc(label), chip("idle", "Unknown"), esc(lim_txt), esc(note or "No data yet, so no value is shown."), calc_html)
    top = scale_max or max(limit * D("1.6"), value * D("1.1"), D(1))
    w = float(min(value / top, D(1)) * 100)
    lp = float(min(limit / top, D(1)) * 100)
    if kind == "max":
        state = "bad" if value > limit else ("warn" if value >= limit * D("0.8") else "ok")
        room = limit - value
        head = ("Headroom %.2f pts" % room) if room >= 0 else ("Over the limit by %.2f pts" % -room)
        zone = '<div class="gz" style="left:%.1f%%;right:0"></div>' % lp
    else:
        state = "bad" if value < limit else ("warn" if value < limit * D("1.2") else "ok")
        room = value - limit
        head = ("Buffer above minimum %.2f pts" % room) if room >= 0 else ("Short of the minimum by %.2f pts" % -room)
        zone = '<div class="gz" style="left:0;width:%.1f%%"></div>' % lp
    word = {"ok": "Within limit", "warn": "Close to limit", "bad": "Breached"}[state]
    return ('<div class="gauge"><div class="gh"><strong>%s</strong>%s</div><div class="gv"><span>Current <b class="num">%s%s</b></span><span>%s</span><span>%s</span></div>'
            '<div class="gb" role="meter" aria-label="%s" aria-valuemin="0" aria-valuemax="%s" aria-valuenow="%s" aria-valuetext="%s">%s<div class="gf %s" style="width:%.1f%%"></div><div class="gl" style="left:%.1f%%" title="%s"></div></div>'
            '<div class="gs"><span>0%s</span><span>%s</span></div><div class="small">%s</div>%s</div>') % (
        esc(label), chip({"ok": "ok", "warn": "warn", "bad": "bad"}[state], word), "{:.2f}".format(value), esc(unit), esc(lim_txt), esc(head), esc(label), "%.2f" % top, "{:.2f}".format(value),
        esc("%s; %s; %s" % (word, lim_txt, head)), zone, state, w, lp, esc(lim_txt), esc(unit), esc(("%.0f%s" % (top, unit))), esc(note), calc_html)


def hbars(items: Sequence[Tuple[str, Decimal, str]], title: str, empty: str = "No data yet.", colour: str = "#1f4fd1", limit: Optional[Decimal] = None, limit_label: str = "limit") -> str:
    items = [i for i in items if i[1] >= 0]
    if not items or all(i[1] == 0 for i in items):
        return empty_state("Nothing to chart", empty)
    top = max(max(i[1] for i in items), (limit * D("1.25")) if limit else D(0)) or D(1)
    rowh, W, L, RT = 34, 560, 96, 70
    H = rowh * len(items) + 26
    out = []
    for n, (lab, val, txt) in enumerate(items):
        y = 6 + n * rowh
        bw = float(val / top) * (W - L - RT)
        over = limit is not None and val > limit
        out.append('<text class="ax" x="%d" y="%d" font-size="13" font-weight="650" fill="#0b1b33" text-anchor="end">%s</text><rect x="%d" y="%d" width="%.1f" height="20" rx="4" fill="%s"><title>%s: %s</title></rect>'
                   '<text class="ax" x="%.1f" y="%d" font-size="13" fill="%s">%s%s</text>' % (L - 10, y + 15, esc(lab[:14]), L, y + 1, max(bw, 2), "#b8261f" if over else colour, esc(lab), esc(txt), L + bw + 8, y + 15, "#b8261f" if over else "#3e4d64", esc(txt), " (over limit)" if over else ""))
    if limit is not None:
        lx = L + float(limit / top) * (W - L - RT)
        out.append('<line x1="%.1f" x2="%.1f" y1="2" y2="%d" stroke="#0b1b33" stroke-width="1.6" stroke-dasharray="5 4"/><text class="ax" x="%.1f" y="%d" font-size="12" font-weight="650" fill="#0b1b33" text-anchor="middle">%s</text>' % (lx, lx, H - 20, lx, H - 4, esc(limit_label)))
    desc = "; ".join("%s %s" % (lab, txt) for lab, _, txt in items) + ("; %s" % limit_label if limit is not None else "")
    return ('<svg class="chart" viewBox="0 0 %d %d" role="img" aria-label="%s"><desc>%s</desc>%s</svg>' % (W, H, esc(title), esc(desc), "".join(out))
            + _table_alt(title, ("Item", "Value"), [(lab, txt) for lab, _, txt in items]))


def funnel_chart(stages: Sequence[Dict[str, Any]]) -> str:
    """Numbered decision flow. stages: label, hint, n_in, n_pass, n_rej, n_wait, reasons. Pure HTML/CSS with a table alternative."""
    if not stages:
        return empty_state("No pipeline data", "Nothing to show.")
    note = empty_state("No news has entered the pipeline yet", "Every count below is a real zero, not an estimate.") if stages[0]["n_in"] == 0 else ""
    top = max(s["n_in"] for s in stages) or 1
    out = []
    for i, s in enumerate(stages, 1):
        wp, wr, ww = (s["n_pass"] / top * 100, s["n_rej"] / top * 100, s["n_wait"] / top * 100)
        reasons = ", ".join("%s ×%d" % (k.replace("_", " "), v) for k, v in sorted(s["reasons"].items(), key=lambda kv: -kv[1])[:4])
        hint = '<span>%s</span>' % esc(s["hint"]) if s.get("hint") else ""
        side = '<span class="pos">%d rejected</span>' % s["n_rej"] if False else ""
        out.append('<div class="st"><span class="no">%d</span><div class="nm"><strong>%s</strong>%s</div>'
                   '<div class="bars" role="img" aria-label="%s: %d in, %d passed, %d rejected, %d waiting"><i style="width:%.2f%%;background:var(--c2)" title="Passed %d"></i><i style="width:%.2f%%;background:#d13b33" title="Rejected %d"></i><i style="width:%.2f%%;background:var(--c3)" title="Awaiting %d"></i></div>'
                   '<div class="cnt"><b>%d</b> <span>of %d &middot; <span class="neg" style="display:inline">%d rejected</span>%s</span></div>%s</div>' % (
                       i, esc(s["label"]), hint, esc(s["label"]), s["n_in"], s["n_pass"], s["n_rej"], s["n_wait"], wp, s["n_pass"], wr, s["n_rej"], ww, s["n_wait"],
                       s["n_pass"], s["n_in"], s["n_rej"], (" &middot; %d waiting" % s["n_wait"]) if s["n_wait"] else "",
                       ('<div class="why">Why: %s</div>' % esc(reasons)) if reasons else ""))
    lg = legend([("var(--c2)", "Passed this stage"), ("#d13b33", "Rejected at this stage"), ("var(--c3)", "Awaiting a decision")])
    tbl = _table_alt("News-to-trade decision pipeline", ("Stage", "In", "Passed", "Rejected", "Awaiting", "Rejection reasons"),
                     [(s["label"], str(s["n_in"]), str(s["n_pass"]), str(s["n_rej"]), str(s["n_wait"]), ", ".join("%s x%d" % kv for kv in sorted(s["reasons"].items(), key=lambda kv: -kv[1]))) for s in stages])
    return note + '<div class="flow">%s</div>%s%s' % ("".join(out), lg, tbl)


def shell(title: str, body: str, nav: Sequence[Tuple[str, str, str]], active: str, who: str, role_label: str,
          topbar_html: str, sub: str = "", signout: bool = True, strip_kind: str = "") -> str:
    """nav: (href, label, key). Keys "anand" and "family" go under a Views menu. Returns a full HTML document."""
    link = lambda h, lab, k: '<a href="%s"%s>%s</a>' % (esc(h), ' aria-current="page"' if k == active else "", esc(lab))
    primary = [n for n in nav if n[2] not in ("anand", "family")]
    secondary = [n for n in nav if n[2] in ("anand", "family")]
    nav_html = "".join(link(*n) for n in primary)
    more = ('<details class="more"><summary>Views</summary><div class="pop">%s</div></details>' % "".join(link(*n) for n in secondary)) if secondary else ""
    menu = '<details class="menu"><summary>Menu</summary><div class="pop" role="navigation" aria-label="Sections">%s</div></details>' % "".join(link(*n) for n in nav)
    out = '<form method="post" action="/logout" style="margin:0"><button type="submit">Sign out</button></form>' if signout else ""
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<meta name="color-scheme" content="light"><title>%s – Anchorline Capital</title><style>%s</style></head><body>'
            '<svg class="grain" aria-hidden="true" focusable="false"><filter id="gn"><feTurbulence type="fractalNoise" baseFrequency=".8" numOctaves="2" stitchTiles="stitch"/></filter><rect width="100%%" height="100%%" filter="url(#gn)"/></svg>'
            '<a class="skip" href="#main">Skip to content</a>'
            '<header class="top"><div class="bar"><a class="brand" href="/"><span class="mark" aria-hidden="true">⚓</span><span>Anchorline Capital<small>Paper-trading pilot</small></span></a>%s'
            '<nav class="nav" aria-label="Sections">%s%s</nav>'
            '<div class="acct"><span class="av" aria-hidden="true">%s</span><div class="who"><strong>%s</strong><span>%s</span></div>%s</div></div></header>'
            '<div class="strip %s" role="region" aria-label="System status"><div class="in">%s</div></div>'
            '<main id="main" class="content">%s</main>'
            '<div class="footer">Paper-trading pilot with pretend money in an Alpaca paper account. A learning exercise, not investment advice. '
            'Read-only dashboard: nothing on these pages can place, change or cancel an order or change a policy.%s</div></body></html>') % (
        esc(title), CSS, menu, nav_html, more, esc((who or "?")[:1].upper()), esc(who), esc(role_label), out, esc(strip_kind), topbar_html, body, (" " + esc(sub)) if sub else "")
