# Evidence ledger

Every claim below is either backed by a command you can re-run or is marked PENDING / UNVERIFIED. Nothing here was observed on a real broker, mailbox, news feed, LLM provider or host.

## Verified locally (re-run to confirm)
| Claim | Evidence |
|---|---|
| 419 automated tests pass (Python 3.9.6, fakes only) | `.venv/bin/pytest -q` |
| No secret-looking value in the working tree or any commit | `.venv/bin/python scripts/secret_scan.py` (0 findings; the scanner masks values) |
| Clean install works and the web process starts from the Procfile command | `pip install .` in a fresh venv; `/healthz` 200, `/karthik` without credentials 303, `/docs` 404 |
| Worker survives `kill -9` and a new worker takes over (lease epoch 1 -> 2, schedule persisted, reconcile first) | Manual run recorded in `docs/TEST_RESULTS.md` (fake broker: proves lease/schedule logic, not Alpaca) |
| Dashboards render at desktop and 375 px | Viewed in the built-in browser on a DEMO database (deleted afterward; not pilot data) |
| Key guards are load-bearing | Mutation checks: breaking each of the following makes tests fail: evidence-verbatim check, link probe, score threshold, private-IP block, family isolation, role check, HTML escaping, stale warning, login rate limit, cookie expiry, immutable-email refusal, no-op dedupe, atomic policy apply, operator-only entries switch, learning replay guard, neutral-until-3, pending-order revalidation, unknown-cost-as-zero, flat-claim logic, entry cancel at pilot end, header sanitising, recipient validation |
| Bugs found and fixed by testing | Listed in `docs/TEST_RESULTS.md` (e.g. stale-fill cancel bug, non-leader intent persisted, backdated report for the missed day, `8E+1` quantity, parser gaps, double-escaped labels) |

## Observed live on 15 Dec 2026 (read-only, user's own paper keys; no order placed)
| Claim | Evidence |
|---|---|
| Paper endpoint, key format and guard work | `scripts/check_paper_readonly.py`: account ACTIVE, equity 100000, cash 100000, 0 positions, 0 open orders, broker clock 08:43 ET, market closed |
| Market-data fields match the adapter | Snapshot/latest-quote/asset responses for AAPL: `latestQuote.ap/bp/t`, `latestTrade.p`, `prevDailyBar.c/v/vw`, assets `status/tradable/class` (feed=iex) |
| IEX quotes are often unusable pre-open | Same run: MSFT/GOOGL/JPM quotes stamped 21:00 UTC (stale) with 9-10% spreads; NVDA/META/TSLA no valid quote. The risk engine's quote-age/spread limits therefore refuse those entries. During the session this should improve, but it is NOT verified, and the consolidated (SIP) feed may need a paid plan |

## Observed live on 15 Dec 2026 (news path, read-only)
| Claim | Evidence |
|---|---|
| EDGAR field names and company_tickers layout match the code | 8 watchlist tickers resolved to CIKs; 14-day poll parsed 7 real 8-K filings with public Archive URLs (item labels, acceptance times, 3-6k characters of text each) |
| A real bug was found and fixed | JPMorgan's submissions index exceeded the 1 MB fetch limit and was truncated (unparseable). Index files now use an 8 MB limit and a truncated index is never parsed |
| Gemini extraction works on a real filing | One NVIDIA 8-K: HTTP 200 after retrying a temporary 503; output passed the verbatim-evidence validator (`management`, `negative`, materiality 0.85). A negative event is correctly NOT bought (long-only). Quality across many filings is untested; the filing contents were read as given and not independently checked |

### Hosted dashboard on Vercel, 16 Dec 2026
| Claim | Evidence |
|---|---|
| Public link | https://anchorline-pilot-mesa-pers1.vercel.app (login page HTTP 200 without any Vercel account; Vercel Authentication switched off by the owner on 16 Dec) |
| It shows live pilot data | The Mac uploads a signed, redacted copy of the worker database every 5 min; `/snapshot-status` reported `has_snapshot: true`; the Karthik page showed the snapshot banner and the $100,000 equity |
| Role isolation on the live site | Each token opens only its own page (others 403); Karthik opens all three by design; a wrong token gets 401; no secret strings on the page |
| Redaction | Email bodies, subjects, report bodies and recipients are removed before upload (tests; 8 guards mutation-checked) |
| Known limits | Data is up to 5 min old and shows a red STALE banner if the Mac stops publishing for 15 min. The worker itself still runs on the user's Mac, not on Vercel. Checked from the same Mac and network only: opening it from a second device/network is PENDING. Free Blob tier allows ~2,000 uploads/month (about 288/day at this rate): stop the publisher after the pilot |

