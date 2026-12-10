"""Working-hours calendar used by the overdue scan.

S3-SOP-006 owns the production calendar (working days, holidays, make-up
weekdays, per-site windows). This module is the ticket-2530 side of that
contract: a pure, injectable calendar that answers the three questions the
scanner needs.

1. Is a given local date a working day?
2. How many working hours lie between two instants?
3. What instant is N working hours (or N working days) before/after an instant?

All arithmetic uses whole seconds inside working segments, so a 4-work-hour
offset never turns into 3.99 or 4.01 hours. Naive datetimes are rejected.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date as Date
from datetime import datetime, time, timedelta, timezone, tzinfo
from typing import Mapping

MAX_HORIZON_DAYS = 3660


class CalendarError(ValueError):
    """Base class for calendar errors (all are ValueError subclasses)."""


class NaiveDateTimeError(CalendarError):
    """Raised when a naive datetime is passed where an aware one is required."""


class HorizonExceeded(CalendarError):
    """Raised when a shift needs more days than the supported horizon."""


def fixed_tz(offset_hours: int) -> tzinfo:
    """UTC+offset without a tz database (the target market has no DST)."""
    return timezone(timedelta(hours=offset_hours), name="UTC" + ("%+d" % offset_hours))


def _aware(value: datetime, name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise NaiveDateTimeError(name + " must be timezone-aware")
    return value


@dataclass(frozen=True)
class WorkProfile:
    """Daily working window, optionally with an unpaid lunch break."""

    tz_offset_hours: int = 8
    work_start: time = time(9, 0)
    work_end: time = time(18, 0)
    break_start: time | None = time(12, 0)
    break_end: time | None = time(13, 0)

    def __post_init__(self) -> None:
        if self.work_end <= self.work_start:
            raise CalendarError("work_end must be later than work_start")
        if (self.break_start is None) != (self.break_end is None):
            raise CalendarError("break_start and break_end must be given together")
        if self.break_start is not None and self.break_end is not None:
            if not (self.work_start < self.break_start < self.break_end < self.work_end):
                raise CalendarError("break must sit strictly inside the working window")

    @property
    def tz(self) -> tzinfo:
        return fixed_tz(self.tz_offset_hours)

    @property
    def segments(self) -> tuple[tuple[time, time], ...]:
        if self.break_start is None or self.break_end is None:
            return ((self.work_start, self.work_end),)
        return ((self.work_start, self.break_start), (self.break_end, self.work_end))

    def day_segments(self, day: Date) -> tuple[tuple[datetime, datetime], ...]:
        zone = self.tz
        return tuple(
            (
                datetime.combine(day, start, tzinfo=zone),
                datetime.combine(day, end, tzinfo=zone),
            )
            for start, end in self.segments
        )


@dataclass(frozen=True)
class WorkCalendar:
    """Mon-Fri working days plus explicit per-date overrides.

    overrides maps a local date to True (make-up working day) or False
    (holiday). Dates without an override follow the Monday..Friday rule, which
    is also what the production calendar falls back to before an import.
    """

    profile: WorkProfile = field(default_factory=WorkProfile)
    overrides: Mapping[Date, bool] = field(default_factory=dict)
    horizon_days: int = MAX_HORIZON_DAYS

    def is_workday(self, day: Date) -> bool:
        override = self.overrides.get(day)
        if override is not None:
            return bool(override)
        return day.weekday() < 5

    def segments_for(self, day: Date) -> tuple[tuple[datetime, datetime], ...]:
        if not self.is_workday(day):
            return ()
        return self.profile.day_segments(day)

    def working_hours_between(self, start: datetime, end: datetime) -> float:
        """Working hours inside [start, end]; 0.0 when end is not later."""
        _aware(start, "start")
        _aware(end, "end")
        if end <= start:
            return 0.0
        zone = self.profile.tz
        first_day = start.astimezone(zone).date()
        last_day = end.astimezone(zone).date()
        total_seconds = 0
        day = first_day
        for _ in range(self.horizon_days + 1):
            for seg_start, seg_end in self.segments_for(day):
                low = max(seg_start, start)
                high = min(seg_end, end)
                if high > low:
                    total_seconds += int((high - low).total_seconds())
            if day >= last_day:
                break
            day = day + timedelta(days=1)
        return total_seconds / 3600.0

    def shift_working_hours(
        self, moment: datetime, hours: float, direction: int = 1
    ) -> datetime:
        """Move by N working hours, skipping nights, breaks, weekends, holidays.

        direction=1 moves forward, direction=-1 moves backward.
        """
        moment = _aware(moment, "moment")
        if direction not in (1, -1):
            raise CalendarError("direction must be 1 or -1")
        if hours < 0:
            hours = -hours
            direction = -direction
        remaining = int(round(hours * 3600))
        if remaining == 0:
            return moment

        zone = self.profile.tz
        local = moment.astimezone(zone)
        day = local.date()
        for offset in range(self.horizon_days + 1):
            candidate = day + timedelta(days=offset * direction)
            segments = self.segments_for(candidate)
            if direction < 0:
                segments = tuple(reversed(segments))
            for seg_start, seg_end in segments:
                if direction > 0:
                    if seg_end <= local:
                        continue
                    start_at = max(seg_start, local)
                    available = int((seg_end - start_at).total_seconds())
                    if remaining <= available:
                        return start_at + timedelta(seconds=remaining)
                    remaining -= available
                else:
                    if seg_start >= local:
                        continue
                    end_at = min(seg_end, local)
                    available = int((end_at - seg_start).total_seconds())
                    if remaining <= available:
                        return end_at - timedelta(seconds=remaining)
                    remaining -= available
        raise HorizonExceeded("working-hour shift exceeds the supported horizon")

    def add_working_days(self, moment: datetime, days: int) -> datetime:
        """Same wall-clock time N working days later (or earlier)."""
        moment = _aware(moment, "moment")
        if days == 0:
            return moment
        local = moment.astimezone(self.profile.tz)
        step = 1 if days > 0 else -1
        remaining = abs(days)
        cursor = local
        for _ in range(self.horizon_days + 1):
            cursor = cursor + timedelta(days=step)
            if self.is_workday(cursor.date()):
                remaining -= 1
                if remaining == 0:
                    return cursor
        raise HorizonExceeded("working-day shift exceeds the supported horizon")

    @classmethod
    def weekdays(
        cls, profile: WorkProfile | None = None, overrides: Mapping[Date, bool] | None = None
    ) -> "WorkCalendar":
        return cls(profile=profile or WorkProfile(), overrides=dict(overrides or {}))
