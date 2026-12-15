# Evidence ledger

Every claim below is either backed by a command you can re-run or is marked PENDING / UNVERIFIED. Nothing here was observed on a real broker, mailbox, news feed, LLM provider or host.

## Verified locally (re-run to confirm)
| Claim | Evidence |
|---|---|
| 411 automated tests pass (Python 3.9.6, fakes only) | `.venv/bin/pytest -q` |
| No secret-looking value in the working tree or any commit | `.venv/bin/python scripts/secret_scan.py` (0 findings; the scanner masks values) |
| Clean install works and the web process starts from the Procfile command | `pip install .` in a fresh venv; `/healthz` 200, `/karthik` without credentials 303, `/docs` 404 |
| Worker survives `kill -9` and a new worker takes over (lease epoch 1 -> 2, schedule persisted, reconcile first) | Manual run recorded in `docs/TEST_RESULTS.md` (fake broker: proves lease/schedule logic, not Alpaca) |
| Dashboards render at desktop and 375 px | Viewed in the built-in browser on a DEMO database (deleted afterward; not pilot data) |
| Key guards are load-bearing | Mutation checks: breaking each of the following makes tests fail: evidence-verbatim check, link probe, score threshold, private-IP block, family isolation, role check, HTML escaping, stale warning, login rate limit, cookie expiry, immutable-email refusal, no-op dedupe, atomic policy apply, operator-only entries switch, learning replay guard, neutral-until-3, pending-order revalidation, unknown-cost-as-zero, flat-claim logic, entry cancel at pilot end, header sanitising, recipient validation |
| Bugs found and fixed by testing | Listed in `docs/TEST_RESULTS.md` (e.g. stale-fill cancel bug, non-leader intent persisted, backdated report for the missed day, `8E+1` quantity, parser gaps, double-escaped labels) |

## PENDING (needs something I do not have or must not do)
| Item | Why pending |
|---|---|
| Deployment, live dashboard URL, outside-device check | No host chosen; nothing deployed |
| GitHub repository URL | No remote exists; nothing pushed |
| Alpaca paper connectivity | No keys used. Paper host, `PK` key prefix and API field names are **unverified against Alpaca's docs**; the read-only script refuses to run without keys |
| Real news source and LLM provider | Chosen: SEC EDGAR 8-K filings (free, official, stable URLs) and Claude (`claude-opus-5-5`, low effort) via the official SDK. **Neither has been called live.** EDGAR field names and `company_tickers.json` layout are from memory (the SEC pages do not list them); the SDK call was checked only for signature (`output_config` accepted by anthropic 0.125.0) and against a fake client |
| Entries from news | `EntryEngine` is not wired into the worker and no market-data adapter exists, so the news path logs signals but cannot enter. 8-Ks are issuer disclosures, not independent news; one filing per event limits corroboration |
| Real mailbox: send, receive, provider `Authentication-Results` format and `authserv-id` | No mailbox; header parsing tested on hand-written Gmail-style headers only |
| Any real report, acknowledgement or order | None has been sent or placed. No email has been sent to the faculty address |
| NYSE 2026 holiday/early-close table | Hand-entered, **unverified against nyse.com** |
| Postgres/Neon persistence | Not implemented; SQLite only (needs durable disk) |
| Benchmark-adjusted learning, market-data quotes | No market-data adapter; exits fall back to last price with an audit entry |
| Python 3.12 run | Only 3.9.6 available locally |
| Hosting/LLM/data prices | Unknown, recorded as UNKNOWN (never zero) |
| Stale-email ordering (Date header) | Not compared; an old email arriving late is treated as new |
| Screen-reader testing of dashboards | Markup reviewed only |
| Policy parser vs Karthik's real wording | Only my test phrasings; unreadable wording gets a clarification reply |

## Disclosures that belong in the submission
- 14 Dec 2026 was missed: "system not yet deployed". No activity is backdated.
- The brief's submission deadline was 13 Dec EoD; the extension is the student's report and should be confirmed with faculty.
- `ANCHORLINE_BUILD_PLAN.md` was not available; the build used the brief, SKILL, engineering and acceptance files.
- The persistence layer uses stdlib sqlite3 instead of the suggested SQLAlchemy/Alembic.
- The family dashboard is an **illustrative equal 1/14 split**, not real family balances.
- With no news feed connected the system will make **zero trades**; reaching 20 completed trades is a target, not something the code can promise, and the threshold is never lowered to reach it.

## Commit trail
`git log --oneline` (each phase is one commit with a description; the working tree is clean at the time of writing).
