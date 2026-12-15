# Test results

## 15 Dec 2026, Phase A steps 1-4
Command: `.venv/bin/pytest -q`
Result: 130 passed, 0 failed (Python 3.9.6, local, fixed clocks, no network).
Also run: `scripts/check_paper_readonly.py` with no keys -> REFUSED (exit 2), as intended.

Known gaps: no worker, scheduler loop, email, news or dashboard tests yet (not built). AlpacaPaper is tested only against a fake transport; no live paper call has been made, so field names are PENDING verification.

## Red-team log
| Defect | Fix | Retest |
|---|---|---|
| Placeholder assertion (`or True`) in a calendar test would have passed vacuously | Replaced with a real test that stepping past 2026 raises | pass |
| Test expecting a second same-ticker reservation to succeed while the first was held (engine correct, test wrong) | Test now releases both, then re-requests | pass |
| Two tests assumed one over-cap position; MSFT at 80% also breached | Test asserts both exits | pass |
| Real bug: `reconcile` handled a terminal (filled) entry order before recording its fills, so a filled trade was marked canceled ("entry_not_filled") | Terminal handling now runs after fills are recorded | pass (caught by exit tests) |
| Real gap: after canceling a live entry order for liquidation, local order state was stale | Exit cycle now reconciles after a cancel | pass |
| Test bypassed the risk engine's own refusal when checking the DB one-active-trade-per-ticker backstop | Test now builds the decision directly | pass |
