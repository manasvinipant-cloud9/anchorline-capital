from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum
from typing import List, Optional

from . import calendar_xnys as cal
from .pilot import MISSED_SESSIONS, PILOT_END, PILOT_START


class SessionState(str, Enum):
    MISSED = "missed"
    UPCOMING = "upcoming"
    OPEN = "open"
    CLOSED = "closed"
    NOT_A_SESSION = "not_a_session"


@dataclass(frozen=True)
class SessionStatus:
    date: date
    state: SessionState
    reason: Optional[str] = None

    @property
    def trading_activity_allowed(self) -> bool:
        return self.state == SessionState.OPEN


def session_status(d: date, now: datetime) -> SessionStatus:
    if not (PILOT_START <= d <= PILOT_END) or not cal.is_session(d):
        return SessionStatus(d, SessionState.NOT_A_SESSION)
    if d in MISSED_SESSIONS:
        return SessionStatus(d, SessionState.MISSED, MISSED_SESSIONS[d])
    if now < cal.session_open(d):
        return SessionStatus(d, SessionState.UPCOMING)
    if now < cal.session_close(d):
        return SessionStatus(d, SessionState.OPEN)
    return SessionStatus(d, SessionState.CLOSED)


def pilot_sessions(now: datetime) -> List[SessionStatus]:
    return [session_status(d, now) for d in cal.sessions_between(PILOT_START, PILOT_END)]
