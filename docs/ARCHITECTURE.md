# Architecture

```
 clock / news / mailbox / Karthik's emails
            |
   +--------v---------+       reads/writes        +-------------------+
   |  WORKER (one,    |<------------------------->|  DATABASE         |
   |  lease-elected)  |                           |  (SQLite local;   |
   |  jobs: cycle,    |                           |  Postgres PENDING)|
   |  email_poll,     |                           +---------^---------+
   |  policy, outbox, |                                     | read-only
   |  learning,       |   orders      +---------+     +-----+--------+
   |  daily_report,   +-------------->| Alpaca  |     | WEB (FastAPI)|
   |  final_report    |  (PAPER only) | paper   |     | dashboards,  |
   +--------+---------+               +---------+     | /healthz     |
            | email                                   +--------------+
            v
     SMTP/IMAP mailbox
```

## Rules the structure enforces
- **One writer.** Only the worker holding the DB lease (with a fencing epoch) may submit orders; `web.py` imports no execution code (an AST test enforces it). The web process can only read, plus sign-in/sign-out.
- **Broker is truth.** Every order intent is persisted first with a deterministic client order id. A timeout is resolved by looking the order up, never by resubmitting. Fills are idempotent by execution id. Unknown broker positions are quarantined, never traded.
- **Deterministic money path.** Sizing uses broker equity and actual cash (not margin), reservations under a lock, a re-check just before submit, and the immutable 10% ceiling. Exits (60-minute pre-close liquidation, escalation ladder, over-cap partial exits) are never blocked by pauses, the circuit breaker or `entries_enabled=false`.
- **LLM proposes, code decides.** The model only extracts structured facts from untrusted article text; its quote must appear verbatim in the article; extra fields are ignored; it never sees secrets and has no path to orders or policy.
- **Untrusted inputs.** News, email bodies and links are data. Links are fetched only through the SSRF guard (https, no private addresses, re-checked per redirect). Email authority comes only from provider authentication results.
- **Honest outputs.** Reports and dashboards are built from the database. Plans are labelled PLANNED, unknown costs UNKNOWN, missed sessions MISSED, stale data is warned, and `accepted` email is never called `delivered`.

## Modules
| Area | Modules |
|---|---|
| Safety & config | `config.py` (paper guard), `pilot.py` (dates, immutables), `policy.py`, `risk.py` |
| Time | `clock.py`, `calendar_xnys.py`, `sessions.py` |
| Broker | `broker.py` (port), `fake_broker.py`, `alpaca_paper.py` |
| State | `store.py`, `news_store.py`, `phasec_store.py` |
| Trading | `lifecycle.py`, `exits.py`, `pipeline.py`, `scoring.py`, `news.py`, `extract.py`, `ssrf.py` |
| Operations | `worker.py`, `finalize.py`, `web.py`, `dashboard.py` |
| Email | `mail.py`, `inbound.py`, `outbox.py`, `report.py`, `report_job.py`, `policy_mail.py` |
| Learning & cost | `learning.py`, `costs.py` |

## Deployment topology (NOT DEPLOYED)
Two long-running processes share one database: `web` and `worker` (see `Procfile`). Constraints found while building:
- SQLite is the only implemented store. It works only if both processes see the same persistent disk. **A host with ephemeral disk loses all pilot state on restart.** The Postgres/Neon swap (the intended target) is **not implemented**; it is the main blocker to a serverless web tier.
- Vercel suits the read-only dashboard but not the always-on worker; the worker needs an always-on host.
- Python 3.12 is the deploy target; the suite has only been run on 3.9.6.

## Known limits
See `docs/EVIDENCE_LEDGER.md` (PENDING / UNVERIFIED items).
