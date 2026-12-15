# Rubric tracker

Weights are planning assumptions, not faculty numbers. Statuses: DONE-VERIFIED / DONE-UNVERIFIED / PENDING / BLOCKED.
Last updated: 15 Dec 2026, after Phase A step 6.

| # | Criterion | Code path | Test | Status |
|---|---|---|---|---|
| A | Autonomy and uptime | `worker.py`, `web.py`, lease in `store.py` | `test_worker.py`, `test_web.py`, manual crash/takeover run | PARTIAL: DONE-VERIFIED locally; hosted always-on run, Postgres, external URL PENDING |
| B | Rule compliance | `config.py` paper guard, `calendar_xnys.py` deadline math; `broker.py`/`fake_broker.py` fault-injectable broker; `policy.py`, `risk.py`, `lifecycle.py`, `exits.py` | `test_config_guard.py`, `test_calendar.py`, `test_risk.py`, `test_lifecycle.py`, `test_exits.py` | PARTIAL: guard, deadlines, risk gate DONE-VERIFIED (local tests); exit scheduler + deadline breach logging DONE-VERIFIED (local, FakeBroker); worker loop PENDING |
| C | Trade evidence and reasons | `pipeline.py`, `extract.py`, `news.py`, `ssrf.py`, `report.py`, `dashboard.py` | `test_news_pipeline.py`, `test_dashboard.py` | PARTIAL: DONE-VERIFIED vs fixtures (written reason, verbatim evidence, link probe before entry); real news source and live link check PENDING |
| D | Trade count and judgment | `scoring.py`, candidate log, funnel | `test_news_pipeline.py` | PARTIAL: threshold 0.70 never lowered; no real feed yet, so no real trades or count; at least 20 is a target, not guaranteed |
| E | Source selection and learning | `learning.py`, `scoring.py` (reliability multiplier) | `test_phase_c.py` | PARTIAL: DONE-VERIFIED mechanics (bounded, idempotent, logged); no real sources chosen; weak evidence in 5 days |
| F | Adaptation to emailed changes | `mail.py`, `inbound.py`, `policy_mail.py` | `test_mail_auth.py`, `test_inbound.py`, `test_phase_c.py` | PARTIAL: DONE-VERIFIED vs fake mailbox (authenticate, parse, validate, version, revalidate, rebalance, acknowledge); real provider headers and Karthik's real wording PENDING |
| G | Daily pre-open report | `report.py`, `report_job.py`, `outbox.py` | `test_outbox_report.py` | PARTIAL: DONE-VERIFIED vs fake mailbox, includes written reasons and candidate funnel; real send and cost ledger PENDING |
| H | Dashboard (3 roles) | `dashboard.py` | `test_dashboard.py` | DONE-VERIFIED locally (demo data); live outside-device URL PENDING |
| I | Submission integrity | - | - | PENDING (no GitHub remote, no host) |
| J | Portfolio performance | outcome, not controllable | - | n/a |

Honesty gate: 14 Dec recorded as missed ("system not yet deployed") in `pilot.py`, surfaced by `sessions.py`. Nothing backfilled.
