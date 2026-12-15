# Requirements (from brief.txt, authoritative)

| ID | Requirement | Code | Test | Status |
|---|---|---|---|---|
| R1 | Alpaca PAPER only; fail closed on live endpoint/key | `config.py` | `test_config_guard.py` | DONE-VERIFIED (local); paper host and `PK` key prefix are unverified against Alpaca docs |
| R2 | Sessions 14-18 Dec 2026, exchange calendar, ET with IST display | `calendar_xnys.py`, `pilot.py` | `test_calendar.py` | DONE-VERIFIED (local); holiday table needs check vs nyse.com |
| R3 | Sell within 3 trading days, entry session = day 1, capped at 18 Dec | `holding_deadline_session` | `test_calendar.py` | DONE-VERIFIED (local) |
| R4 | No stock > 10%; cash never exhausted | `policy.py`, `risk.py` | `test_risk.py` | DONE-VERIFIED vs FakeBroker; order lifecycle integration PENDING |
| R5 | Each entry has a news event, written reason, accessible link | - | - | PENDING |
| R6 | >= 20 completed trades target; never lower threshold to reach it | - | - | PENDING |
| R7 | Learn source weights after closed trades | - | - | PENDING |
| R8 | Daily pre-open report to squad_1@pg27.mesaschool.co at 19:30 IST | `report_time` only | `test_calendar.py` | PENDING |
| R9 | Authenticated condition changes from same address, prospective | - | - | PENDING |
| R10 | Dashboard: Karthik / one family / Anand | - | - | PENDING |
| R11 | Live URL + GitHub URL; keys only via faculty form | - | - | PENDING |
| R13 | Broker port, FakeBroker with fault injection, Alpaca paper adapter (read-only by default), read-only check script | `broker.py`, `fake_broker.py`, `alpaca_paper.py`, `scripts/check_paper_readonly.py` | `test_fake_broker.py`, `test_alpaca_adapter.py` | DONE-VERIFIED vs fake; live Alpaca PENDING |
| R12 | Missed session reported truthfully, no backfill | `sessions.py` | `test_sessions.py` | DONE-VERIFIED (local) |

## Deviations and assumptions
- `ANCHORLINE_BUILD_PLAN.md` was not available; built from brief, SKILL, engineering and acceptance files.
- Local dev uses Python 3.9 (3.12 not installed). Code avoids 3.10+ syntax; target remains 3.12 for deployment.
- Local dev DB will be SQLite; deployment DB will be Neon Postgres.
- Submission deadline in the brief was 13 Dec EoD; extension is the user's report, to be disclosed to faculty.
