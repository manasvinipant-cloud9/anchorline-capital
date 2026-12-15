# Rubric tracker

Weights are planning assumptions, not faculty numbers. Statuses: DONE-VERIFIED / DONE-UNVERIFIED / PENDING / BLOCKED.
Last updated: 15 Dec 2026, after Phase A step 6.

| # | Criterion | Code path | Test | Status |
|---|---|---|---|---|
| A | Autonomy and uptime | `worker.py`, `web.py`, lease in `store.py` | `test_worker.py`, `test_web.py`, manual crash/takeover run | PARTIAL: DONE-VERIFIED locally; hosted always-on run, Postgres, external URL PENDING |
| B | Rule compliance | `config.py` paper guard, `calendar_xnys.py` deadline math; `broker.py`/`fake_broker.py` fault-injectable broker; `policy.py`, `risk.py`, `lifecycle.py`, `exits.py` | `test_config_guard.py`, `test_calendar.py`, `test_risk.py`, `test_lifecycle.py`, `test_exits.py` | PARTIAL: guard, deadlines, risk gate DONE-VERIFIED (local tests); exit scheduler + deadline breach logging DONE-VERIFIED (local, FakeBroker); worker loop PENDING |
| C | Trade evidence and reasons | - | - | PENDING |
| D | Trade count and judgment | - | - | PENDING |
| E | Source selection and learning | - | - | PENDING |
| F | Adaptation to emailed changes | `mail.py`, `inbound.py` (authentication + quarantine only) | `test_mail_auth.py`, `test_inbound.py` | PARTIAL: authentication/quarantine DONE-VERIFIED (synthetic); typed diff, validator, apply, rebalance, acknowledgement PENDING |
| G | Daily pre-open report | `report.py`, `report_job.py`, `outbox.py` | `test_outbox_report.py` | PARTIAL: DONE-VERIFIED vs fake mailbox, includes written reasons and candidate funnel; real send and cost ledger PENDING |
| H | Dashboard (3 roles) | `dashboard.py` | `test_dashboard.py` | DONE-VERIFIED locally (demo data); live outside-device URL PENDING |
| I | Submission integrity | - | - | PENDING (no GitHub remote, no host) |
| J | Portfolio performance | outcome, not controllable | - | n/a |

Honesty gate: 14 Dec recorded as missed ("system not yet deployed") in `pilot.py`, surfaced by `sessions.py`. Nothing backfilled.
