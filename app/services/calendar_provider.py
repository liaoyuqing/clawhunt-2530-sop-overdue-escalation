"""Supplies a WorkCalendar for a todo scope.

Production reads the calendar rows maintained by S3-SOP-006. Tests and the demo
inject StaticCalendarProvider so frozen-time expectations stay deterministic.
"""

from __future__ import annotations

from typing import Protocol

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.domain.work_calendar import WorkCalendar, WorkProfile
from app.models.sop import SopCalendarDay


class CalendarProvider(Protocol):
    def for_scope(self, org_id: str, site_id: str | None) -> WorkCalendar:
        ...


class StaticCalendarProvider:
    def __init__(self, calendar: WorkCalendar) -> None:
        self._calendar = calendar

    def for_scope(self, org_id: str, site_id: str | None) -> WorkCalendar:
        return self._calendar


class DbCalendarProvider:
    """Loads holiday / make-up-day rows, caching one calendar per scope."""

    def __init__(self, session: Session, profile: WorkProfile | None = None) -> None:
        self._session = session
        self._profile = profile or WorkProfile()
        self._cache: dict[tuple[str, str | None], WorkCalendar] = {}

    def for_scope(self, org_id: str, site_id: str | None) -> WorkCalendar:
        key = (org_id, site_id)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        statement = select(SopCalendarDay).where(
            SopCalendarDay.org_id == org_id,
            SopCalendarDay.deleted_at.is_(None),
        )
        if site_id is None:
            statement = statement.where(SopCalendarDay.site_id.is_(None))
        else:
            statement = statement.where(
                or_(
                    SopCalendarDay.site_id.is_(None),
                    SopCalendarDay.site_id == site_id,
                )
            )
        overrides: dict = {}
        for row in self._session.scalars(statement).all():
            if row.site_id is None or row.site_id == site_id:
                overrides[row.work_date] = bool(row.is_workday)
        calendar = WorkCalendar(profile=self._profile, overrides=overrides)
        self._cache[key] = calendar
        return calendar
