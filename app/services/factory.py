"""Composition helpers shared by the HTTP app and the CLI."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.config import Settings
from app.domain.work_calendar import WorkProfile
from app.services.calendar_provider import CalendarProvider, DbCalendarProvider
from app.services.iam import SiteManagerDirectory
from app.services.notifier import Notifier
from app.services.scanner import EscalationPolicy, OverdueScanner


def work_profile(settings: Settings) -> WorkProfile:
    return WorkProfile(
        tz_offset_hours=settings.tz_offset_hours,
        work_start=settings.work_start,
        work_end=settings.work_end,
        break_start=settings.break_start,
        break_end=settings.break_end,
    )


def build_calendar_provider(session: Session, settings: Settings) -> CalendarProvider:
    """Per-site calendars loaded from sop_calendar_day (S3-SOP-006 rows)."""

    return DbCalendarProvider(session, profile=work_profile(settings))


def build_policy(settings: Settings) -> EscalationPolicy:
    return EscalationPolicy(
        remind_before_work_hours=settings.remind_before_work_hours,
        escalate_after_work_days=settings.escalate_after_work_days,
    )


def build_scanner(
    session: Session,
    settings: Settings,
    site_managers: SiteManagerDirectory,
    notifier: Notifier,
    calendar_provider: CalendarProvider | None = None,
) -> OverdueScanner:
    """Compose a scanner from explicitly supplied delivery and directory ports.

    There is deliberately no fallback notifier or demo directory here: callers
    (HTTP API, worker, CLI) must pass the deployment-configured objects.
    """
    return OverdueScanner(
        session,
        calendar_provider=calendar_provider or build_calendar_provider(session, settings),
        notifier=notifier,
        site_managers=site_managers,
        policy=build_policy(settings),
        lookahead_days=settings.lookahead_days,
        channel=settings.notify_channel,
        link_template=settings.todo_link_template,
        tz=settings.tz,
    )
