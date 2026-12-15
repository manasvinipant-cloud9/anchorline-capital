# Anchorline Capital pilot

A news-driven US-equity trading pilot on an Alpaca **paper** account only (pretend money). Learning exercise, not investment advice.

**Status: built and tested locally against fakes. NOT deployed. No real broker, news, LLM or mail connection has been made.** `entries_enabled=false` is the stop-ship default. See `docs/EVIDENCE_LEDGER.md` for exactly what is verified and what is pending.

## What it does
Reads public news, keeps a written, checkable reason for every candidate (verbatim evidence quote, thesis, counter-thesis, score, link), and may enter a long position only if every check passes. It sells within 3 trading days, is flat by the 18 Dec 2026 close, keeps every stock under 10% and never uses margin. It emails a daily pre-open report, applies authenticated policy changes from `squad_1@pg27.mesaschool.co`, learns source reliability from closed trades (bounded, tiny samples), and serves dashboards for Karthik, Anand and one illustrative family.

## Hard rules (immutable, enforced in code and tests)
Paper only (startup fails on a live endpoint or key) | long only, no margin, no extended hours | at most 10% in one stock | sell within 3 sessions, flat by 18 Dec close | every entry has a news link, a written reason and an accessible link | the LLM never places orders, changes policy, runs code or sees secrets | 14 Dec is recorded as a missed session, never backfilled.

## Run the tests
```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt pytest httpx
.venv/bin/pytest -q
.venv/bin/python scripts/secret_scan.py
```

## Docs
`docs/ARCHITECTURE.md` · `docs/POLICY_SCHEMA.md` · `docs/DATA_DICTIONARY.md` · `docs/RUNBOOK.md` · `docs/REQUIREMENTS.md` · `docs/RUBRIC_TRACKER.md` · `docs/TEST_RESULTS.md` · `docs/EVIDENCE_LEDGER.md`

Copy `.env.example` to `.env` for local settings (names only). Never commit real keys.
