"""Working-hours arithmetic used by the ladder (S3-SOP-006 contract)."""

from __future__ import annotations

import pytest

from app.domain.work_calendar import (
    CalendarError,
    HorizonExceeded,
    NaiveDateTimeError,
    WorkCalendar,
    WorkProfile,
)
from tests.factories import local

CAL = WorkCalendar(profile=WorkProfile(tz_offset_hours=8))


def test_four_working_hours_before_an_evening_deadline_crosses_the_break():
    assert CAL.working_hours_between(local(2026, 12, 14, 14), local(2026, 12, 14, 18)) == 4.0
    assert CAL.shift_working_hours(local(2026, 12, 14, 18), 4, direction=-1) == local(
        2026, 12, 14, 14
    )


def test_lunch_break_is_not_working_time():
    # 11:30 -> 13:30 contains 0.5h before lunch and 0.5h after it.
    assert CAL.working_hours_between(local(2026, 12, 14, 11, 30), local(2026, 12, 14, 13, 30)) == 1.0


def test_shift_backwards_crosses_into_the_previous_working_day():
    assert CAL.shift_working_hours(local(2026, 12, 15, 10), 2, direction=-1) == local(
        2026, 12, 14, 17
    )


def test_shift_backwards_skips_the_weekend():
    # Monday 10:00 minus 4 working hours = Friday 15:00 (1h on Monday + 3h on Friday).
    assert CAL.shift_working_hours(local(2026, 12, 14, 10), 4, direction=-1) == local(
        2026, 12, 11, 15
    )


def test_shift_forward_skips_the_weekend():
    assert CAL.shift_working_hours(local(2026, 12, 18, 17), 2, direction=1) == local(
        2026, 12, 21, 10
    )


def test_add_working_days_skips_the_weekend():
    assert CAL.add_working_days(local(2026, 12, 18, 18), 1) == local(2026, 12, 21, 18)
    assert CAL.add_working_days(local(2026, 12, 14, 18), 1) == local(2026, 12, 15, 18)


def test_holiday_override_is_respected():
    holiday = WorkCalendar(
        profile=WorkProfile(tz_offset_hours=8),
        overrides={local(2026, 12, 18).date(): False},
    )
    # Friday is a holiday, so one working day after Thursday 18:00 is Monday.
    assert holiday.add_working_days(local(2026, 12, 17, 18), 1) == local(2026, 12, 21, 18)
    assert holiday.is_workday(local(2026, 12, 18).date()) is False


def test_holiday_on_the_due_day_moves_the_escalation_to_the_next_workday():
    holiday = WorkCalendar(
        profile=WorkProfile(tz_offset_hours=8),
        overrides={local(2026, 12, 14).date(): False},
    )
    # The deadline itself falls on a holiday; the next working day is Tuesday.
    assert holiday.add_working_days(local(2026, 12, 14, 18), 1) == local(2026, 12, 15, 18)


def test_make_up_weekday_override_is_respected():
    make_up = WorkCalendar(
        profile=WorkProfile(tz_offset_hours=8),
        overrides={local(2026, 12, 19).date(): True},
    )
    assert make_up.is_workday(local(2026, 12, 19).date()) is True
    assert make_up.add_working_days(local(2026, 12, 18, 18), 1) == local(2026, 12, 19, 18)


def test_naive_datetimes_are_rejected():
    from datetime import datetime

    with pytest.raises(NaiveDateTimeError):
        CAL.shift_working_hours(datetime(2026, 12, 14, 18), 4)
    with pytest.raises(ValueError):
        CAL.add_working_days(datetime(2026, 12, 14, 18), 1)


def test_profile_rejects_an_inverted_window():
    from datetime import time

    with pytest.raises(CalendarError):
        WorkProfile(work_start=time(18, 0), work_end=time(9, 0))


def test_horizon_is_bounded():
    calendar = WorkCalendar(profile=WorkProfile(), horizon_days=2)
    with pytest.raises(HorizonExceeded):
        calendar.add_working_days(local(2026, 12, 18, 18), 5)
