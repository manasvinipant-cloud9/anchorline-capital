# UI/UX audit (before the redesign)

Scope: the dashboard that shipped with the pilot (`src/anchorline/dashboard.py`, three role pages: `/karthik`, `/anand`, `/family/{fid}`).
Method: read the code and the existing tests, then rendered every page on synthetic data. Nothing here was measured on the live account.

## What worked and was kept

| Area | Why it stays |
|---|---|
| Server-side authorisation (token, signed cookie, role matrix, family isolation, rate-limited login) | Correct and tested. Untouched. |
| Honest states (no snapshot is not "$0", stale data and dead worker banners, "UNKNOWN" cost, entries-off banner) | Matches the data-integrity rules. Every string the old tests lock is still emitted. |
| Strict CSP, no JavaScript, escaped untrusted text, read-only | Kept. The redesign adds no script. |
| Hosted snapshot mode (signed, sanitised, replay-protected) | The redesign only changes how pages are drawn from a snapshot database. Ingest and signing are unchanged. |

## Problems found

1. **One long page per role.** Karthik's page was a single scroll with about twelve cards and no navigation. Finding "why was this stock rejected" meant reading the whole page.
2. **Little visual evidence.** One equity line and one allocation donut. No funnel, no score distribution, no rejection reasons, no exposure or deadline view, no freshness history.
3. **No drill-down.** A position, candidate or news item could not be opened. Reasons were crammed into a table cell.
4. **No filtering or sorting.** The trade table could not be narrowed by ticker, date, source or outcome.
5. **Health was one badge.** Dashboard availability, snapshot freshness, worker health and broker connectivity were blurred together. They answer four different questions.
6. **Role views differed only by omission.** Anand saw a trimmed copy of Karthik's page. Family saw a different but unrelated layout.
7. **Mobile.** Wide tables forced horizontal page scroll; KPI numbers wrapped digit by digit on narrow screens.
8. **Accessibility gaps.** No skip link, no landmark structure, no visible focus style, status colour carried too much of the meaning in places.
9. **"Decision" wording.** A candidate that passed scoring looked the same as a filled trade. Nothing separated "passed", "awaiting review", "blocked by risk" and "filled".

## Data limits discovered (these shape what can honestly be drawn)

- No market-index feed, no sector data, no benchmark. The redesign shows an explicit "Index data is unavailable" state and no sector breakdown.
- No per-heartbeat history: only the latest worker lease and the snapshot timestamps are stored. The freshness timeline is built from snapshots and says so.
- Broker connectivity is inferred from snapshot age. There is no separate live probe.
- Positions in the snapshot carry only symbol, quantity and price. Average entry comes from recorded fills; if a fill is missing, unrealised P&L is UNKNOWN, not zero.
- On the hosted copy the clock is pinned to the snapshot publish time. A banner shows the true age.
- `pilot.py` lists only 14 Dec as a missed session. 15 Dec "NOT RUN" appears in the documents, but the code shows 15 Dec as closed. Not changed here; flagged for the owner.

## Out of scope by instruction

Strategy and policy values, the entries flag, the worker, schedules, report recipients, Vercel settings, ingest secrets, and the publish schedule were not touched.
