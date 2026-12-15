# Anchorline Capital pilot

News-driven US-equity trading pilot on an Alpaca **paper** account only. Learning exercise, not investment advice.

Status: Phase A in progress, local only, `entries_enabled=false` (stop-ship default). See `docs/RUBRIC_TRACKER.md`.

## Run tests locally
```bash
python3 -m venv .venv && .venv/bin/pip install pytest
.venv/bin/pytest -q
```

Copy `.env.example` to `.env` for local settings. Never commit real keys.
