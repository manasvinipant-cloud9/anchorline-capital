# Requirements (from brief.txt, authoritative)

| ID | Requirement | Code | Test | Status |
|---|---|---|---|---|
| R1 | Alpaca PAPER only; fail closed on live endpoint/key | `config.py` | `test_config_guard.py` | DONE-VERIFIED (local); paper host and `PK` key prefix are unverified against Alpaca docs |
| R2 | Sessions 14-18 Dec 2026, exchange calendar, ET with IST display | `calendar_xnys.py`, `pilot.py` | `test_calendar.py` | DONE-VERIFIED (local); holiday table needs check vs nyse.com |
| R3 | Sell within 3 trading days, entry session = day 1, capped at 18 Dec | `holding_deadline_session` | `test_calendar.py` | DONE-VERIFIED (local) |
| R4 | No stock > 10%; cash never exhausted | `policy.py`, `risk.py` | `test_risk.py` | DONE-VERIFIED vs FakeBroker; order lifecycle integration PENDING |
| R5 | Each entry has a news event, written reason, accessible link | - | - | PENDING |
| R14 | Order lifecycle: intent persisted first, timeout => lookup not resubmit, fills idempotent, unknown positions quarantined, immutable audit | `store.py`, `lifecycle.py` | `test_lifecycle.py` | DONE-VERIFIED vs FakeBroker; SQLite only (Neon swap PENDING) |
| R15 | Exit scheduler: 60-min liquidation on deadline/18 Dec, escalation ladder, overdue + halt breach logging, over-cap rebalance, stop/profit | `exits.py` | `test_exits.py` | DONE-VERIFIED vs FakeBroker; not yet driven by a worker loop |
| R16 | Always-on worker: DB lease with fencing epoch, persisted schedule, restart recovery reconciles broker first, health/readiness, read-only web | `worker.py`, `web.py`, `store.py` (lease, job_state, snapshot) | `test_worker.py`, `test_web.py` + manual local run | DONE-VERIFIED locally (fake broker, SQLite); deployment, Postgres lease semantics, backups PENDING |
| R17 | Daily report: deterministic from DB, plans labelled PLANNED, unknown cost shown as unknown, quiet-day explanation, missed session stated, stale-data and late warnings, idempotent outbox, accepted != delivered | `report.py`, `report_job.py`, `outbox.py`, `mail.py` | `test_outbox_report.py` | DONE-VERIFIED vs FakeMailbox; real send PENDING (no mailbox). Sent to a TEST recipient only; faculty address needs MAIL_ALLOW_FACULTY=true |
| R18 | Inbound control channel: exact-sender + provider DKIM/DMARC check (topmost trusted Authentication-Results), quarantine by default, dedupe, no auto-replies, forwarded/auto-generated/HTML-hidden flags | `mail.py`, `inbound.py` | `test_mail_auth.py`, `test_inbound.py` | DONE-VERIFIED on synthetic mail; applying policy changes + acknowledgements = Phase C; real provider headers PENDING |
| R19 | News -> signal -> entry: SSRF-safe fetch, intake validation, single-ticker mapping (ambiguity rejected), clustering with syndication awareness, strict-JSON extraction with verbatim evidence, transparent scoring (0.70), candidate log with reasons, link probe before entry, thesis-invalidation exit | `ssrf.py`, `news.py`, `extract.py`, `scoring.py`, `pipeline.py`, `news_store.py` | `test_news_pipeline.py` (76 tests) | DONE-VERIFIED vs fixtures; real news source, LLM provider, Alpaca market data and live link fetch PENDING |
| R20 | Dashboards: Karthik full view (every trade, reason, link, funnel, incidents, cost UNKNOWN), Anand summary, one family view (illustrative 1/14); server-side role authz; stale/dead-worker/missed-session warnings; accessible SVG chart + table; mobile; no scripts | `dashboard.py`, `web.py` | `test_dashboard.py` (21 tests) | DONE-VERIFIED locally; live URL from outside the machine PENDING until deploy |
| R21 | Policy by email: exact-sender + provider-authenticated only; deterministic typed parse; ambiguity/conflict/units -> clarification; immutables refused whole; atomic immutable versions (old/new, sender evidence, hash); prospective; pending entries revalidated; over-cap rebalanced; acknowledgement; restart restores last valid; entries switch is operator-only | `policy_mail.py`, `phasec_store.py` | `test_phase_c.py` | DONE-VERIFIED vs fake mailbox; real provider headers and real phrasing PENDING |
| R22 | Learning: predeclared outcome metric, Beta(3,3), fractional primary/corroborating attribution, neutral until 3 obs, bounded 0.7-1.2, idempotent per closed lifecycle, history with before/after + sample count | `learning.py` | `test_phase_c.py` | DONE-VERIFIED; benchmark-adjusted metric PENDING (no market data) |
| R23 | Cost ledger: measured/estimated/unknown, unknown never zero, idempotent refs, documented hosting allocation | `costs.py` | `test_phase_c.py` | DONE-VERIFIED; real provider prices and hosting PENDING |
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
- Persistence uses stdlib sqlite3 (not SQLAlchemy/Alembic as the master prompt suggests) to stay light; swap to Postgres driver at deploy is PENDING.
- Local dev DB will be SQLite; deployment DB will be Neon Postgres.
- Submission deadline in the brief was 13 Dec EoD; extension is the user's report, to be disclosed to faculty.