### Local run, 16 Dec 2026 (worker + web on the user's Mac, entries OFF)
| Claim | Evidence |
|---|---|
| Worker and dashboard start with real paper keys, mailbox, EDGAR+RSS, Gemini | `/readyz` 200; jobs cycle, policy, email_poll, outbox, entries, news_poll, signals all `ok` |
| First live news sweep | `EdgarSource polled=8 accepted=7 rejected=1; RssSource polled=2 accepted=2`; 10 stored events |
| Kill and restart resumes | Worker stopped and restarted; `/readyz` 200 again; outbox still 1 row (no duplicate report) |
| Late report | On first start the worker sent one `[TEST]` report for 15 Dec to the test address (catch-up of the missed 19:30 slot, test recipient only, not faculty). 15 Dec trading remains NOT RUN |
| Mac sleep/closing the lid | Mitigated with `caffeinate`; not durable. A laptop is not a host |
| Dashboard reachable by faculty | NO: bound to localhost only |

### Mailbox, 16 Dec 2026 (read-only so far)
| Claim | Evidence |
|---|---|
| IMAP login to the dedicated Gmail account works | Inbox listed read-only; 1 message (Google's own welcome mail) |
| Provider authentication header format | The message carries `Authentication-Results: mx.google.com; dkim=pass ...`; `MAIL_TRUSTED_AUTHSERV_ID=mx.google.com` set from this real header |
| Our poller handles a real message | One scratch-DB poll: 1 new, ignored (automated sender), nothing authenticated or quarantined wrongly |
| NOT yet verified | SMTP send; a genuine `squad_1@` message passing DKIM/DMARC alignment (only the faculty address can produce one); that a forged `From` is quarantined with real Gmail headers |

### News-path live run, 16 Dec 2026 (scratch database, nothing bought)
| Claim | Evidence |
|---|---|
| Whole chain works on real data | Alpaca universe (8,421 tradable NASDAQ/NYSE names) -> EDGAR filing -> ticker map -> Gemini -> evidence check -> stored signal (JPM 8-K, `neutral_event`, not bought) |
| Watchlist of 98 large caps resolves | All 98 tickers resolved to CIKs; one sweep took 92 s and found 8 real 8-Ks from the previous day |
| PR Newswire adds little for large caps | 20 live releases, 0 matched a tradable issuer exactly (small/foreign issuers). Kept as a low-cost extra |
| Realistic volume | About 8 filings a day across 98 names, most of them officer changes or Reg FD notices, few price-moving. Reaching 20 completed trades in the 3 remaining sessions is UNLIKELY and is not promised; the 0.70 threshold is not lowered |
| Known limit | The EDGAR sweep blocks the worker's job loop for ~90 s every 10 minutes (jobs run one after another), delaying the 60 s exit cycle by that much; not yet moved to its own thread |

## PENDING (needs something I do not have or must not do)
| Item | Why pending |
|---|---|
| Deployment, live dashboard URL, outside-device check | No host chosen; nothing deployed |
| GitHub repository | Private repo created and pushed on 15 Dec 2026 (https://github.com/manasvinipant-cloud9/anchorline-capital, default branch `main`). `.env` is not tracked; the history scan was clean before the push. Faculty need access: make it public or add them, a decision still open |
| Alpaca order placement and fills | Read-only connectivity is now VERIFIED (below). No order has ever been placed with the real adapter: submit/cancel/fill field handling is verified only against FakeBroker and recorded Alpaca-shaped fixtures |
| Real news source and LLM provider | Chosen: SEC EDGAR 8-K filings (free, official, stable URLs) and an LLM behind a provider-neutral port: Gemini (`gemini-3.5-flash-lite`, the user's key; ONE live check on 15 Dec 2026 returned HTTP 200 with the expected shape and usage fields; `gemini-3.8-flash` returned 503 "high demand") or Claude (`LLM_PROVIDER=anthropic`). Gemini free-tier content may be used by Google to improve its products; only public SEC filing text is sent. EDGAR field names and `company_tickers.json` layout are from memory (the SEC pages do not list them); the SDK call was checked only for signature (`output_config` accepted by anthropic 0.125.0) and against a fake client |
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
