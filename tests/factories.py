"""Builders for fictional SOP data used across the tests."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from app.domain.clock import UTC, ensure_utc
from app.domain.work_calendar import fixed_tz
from app.models.sop import (
    MODE_ESCALATE,
    STATUS_PENDING,
    SopStep,
    SopTemplate,
    SopTodo,
)

TZ8 = fixed_tz(8)


def local(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> datetime:
    """A wall-clock instant in the tenant timezone (UTC+8, no DST)."""

    return datetime(year, month, day, hour, minute, tzinfo=TZ8)


def utc(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


def make_template(
    session: Session,
    *,
    code: str = "daily-close",
    name: str = "每日闭店检查（虚构）",
    remind_before_work_hours: int | None = 4,
    escalation_after_work_days: int | None = 1,
) -> SopTemplate:
    template = SopTemplate(
        org_id="org-demo",
        site_id=None,
        code=code,
        name=name,
        remind_before_work_hours=remind_before_work_hours,
        escalation_after_work_days=escalation_after_work_days,
        created_by="test",
    )
    session.add(template)
    session.flush()
    return template


def make_step(
    session: Session,
    template: SopTemplate,
    *,
    code: str = "close-check",
    name: str = "闭店安全检查（虚构）",
    seq: int = 1,
    mode: str = MODE_ESCALATE,
    remind_before_work_hours: int | None = None,
    escalation_after_work_days: int | None = None,
) -> SopStep:
    step = SopStep(
        template_id=template.id,
        org_id="org-demo",
        site_id=None,
        code=code,
        name=name,
        seq=seq,
        escalation=mode,
        remind_before_work_hours=remind_before_work_hours,
        escalation_after_work_days=escalation_after_work_days,
        created_by="test",
    )
    session.add(step)
    session.flush()
    return step


def make_todo(
    session: Session,
    *,
    due_at: datetime,
    step: SopStep | None = None,
    site_id: str = "site-river",
    assignee_user_id: str = "u-alice",
    title: str = "闭店安全检查（虚构）",
    status: str = STATUS_PENDING,
    link_url: str | None = None,
    org_id: str = "org-demo",
) -> SopTodo:
    todo = SopTodo(
        step_id=step.id if step is not None else None,
        org_id=org_id,
        site_id=site_id,
        title=title,
        assignee_user_id=assignee_user_id,
        due_at=ensure_utc(due_at),
        status=status,
        link_url=link_url,
        created_by="test",
    )
    session.add(todo)
    session.flush()
    return todo
