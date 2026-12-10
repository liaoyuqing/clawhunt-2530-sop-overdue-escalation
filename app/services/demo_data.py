"""Fictional seed data used by the demo command and the API walkthrough.

Two sites (clubs), two executors, one manager per site and one SOP admin. All
names, ids and titles are invented; nothing here refers to a real tenant.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.clock import ensure_utc
from app.models.sop import (
    MODE_ESCALATE,
    MODE_REMIND_ONLY,
    STATUS_COMPLETED,
    SopStep,
    SopTemplate,
    SopTodo,
)

SEED_ACTOR = "seed:demo"


def demo_id(key: str) -> uuid.UUID:
    """Stable ids so the printed walkthrough can be reconciled line by line."""

    return uuid.uuid5(uuid.NAMESPACE_URL, "clawhunt-2530-demo/" + key)


def _template(session: Session) -> SopTemplate:
    template = session.scalars(
        select(SopTemplate).where(
            SopTemplate.org_id == "org-demo", SopTemplate.code == "daily-close-check"
        )
    ).first()
    if template is None:
        template = SopTemplate(
            id=demo_id("template/daily-close-check"),
            org_id="org-demo",
            site_id=None,
            code="daily-close-check",
            name="每日闭店检查（虚构）",
            remind_before_work_hours=4,
            escalation_after_work_days=1,
            created_by=SEED_ACTOR,
        )
        session.add(template)
        session.flush()
    return template


def _step(
    session: Session,
    template: SopTemplate,
    *,
    code: str,
    name: str,
    seq: int,
    mode: str,
) -> SopStep:
    step = session.scalars(
        select(SopStep).where(SopStep.template_id == template.id, SopStep.code == code)
    ).first()
    if step is None:
        step = SopStep(
            id=demo_id("step/" + code),
            template_id=template.id,
            org_id="org-demo",
            site_id=None,
            code=code,
            name=name,
            seq=seq,
            escalation=mode,
            remind_before_work_hours=None,
            escalation_after_work_days=None,
            created_by=SEED_ACTOR,
        )
        session.add(step)
        session.flush()
    return step


def seed_demo(session: Session, *, due_local: datetime) -> dict:
    """Create one template, two steps and four todos, all due at due_local."""

    due_at = ensure_utc(due_local)
    template = _template(session)
    step_escalate = _step(
        session, template, code="close-check", name="闭店安全检查（虚构）", seq=1, mode=MODE_ESCALATE
    )
    step_remind_only = _step(
        session, template, code="close-photo", name="闭店照片上传（虚构）", seq=2, mode=MODE_REMIND_ONLY
    )

    plan = [
        ("river-check", "site-river", step_escalate, "u-alice", "闭店安全检查（虚构）", None),
        ("river-done", "site-river", step_escalate, "u-dave", "闭店卫生复核（虚构）", STATUS_COMPLETED),
        ("hill-photo", "site-hill", step_remind_only, "u-alice", "闭店照片上传（虚构）", None),
        ("hill-device", "site-hill", step_escalate, "u-dave", "闭店设备巡检（虚构）", None),
    ]
    todos: dict = {}
    for code, site_id, step, assignee, title, todo_status in plan:
        existing = session.scalars(
            select(SopTodo).where(
                SopTodo.org_id == "org-demo",
                SopTodo.site_id == site_id,
                SopTodo.title == title,
            )
        ).first()
        if existing is None:
            existing = SopTodo(
                id=demo_id("todo/" + code),
                step_id=step.id,
                org_id="org-demo",
                site_id=site_id,
                title=title,
                assignee_user_id=assignee,
                due_at=due_at,
                status=todo_status or "pending",
                completed_at=due_at if todo_status == STATUS_COMPLETED else None,
                link_url=None,
                created_by=SEED_ACTOR,
            )
            session.add(existing)
        todos[code] = existing
    session.flush()
    return {
        "template_id": template.id,
        "step_escalate_id": step_escalate.id,
        "step_remind_only_id": step_remind_only.id,
        "todos": {code: todo.id for code, todo in todos.items()},
    }
