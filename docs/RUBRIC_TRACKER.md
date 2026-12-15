# Rubric tracker

Weights are planning assumptions, not faculty numbers. Statuses: DONE-VERIFIED / DONE-UNVERIFIED / PENDING / BLOCKED.
Last updated: 15 Dec 2026, after Phase A step 5.

| # | Criterion | Code path | Test | Status |
|---|---|---|---|---|
| A | Autonomy and uptime | `worker.py`, `web.py`, lease in `store.py` | `test_worker.py`, `test_web.py`, manual crash/takeover run | PARTIAL: DONE-VERIFIED locally; hosted always-on run, Postgres, external URL PENDING |
| B | Rule compliance | `config.py` paper guard, `calendar_xnys.py` deadline math; `broker.py`/`fake_broker.py` fault-injectable broker; `policy.py`, `risk.py`, `lifecycle.py`, `exits.py` | `test_config_guard.py`, `test_calendar.py`, `test_risk.py`, `test_lifecycle.py`, `test_exits.py` | PARTIAL: guard, deadlines, risk gate DONE-VERIFIED (local tests); exit scheduler + deadline breach logging DONE-VERIFIED (local, FakeBroker); worker loop PENDING |
| C | Trade evidence and reasons | - | - | PENDING |
| D | Trade count and judgment | - | - | PENDING |
| E | Source selection and learning | - | - | PENDING |
| F | Adaptation to emailed changes | - | - | PENDING |
| G | Daily pre-open report | `calendar_xnys.report_time` (09:00 ET = 19:30 IST) only | `test_calendar.py` | PENDING |
| H | Dashboard (3 roles) | - | - | PENDING |
| I | Submission integrity | - | - | PENDING (no GitHub remote, no host) |
| J | Portfolio performance | outcome, not controllable | - | n/a |

Honesty gate: 14 Dec recorded as missed ("system not yet deployed") in `pilot.py`, surfaced by `sessions.py`. Nothing backfilled.
