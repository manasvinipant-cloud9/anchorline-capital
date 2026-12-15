# Test results

## 15 Dec 2026, Phase A steps 1-2
Command: `.venv/bin/pytest -q`
Result: 66 passed, 0 failed (Python 3.9.6, local, fixed clocks, no network).
Also run: `scripts/check_paper_readonly.py` with no keys -> REFUSED (exit 2), as intended.

Known gaps: no risk, worker, email, news or dashboard tests yet (not built). AlpacaPaper is tested only against a fake transport; no live paper call has been made, so field names are PENDING verification.

## Red-team log
| Defect | Fix | Retest |
|---|---|---|
| Placeholder assertion (`or True`) in a calendar test would have passed vacuously | Replaced with a real test that stepping past 2026 raises | pass |
