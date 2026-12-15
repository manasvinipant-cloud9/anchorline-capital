from datetime import date, datetime, timezone

from anchorline.sessions import SessionState, pilot_sessions, session_status

UTC = timezone.utc


def test_dec_14_is_missed_not_backfilled():
    s = session_status(date(2026, 12, 14), datetime(2026, 12, 15, 12, 0, tzinfo=UTC))
    assert s.state == SessionState.MISSED
    assert s.reason == "system not yet deployed"
    assert s.trading_activity_allowed is False


def test_states_through_the_day():
    d = date(2026, 12, 15)
    assert session_status(d, datetime(2026, 12, 15, 12, 0, tzinfo=UTC)).state == SessionState.UPCOMING
    assert session_status(d, datetime(2026, 12, 15, 15, 0, tzinfo=UTC)).state == SessionState.OPEN
    assert session_status(d, datetime(2026, 12, 15, 21, 0, tzinfo=UTC)).state == SessionState.CLOSED


def test_non_pilot_day():
    assert session_status(date(2026, 12, 19), datetime(2026, 12, 15, tzinfo=UTC)).state == SessionState.NOT_A_SESSION
    assert session_status(date(2026, 12, 11), datetime(2026, 12, 15, tzinfo=UTC)).state == SessionState.NOT_A_SESSION


def test_pilot_sessions_listing():
    ps = pilot_sessions(datetime(2026, 12, 15, 15, 0, tzinfo=UTC))
    assert [p.date.day for p in ps] == [14, 15, 16, 17, 18]
    assert [p.state for p in ps][:3] == [SessionState.MISSED, SessionState.OPEN, SessionState.UPCOMING]
