# Runbook

Everything here marked **UNVERIFIED** has not been run against a real host or provider.

## Pilot clock (December 2026)
| Event | ET | IST |
|---|---|---|
| Daily pre-open report | 09:00 | 19:30 |
| US open | 09:30 | 20:00 |
| Forced-liquidation window starts on a position's last day | 15:00 | 01:30 (+1 day) |
| US close | 16:00 | 02:30 (+1 day) |
| Final post-pilot report (Fri 18 Dec) | 16:15 | 02:45 Sat 19 Dec |
Session 14 Dec is recorded as MISSED ("system not yet deployed"). It is never backfilled.

## Run locally
```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt pytest httpx
.venv/bin/pytest -q
export PYTHONPATH=src DATABASE_URL=sqlite:///./local.db
BROKER_MODE=fake .venv/bin/python -m anchorline.worker                              # worker, fake broker + fake mail
.venv/bin/uvicorn --factory anchorline.web:app_factory --port 8000                  # web (set DASH_TOKEN_* to open a dashboard)
```
`BROKER_MODE=fake` and `MAIL_MODE=fake` print a banner; nothing real is touched. The local DB file is git-ignored.

## Environment (names only; values live in the host, never in git)
`ALPACA_BASE_URL` (must be the paper host), `ALPACA_KEY_ID` (`PK...`), `ALPACA_SECRET_KEY`, `ALPACA_PAPER=true`, `DATABASE_URL`, `ENTRIES_ENABLED`, `BROKER_MODE`, `MAIL_*`, `DASH_TOKEN_KARTHIK`, `DASH_TOKEN_ANAND`, `DASH_TOKEN_FAMILY_F01`, `DASH_SESSION_SECRET`, `LLM_PRICE_*`, and for the news path `NEWS_ENABLED`, `SEC_USER_AGENT` (`Name contact@email`, required by the SEC), `EDGAR_WATCHLIST` (comma tickers; default is a built-in list of 98 large caps), `RSS_ENABLED` (default true), `RSS_USER_AGENT`, `LLM_PROVIDER` (`gemini` default, or `anthropic`), `GEMINI_API_KEY` / `ANTHROPIC_API_KEY`, `LLM_MODEL` (defaults `gemini-3.5-flash-lite` / `claude-opus-5-5`). Run `scripts/check_llm.py` once to verify the Gemini response shape. With `NEWS_ENABLED=true` the worker refuses to start if `SEC_USER_AGENT` or `ANTHROPIC_API_KEY` is missing. Dashboard tokens must be >= 24 characters; a role with no token stays closed. The paper keys and the mailbox identity go to faculty only through their form, never the repo, dashboard, logs or chat.

## Gates before `ENTRIES_ENABLED=true` (stop-ship default is false)
- [ ] Tests pass on the deploy Python (3.12) and `scripts/secret_scan.py` reports 0 findings.
- [ ] Read-only broker check with the real paper keys passes (`scripts/check_paper_readonly.py`): paper host, account identity, starting state. Verify the paper host, `PK` key prefix and API field names against Alpaca's docs first.
- [ ] Worker and web run on a host with **durable storage**; kill the worker and confirm it resumes (lease takeover, persisted schedule, reconcile first).
- [ ] News path tried once with real credentials on non-trading data: confirm EDGAR field names (`accessionNumber`, `form`, `acceptanceDateTime`, `primaryDocument`, `items`) and `company_tickers.json` layout match what `edgar.py` expects (UNVERIFIED), and that one filing becomes a logged signal with a working link.
- [x] Market-data adapter built and checked read-only against Alpaca (IEX feed; thin/stale quotes cause no-entry by design). In `BROKER_MODE=alpaca` the worker runs an `entries` job, which still does nothing unless `ENTRIES_ENABLED=true`.
- [ ] One supervised first order: with entries enabled and a real candidate, watch the first paper order, fill and exit end to end before leaving it unattended.
- [ ] Mailbox: `MAIL_TRUSTED_AUTHSERV_ID` set from a real received message; a test email round trip to the TEST recipient works; a forged test email is quarantined.
- [ ] Dashboard URL opens from a different device and network; wrong-role access is denied.
- [ ] Only then switch to the faculty recipient (`MAIL_ALLOW_FACULTY=true`) and enable entries. Never send test mail to faculty.

## Hosted dashboard (Vercel snapshot)
Vercel cannot run the worker, so the worker's machine publishes a signed, redacted database copy every 5 minutes and Vercel serves the dashboards from it.
- Vercel project env (sensitive): `DASH_TOKEN_*`, `DASH_SESSION_SECRET`, `INGEST_SECRET`; the Blob token is connected by Vercel. Deploy from `main`.
- On the worker machine: `PUBLISH_URL=https://<project>.vercel.app/ingest` plus the same `INGEST_SECRET` (>= 32 chars) in the environment, then `python scripts/publish_snapshot.py` (standard library only).
- `GET /snapshot-status` shows whether a snapshot exists and when it was published. A red banner on every page means the publisher has been silent for 15 minutes: check the worker machine.
- Stop the publisher after the pilot (free Blob allows about 2,000 uploads a month).

## Kill switches (fast to slow)
1. Set `ENTRIES_ENABLED=false` and restart the worker: no new entries; exits and reconciliation continue.
2. Email "Pause new entries" (from the authorised sender) — same effect, versioned.
3. Stop the worker. Open positions stay open at the broker, so only do this with a plan to exit manually in the Alpaca paper dashboard.

## Incidents
| Signal | Meaning | Action |
|---|---|---|
| `/readyz` 503 `worker_heartbeat_stale` | Worker down or DB unreachable | Restart worker. On restart it reconciles with the broker before doing anything. |
| Dashboard banner "no recent heartbeat" / "data is stale" | Same | Same. Figures are not current until it clears. |
| Incident `deadline_breach` / report "deadline breaches" | A position outlived its deadline (halt, outage) | Check the broker; exits retry every cycle when the market is open. Do not edit the DB. Disclose the breach. |
| Incident `pilot_end_not_flat` | Final reconcile found positions/orders | Final report says so and labels the retry PLANNED. Sell manually in the paper dashboard if the system cannot, and record that it was manual. |
| Incident `email_failed` | Provider rejected 5 times | Check mailbox credentials/provider status; the report is not re-created, re-queue by fixing the cause (the outbox retries are exhausted and no re-queue command exists yet (PENDING): send the report by hand and disclose that). |
| Incident `inbound_unverified_control_email` | Mail claiming to be from the authorised sender failed authentication | Nothing was applied. Review in Karthik's dashboard "Email audit". |
| Quarantined position | Broker holds something this system did not create | Never traded. Investigate in the broker dashboard. |
| Policy email got a "clarification" reply | The parser could not read it exactly | Ask the sender to restate it (see `docs/POLICY_SCHEMA.md`). |

## Deploy / rollback (UNVERIFIED: no host chosen, nothing deployed)
Generic shape for any host that runs a `Procfile`:
```bash
git push <host-remote> main                  # build from requirements.txt / pyproject
<host> run --process web     # uvicorn --factory anchorline.web:app_factory
<host> run --process worker  # python -m anchorline.worker   (exactly one instance; the DB lease also enforces this)
```
Rollback: redeploy the previous commit. Schema is created idempotently on start and is additive, so rolling back code does not drop tables. Policy versions and audit rows are immutable and never rolled back. Take a DB backup before any redeploy during the pilot.

## After the pilot
The final report is sent by the worker at 16:15 ET on 18 Dec after the final reconcile. Keep the worker running until it is accepted and the broker shows flat (the exit manager keeps trying overdue exits when the market reopens).
