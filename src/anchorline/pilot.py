from __future__ import annotations

from datetime import date

PILOT_START = date(2026, 12, 14)
PILOT_END = date(2026, 12, 18)
IMMUTABLE_MAX_HOLD_SESSIONS = 3  # entry session counts as day 1
HARD_CAP_PCT = 10  # no stock above 10% of portfolio value
# Sessions that were missed. Never backfilled.
MISSED_SESSIONS = {date(2026, 12, 14): "system not yet deployed"}
