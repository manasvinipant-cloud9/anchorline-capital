from datetime import date, datetime, timedelta, timezone

import pytest

from anchorline import calendar_xnys as cal
from anchorline.calendar_xnys import CalendarError

UTC = timezone.utc


def test_pilot_sessions_are_dec_14_to_18():
    got = cal.sessions_between(date(2026, 12, 14), date(2026, 12, 18))
    assert got == [date(2026, 12, d) for d in (14, 15, 16, 17, 18)]


def test_weekend_and_holiday_not_sessions():
    assert not cal.is_session(date(2026, 12, 19))  # Saturday
    assert not cal.is_session(date(2026, 12, 20))  # Sunday
    assert not cal.is_session(date(2026, 12, 25))  # Christmas
    assert not cal.is_session(date(2026, 11, 26))  # Thanksgiving


def test_normal_hours_in_utc_and_ist():
    o, c = cal.session_open(date(2026, 12, 15)), cal.session_close(date(2026, 12, 15))
    assert o == datetime(2026, 12, 15, 14, 30, tzinfo=UTC)  # 09:30 ET
    assert c == datetime(2026, 12, 15, 21, 0, tzinfo=UTC)  # 16:00 ET
    assert cal.to_ist(o).strftime("%H:%M") == "20:00"
    assert cal.to_ist(c).strftime("%H:%M") == "02:30"


def test_early_close():
    assert cal.session_close(date(2026, 11, 27)) == datetime(2026, 11, 27, 18, 0, tzinfo=UTC)


def test_next_session_past_supported_year_raises():
    with pytest.raises(CalendarError):
        cal.next_session(date(2026, 12, 31))


def test_next_session_skips_weekend():
    assert cal.next_session(date(2026, 12, 11)) == date(2026, 12, 14)


def test_out_of_calendar_raises():
    with pytest.raises(CalendarError):
        cal.is_session(date(2027, 1, 4))


def test_deadline_entry_day_is_day_one():
    # Tue entry -> Tue, Wed, Thu: exit by Thu close
    assert cal.holding_deadline_session(date(2026, 12, 15)) == date(2026, 12, 17)
    # Mon entry -> Wed
    assert cal.holding_deadline_session(date(2026, 12, 14)) == date(2026, 12, 16)


def test_deadline_capped_at_pilot_end():
    assert cal.holding_deadline_session(date(2026, 12, 17)) == date(2026, 12, 18)
    assert cal.holding_deadline_session(date(2026, 12, 18)) == date(2026, 12, 18)


def test_deadline_friday_weekend_counted_correctly():
    # Fri 11 Dec -> Fri, Mon 14, Tue 15 (weekend does not count)
    assert cal.holding_deadline_session(date(2026, 12, 11), pilot_end=date(2026, 12, 31)) == date(2026, 12, 15)


def test_deadline_across_holiday():
    # Wed 25 Nov -> Wed, Fri 27 (Thu holiday), Mon 30
    assert cal.holding_deadline_session(date(2026, 11, 25), pilot_end=date(2026, 12, 31)) == date(2026, 11, 30)


def test_shorter_max_hold_from_policy():
    assert cal.holding_deadline_session(date(2026, 12, 14), max_days=2) == date(2026, 12, 15)
    assert cal.holding_deadline_session(date(2026, 12, 14), max_days=1) == date(2026, 12, 14)


def test_max_hold_cannot_exceed_three():
    with pytest.raises(CalendarError):
        cal.holding_deadline_session(date(2026, 12, 14), max_days=5)
    with pytest.raises(CalendarError):
        cal.holding_deadline_session(date(2026, 12, 14), max_days=0)


def test_entry_must_be_a_session():
    with pytest.raises(CalendarError):
        cal.holding_deadline_session(date(2026, 12, 19))


def test_liquidation_start_is_60_min_before_close():
    assert cal.liquidation_start(date(2026, 12, 18)) == datetime(2026, 12, 18, 20, 0, tzinfo=UTC)
    assert cal.liquidation_start(date(2026, 11, 27)) == datetime(2026, 11, 27, 17, 0, tzinfo=UTC)


def test_is_market_open():
    assert cal.is_market_open(datetime(2026, 12, 15, 14, 30, tzinfo=UTC))
    assert not cal.is_market_open(datetime(2026, 12, 15, 14, 29, tzinfo=UTC))
    assert not cal.is_market_open(datetime(2026, 12, 15, 21, 0, tzinfo=UTC))
    assert not cal.is_market_open(datetime(2026, 12, 19, 15, 0, tzinfo=UTC))


def test_report_time_is_0900_et_1930_ist():
    t = cal.report_time(date(2026, 12, 15))
    assert t == datetime(2026, 12, 15, 14, 0, tzinfo=UTC)
    assert cal.to_ist(t).strftime("%H:%M") == "19:30"
