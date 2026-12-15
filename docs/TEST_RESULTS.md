# Test results

## 15 Dec 2026, Phase A steps 1-3
Command: `.venv/bin/pytest -q`
Result: 100 passed, 0 failed (Python 3.9.6, local, fixed clocks, no network).
Also run: `scripts/check_paper_readonly.py` with no keys -> REFUSED (exit 2), as intended.

Known gaps: no worker, email, news or dashboard tests yet (not built). AlpacaPaper is tested only against a fake transport; no live paper call has been made, so field names are PENDING verification.

## Red-team log
| Defect | Fix | Retest |
|---|---|---|
| Placeholder assertion (`or True`) in a calendar test would have passed vacuously | Replaced with a real test that stepping past 2026 raises | pass |
| Test expecting a second same-ticker reservation to succeed while the first was held (engine correct, test wrong) | Test now releases both, then re-requests | pass |
| Two tests assumed one over-cap position; MSFT at 80% also breached | Test asserts both exits | pass |
