# UI/UX QA report

Date: 16 Dec 2026. Branch `ui/redesign` (worktree `anchorline-ui`), Python 3.9.6. All visual checks ran on **synthetic demo data** only (`scripts/ui_demo.py`), never on the real database.

## Headline

- Full test suite on the branch: **466 passed, 0 failed, 0 skipped** (448 existing + 18 new). Run after the last code change.
- Secret scanner (`scripts/secret_scan.py`, working tree and git history): **95 files, 29 commits, 0 findings.** Run before the docs and the commit; re-run after commit (see "Pending").
- **Deployment: NOT updated.** Nothing was pushed, merged or deployed. The live site, worker, entries flag, Vercel settings, ingest secrets and publish schedule are unchanged.

## What changed and what was preserved

Changed: the dashboard presentation and navigation (six sections, drill-downs, filters, charts, role views, states). See `UI_UX_IMPLEMENTATION.md`.

Preserved (verified by the unchanged existing tests and by the new tests): authentication and cookies, role matrix, family isolation, rate-limited login, CSP and security headers, no scripts, escaping of untrusted text, read-only behaviour, the strings the old tests lock, snapshot signing/sanitisation (`test_snapshot.py` passes), and every policy value (0.70 threshold, 10% cap, 5% reserve, 3-session hold, 18 Dec liquidation). No trading code, worker, schedule or recipient was edited.

## One regression caught and fixed

The first full run failed `test_phase_c.py::test_dashboard_shows_versions_sources_and_email_audit_without_bodies`: the redesign had moved "Policy versions" off `/karthik`. The product was fixed (the Karthik audit ledger shows it again, in the old "10 to 5" wording, and the Risk page keeps the fuller table). The test was not changed.

Other defects found by visual inspection and fixed: black bars from a wrong chart argument; "1E+1%" from Decimal normalisation; KPI digits wrapping on narrow screens; threshold label overlapping a bar; a no-quote candidate wrongly shown as eligible; date cells wrapping; a generic "No rows" box in empty tables; the deadline timeline and a status chip pushing the page 19px wider than a 390px screen (both fixed, re-measured clean).

## Automated tests (new, all passing)

Every page opens for Karthik and has no `<script`; Anand reaches summary pages only; Family is confined to its own view and its page links nowhere else; unauthenticated requests redirect to login; bad ids return 404; sort/filter parameters are whitelisted, capped and escaped; no POST form except sign-out and no trading words; an empty database renders every page; an internal failure gives a 503 with no internals; cash plus invested equals equity and unrealised P&L is exact on a FakeBroker position; unknown cost stays "UNKNOWN"; the four health notions are separate; stale data is flagged; the market page invents no index or sector; charts have role, description, caption and table fallback; skip link, landmark and `lang` are present.

## Visual inspection (built-in browser, synthetic data)

| Inspected by screenshot | Result |
|---|---|
| Sign-in (desktop and 390px) | OK |
| Overview, Karthik, 1440 and mobile | OK after fixes |
| Portfolio, AI Decisions, Risk & Compliance (full state) | OK after fixes |
| System Monitor, Market & News (full state) | OK |
| Family view (1440) | OK; labelled illustrative |
| Empty state: Overview, Portfolio, AI Decisions | Honest "n/a" and explanations; no zeros invented |

## Screen sizes

Horizontal-overflow measurement (`scrollWidth` vs `clientWidth`) on every page, after fixes:

| Width | Pages measured | Result |
|---|---|---|
| 1440 | Overview, Portfolio, Decisions, Risk, System | no overflow |
| 1280 | same five | no overflow |
| 1024 | all 11 routes | no overflow |
| 768 | all 11 routes | no overflow |
| 390 | all 11 routes | no overflow (two pages overflowed by 19px before the fix) |
| 375 | all 11 routes | no overflow |

Browser console: the only errors were from my own earlier script trying `fetch` against the CSP; the pages themselves logged none.

## Accessibility

Computed contrast for the token pairs: lowest text pair 4.86:1, all at or above 4.5:1. Structure (skip link, `main` landmark, `lang`, table captions, chart `desc`) is covered by tests. Status is shown with text or icon as well as colour. **Not done:** screen-reader run, real keyboard Tab-through, browser zoom to 200%, forced-colours mode. Treat WCAG 2.2 AA as "designed for", not certified.

## Not verified (be aware)

- Anand's executive page and the detail pages (position, news item, candidate) were checked for overflow and role access, but I did not look at them in screenshots.
- Stale and database-down demo states were covered by automated tests, not by screenshots.
- Real Vercel snapshot hosting was not exercised with the new pages; only the existing snapshot tests ran. The hosted copy needs one look after deployment.
- No real keyboard-only walkthrough, no print preview, no Safari or Firefox pass.

## Pending / needs approval

1. Commit on `ui/redesign` (done locally if the commit line below says so); re-run the secret scan on the committed tree.
2. **Merging into `build/phase-a-local`, pushing to GitHub, and the Vercel deployment all need the owner's approval.** Deploying changes the live environment, so I have not done it. Suggested order: merge after the pilot's 18 Dec close (the worker restarts at 19:50 IST and the running web process would need a restart to pick up new code); publish, then open each page once on the hosted URL.
3. Tidy the unused imports in `dashboard.py`.
4. Decide whether 15 Dec should appear as "NOT RUN" in code (documents say so; code shows "closed").
