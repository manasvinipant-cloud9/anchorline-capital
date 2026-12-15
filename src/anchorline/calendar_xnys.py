"""NYSE (XNYS) calendar for the pilot window. Covers calendar year 2026 only.

PENDING VERIFICATION: holiday and early-close tables below were written from
the published NYSE 2026 schedule as recalled; confirm against nyse.com before
relying on dates outside 14-18 Dec 2026.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import List
from zoneinfo import ZoneInfo

from .pilot import IMMUTABLE_MAX_HOLD_SESSIONS, PILOT_END

NY = ZoneInfo("America/New_York")
IST = ZoneInfo("Asia/Kolkata")
UTC = timezone.utc
SUPPORTED_YEAR = 2026

HOLIDAYS = frozenset(
    {
        date(2026, 1, 1),
        date(2026, 1, 19),
        date(2026, 2, 16),
        date(2026, 4, 3),
        date(2026, 5, 25),
        date(2026, 6, 19),
        date(2026, 7, 3),
        date(2026, 9, 7),
        date(2026, 11, 26),
        date(2026, 12, 25),
    }
)
EARLY_CLOSE = {date(2026, 11, 27): time(13, 0), date(2026, 12, 24): time(13, 0)}
OPEN_TIME = time(9, 30)
CLOSE_TIME = time(16, 0)
REPORT_TIME = time(9, 0)


class CalendarError(ValueError):
    pass


def _check(d: date) -> None:
    if d.year != SUPPORTED_YEAR:
        raise CalendarError("calendar only covers %d, got %s" % (SUPPORTED_YEAR, d))


def is_session(d: date) -> bool:
    _check(d)
    return d.weekday() < 5 and d not in HOLIDAYS


def _at(d: date, t: time) -> datetime:
    return datetime.combine(d, t, tzinfo=NY).astimezone(UTC)


def session_open(d: date) -> datetime:
    if not is_session(d):
        raise CalendarError("%s is not a session" % d)
    return _at(d, OPEN_TIME)


def session_close(d: date) -> datetime:
    if not is_session(d):
        raise CalendarError("%s is not a session" % d)
    return _at(d, EARLY_CLOSE.get(d, CLOSE_TIME))


def report_time(d: date) -> datetime:
    """Pre-open report time: 09:00 ET (19:30 IST in December)."""
    _check(d)
    return _at(d, REPORT_TIME)


def to_ist(dt: datetime) -> datetime:
    return dt.astimezone(IST)


def next_session(d: date) -> date:
    n = d + timedelta(days=1)
    while not is_session(n):
        n += timedelta(days=1)
    return n


def sessions_between(start: date, end: date) -> List[date]:
    out, d = [], start
    while d <= end:
        if is_session(d):
            out.append(d)
        d += timedelta(days=1)
    return out


def is_market_open(now: datetime) -> bool:
    d = now.astimezone(NY).date()
    if d.year != SUPPORTED_YEAR or not is_session(d):
        return False
    return session_open(d) <= now < session_close(d)


def holding_deadline_session(
    entry: date, max_days: int = IMMUTABLE_MAX_HOLD_SESSIONS, pilot_end: date = PILOT_END
) -> date:
    """Last session on which the position may still be held (exit by that close).

    The entry session is day 1. The deadline is capped at the pilot end.
    """
    if not 1 <= max_days <= IMMUTABLE_MAX_HOLD_SESSIONS:
        raise CalendarError("max_days must be between 1 and %d" % IMMUTABLE_MAX_HOLD_SESSIONS)
    if not is_session(entry):
        raise CalendarError("entry date %s is not a session" % entry)
    d = entry
    for _ in range(max_days - 1):
        if d >= pilot_end:
            break
        d = next_session(d)
    return min(d, pilot_end)


def liquidation_start(d: date, minutes_before_close: int = 60) -> datetime:
    return session_close(d) - timedelta(minutes=minutes_before_close)
