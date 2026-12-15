from datetime import datetime, timedelta, timezone

import pytest

from anchorline.clock import FixedClock, SystemClock


def test_fixed_clock_advances():
    c = FixedClock(datetime(2026, 12, 15, 14, 30, tzinfo=timezone.utc))
    c.advance(timedelta(minutes=5))
    assert c.now() == datetime(2026, 12, 15, 14, 35, tzinfo=timezone.utc)


def test_fixed_clock_rejects_naive():
    with pytest.raises(ValueError):
        FixedClock(datetime(2026, 12, 15, 14, 30))


def test_system_clock_is_utc_aware():
    n = SystemClock().now()
    assert n.tzinfo is not None and n.utcoffset() == timedelta(0)
