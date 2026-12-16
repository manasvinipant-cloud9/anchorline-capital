# UI/UX redesign: implementation

Branch `ui/redesign`, built in a separate git worktree so the live tree, the running worker and the deployed site were never touched.

## Information architecture

Six sections: **Overview, Portfolio, Market & News, AI Decisions, Risk & Compliance, System Monitor.**

| Route | Karthik | Anand | Family |
|---|---|---|---|
| `/karthik` (Overview + audit ledger) | yes | no | no |
| `/anand` (Executive summary) | yes | yes | no |
| `/family/{fid}` (illustrative 1/14 view) | yes | no | own only |
| `/portfolio`, `/risk`, `/system` | yes | yes | no |
| `/portfolio/position/{id}` | yes | no | no |
| `/market`, `/market/news/{id}` | yes | no | no |
| `/decisions`, `/decisions/{id}` | yes | no | no |

Authorisation is decided on the server for every route. Menus only hide what a role cannot open; hiding is not the control. Unknown or non-numeric ids return 404; a role without access returns 403 with no data from other roles.

## Code layout

| File | Job |
|---|---|
| `src/anchorline/ui_kit.py` (new) | Design tokens and CSS, formatters, components (cards, chips, tables, meters, alerts, empty/error states), SVG charts, page shell |
| `src/anchorline/ui_data.py` (new) | View models only: portfolio maths, pipeline stages, score buckets, risk, system health, attention list. No HTML, no writes |
| `src/anchorline/ui_pages.py` (new) | One renderer per page and the per-role context/navigation |
| `src/anchorline/dashboard.py` (edited) | Routes, auth, cookies, rate limit, `collect()` are unchanged. Old renderers removed; routes call the new pages. Any render error becomes a calm 503 page with no internals |
| `scripts/ui_demo.py` (new) | Local demo on **synthetic** data (fresh temp database via FakeBroker, tickers DEMO1 to DEMO4, binds 127.0.0.1). States: `full`, `empty`, `stale`, `down`. Never reads the real database and never published |
| `tests/test_ui_redesign.py` (new) | 18 additive tests (see QA report). No existing test was edited |

## Design system

Warm off-white page, white cards, navy ink, one restrained blue, muted green and red, amber for warnings. Tabular numerals for money. Every status chip carries an icon or text as well as colour. Contrast of the token pairs was computed: text pairs 4.86 to 15.85 (all above 4.5:1). Focus ring, skip link, reduced-motion and print styles are in the CSS. Breakpoints at 980px (sidebar becomes a pill nav) and 560px.

## Charts (all inline SVG, no library, no JavaScript)

Equity line, cash vs invested, allocation donut (cash drawn neutral grey), decision funnel, signal-score histogram with the 0.70 threshold marked, rejection breakdown, trades per day, realised vs unrealised, position-weight bars, limit-utilisation meters, holding-deadline timeline, snapshot freshness timeline, news-ingestion activity. Each has a `<title>` tooltip per mark, a `<desc>`, and a "Show the chart as a table" panel with a caption. A chart with too little data shows an explanation instead of a drawing.

## Interactions without JavaScript

The strict CSP (`default-src 'none'`) forbids scripts, so interaction is links, `<details>`, and GET forms. Filters (ticker, status, P&L sign, source, date range) and sorting use query parameters. Sort keys are whitelisted; unknown values are ignored; at most 12 parameters of 40 characters are read.

## Decisions on wording

A candidate is shown as **Filled** only if a buy fill exists. Passed scoring without a fill is "Passed scoring". A non-risk gate holds it as "Awaiting review / market data". A risk gate shows "Blocked by risk rule". A decision is not a trade.

## Four health notions

System Monitor shows dashboard availability, snapshot freshness, worker health and broker connectivity as separate cards with their own thresholds (worker ok under 90 s, stale over 300 s; snapshot ok under 600 s, stale over 900 s). Broker connectivity states that it is inferred.

## Known limits

- No index, sector or benchmark data (shown as unavailable, never estimated).
- Freshness timeline uses snapshots; heartbeat history is not stored.
- Unused imports remain in `dashboard.py` from the old renderers (harmless, to tidy).
- The "Family" view is an equal 1/14 split, labelled illustrative on the page.
