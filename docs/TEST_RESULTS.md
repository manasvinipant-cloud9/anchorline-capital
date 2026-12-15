# Test results

## 15 Dec 2026, Phase A steps 1-7 and Phases B, C and D
Command: `.venv/bin/pytest -q`
Result: 397 passed, 0 failed (Python 3.9.6, local, fixed clocks, no network).
Also run: `scripts/check_paper_readonly.py` with no keys -> REFUSED (exit 2), as intended.

Known gaps: no policy-email application, acknowledgements, news or dashboard code yet; the SMTP/IMAP adapter (`ImapSmtpMailbox`) has never touched a real mailbox (PENDING); `Authentication-Results` parsing is tested only on hand-written headers in Gmail's format, not on real provider output. AlpacaPaper is tested only against a fake transport; no live paper call has been made, so field names are PENDING verification. Alpaca market-data quotes not built (exits fall back to last price).

## Red-team log
| Defect | Fix | Retest |
|---|---|---|
| Placeholder assertion (`or True`) in a calendar test would have passed vacuously | Replaced with a real test that stepping past 2026 raises | pass |
| Test expecting a second same-ticker reservation to succeed while the first was held (engine correct, test wrong) | Test now releases both, then re-requests | pass |
| Two tests assumed one over-cap position; MSFT at 80% also breached | Test asserts both exits | pass |
| Real bug: `reconcile` handled a terminal (filled) entry order before recording its fills, so a filled trade was marked canceled ("entry_not_filled") | Terminal handling now runs after fills are recorded | pass (caught by exit tests) |
| Real gap: after canceling a live entry order for liquidation, local order state was stale | Exit cycle now reconciles after a cancel | pass |
| Test bypassed the risk engine's own refusal when checking the DB one-active-trade-per-ticker backstop | Test now builds the decision directly | pass |
| Real flaw: a non-leader's `open_trade` persisted an intent row before the lease check, polluting shared state | `require_leader()` now runs first in `open_trade` and before an exit order is planned | pass |
| Real bug: `Decimal(80).normalize()` prints `8E+1`, so a report would have said "x8E+1" | `qs()` quantity formatter | pass |
| Real compliance bug (found by smoke-running the worker): the report schedule included 14 Dec, the missed session, so a restart would have sent a backdated report | `report_due_times()` excludes `MISSED_SESSIONS` | pass (`test_no_report_is_ever_scheduled_for_the_missed_session`) |
| Late catch-up report would not say it was late | Report now carries a "being sent late" note | pass |
| Test expected a sell fill at the limit price; fake fills at market (price improvement) | Expectation corrected to 0 P&L | pass |
| Step 7 mutation check: disabling the verbatim-evidence check, the URL probe, the score threshold or the private-IP block each makes the suite fail | n/a (guards confirmed load-bearing) | pass |
| Phase B mutation check: removing the family-isolation check, the Karthik-role check, HTML escaping, the stale warning, login rate limiting or cookie expiry each makes tests fail | n/a | pass |
| Visual check found "Realized P&amp;amp;L" double-escaped and clipped y-axis labels | Fixed; regression test added | pass |
| Phase C parser bug: "Reduce the cap to 5" (no unit) and "Raise the cap to 15%" were not recognised as cap changes unless the sentence also said "position"/"stock" | Cap branch recognises "cap"/"ceiling" alone | pass |
| Phase C parser bug: a subject line like "Cap change" (no value) raised a false clarification although the body was explicit | Subject lines are context only: they can carry a clear change, never raise a question | pass |
| Phase C mutation check, first pass: two mutants survived (learning replay guard; ambiguity ignored when another change was valid) | Two tests added; both mutants now fail | pass |
| Phase C mutation check: dropping the immutable-refusal rule, no-op dedupe, transaction, operator-only entries switch, neutral-until-3, pending-order revalidation or unknown-cost-as-zero each makes tests fail | n/a | pass |

## Local process check (manual, 15 Dec 2026, BROKER_MODE=fake, SQLite)
- Started `python -m anchorline.worker` and `uvicorn anchorline.web:app_factory`: `/healthz` 200, `/readyz` 200, `/api/status` showed lease epoch 1, a fresh snapshot, the persisted `cycle` job, and 14 Dec as missed.
- `kill -9` on the worker, started a new one: it took over after lease expiry (epoch 2), audit shows `leader_elected` + `recovery_reconciled` for both.
- Caveat: fake mode uses an in-memory broker, so this proves process/lease/schedule behaviour only, not Alpaca connectivity.


## Step 7 notes
- Tests use saved fixtures and a `FakeExtractor`. No real LLM call, news feed, DNS lookup or HTTP fetch has been made. All of those are PENDING.
- `SafeFetcher` re-resolves DNS at connect time, so a DNS-rebinding race is not fully closed (documented in `ssrf.py`).
- Scoring weights are untuned hypotheses; 0.70 is the default threshold and is not lowered to reach a trade count.
- Not yet wired into `worker.main()`: no news source or LLM provider has been chosen, and wiring a fake would look like a working feed. Until then `/api/status` and the report say no news arrived.


## Phase B notes
- Checked in the built-in browser at desktop and 375 px width against a DEMO database seeded from FakeBroker data. Demo values are not pilot data and the file was deleted afterward.
- Access control: role tokens from env only, signed HttpOnly SameSite=Strict cookie (Secure over https), constant-time compare, 5 failures / 5 min per client IP. The per-IP limit is in process memory and resets on restart; behind a proxy the IP may be the proxy's (PENDING: trusted forwarded-for handling at deploy).
- Chart axis text is small at phone width; a table fallback is provided. No screen-reader testing was done (only markup review: roles, captions, scope, focus outlines, contrast chosen by hand).
- Cost per day shows UNKNOWN until the Phase C cost ledger exists.
- The family view is an illustrative equal 1/14 split, labelled as such; there are no real family balances.


## Phase C notes
- The policy-email parser is deterministic and rule-based (no LLM). It understands only the phrasings in `test_phase_c.py`; anything else becomes a clarification request. That is deliberate (a wrong guess would change the policy) but real emails may need rewording. Not tested against any real email from Karthik.
- Acknowledgements go through the outbox to the TEST recipient unless MAIL_ALLOW_FACULTY=true. No real mail has been sent.
- Learning cannot use a benchmark (no market-data adapter yet), so every outcome is stored as `benchmark: unavailable` and uses raw return. With 5 trading days and at most a handful of trades these weights are weak evidence; the multiplier stays neutral until 3 effective observations and is bounded 0.70-1.20.
- Cost ledger: LLM tokens are recorded per call; amounts exist only if LLM_PRICE_* are set (else UNKNOWN with token counts). Hosting is not wired: no host chosen. Nothing is invented.
- Stale-message ordering: emails are processed in arrival (UID) order. An old email arriving late would be applied as a new change; the Date header is not yet compared (PENDING).


## Phase D notes
- Red-team tests (`test_redteam.py`) found one real gap: inbound email subject text flowed into outgoing acknowledgement headers unsanitised (CR/LF header injection would have made sends fail or added headers). Fixed in `Outbox.enqueue` (control characters stripped; recipient must be exactly one plain address).
- Mutation check, first pass: one mutant survived (final report ignoring a still-active local trade when the broker looked empty). Test added; the mutant now fails.
- `scripts/secret_scan.py`: 72 files, 11 commits, 0 findings. Its own fake fixtures carry `# scan:allow`.
- Clean-venv install and the Procfile web command were run once locally; the worker command was not run from the installed package.
- Not tested: Python 3.12; any real provider; a real host.
