"""The 15-minute overdue scan: remind, mark overdue, escalate.

One call to OverdueScanner.run(now) evaluates every open todo and emits at most
one notification per (todo, escalation_level, notify_kind). The unique key on
sop_notify_log plus INSERT .. ON CONFLICT DO NOTHING makes the claim atomic, so
running the scan twice - or from two replicas at the same time - cannot send the
same notification twice.

Threshold resolution order (narrowest wins):
    step override -> template override -> deployment default (env).

Escalation ladder:
    level 0  remind_before_due  assignee, when the remaining working hours are
                                at or below the threshold (default 4)
    level 1  overdue            assignee, at/after due_at
    level 2  escalate_manager   site manager of the todo site, one working day
                                after due_at, with the todo link
    level 1  remind_repeat      assignee only, for steps with
                                escalation=remind_only when the level-2 moment
                                is reached (a reminder, never an escalation)
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, tzinfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import DEFAULT_REMIND_BEFORE_WORK_HOURS
from app.db import dialect_insert
from app.domain.clock import as_utc, ensure_utc
from app.domain.work_calendar import CalendarError, fixed_tz
from app.models.sop import (
    ACTIVE_STATUSES,
    DELIVERY_FAILED,
    DELIVERY_PENDING,
    DELIVERY_SENT,
    KIND_ESCALATE_MANAGER,
    KIND_OVERDUE,
    KIND_REMIND_BEFORE_DUE,
    KIND_REMIND_REPEAT,
    MODE_ESCALATE,
    MODE_REMIND_ONLY,
    SopNotifyLog,
    SopStep,
    SopTodo,
)
from app.services.calendar_provider import CalendarProvider
from app.services.iam import SiteManagerDirectory
from app.services.notifier import Notification, Notifier

SCAN_ACTOR = "system:sop-overdue-scan"


@dataclass(frozen=True)
class EscalationPolicy:
    """Deployment-wide defaults, overridable per template and per step."""

    remind_before_work_hours: int = DEFAULT_REMIND_BEFORE_WORK_HOURS
    escalate_after_work_days: int = 1

    def __post_init__(self) -> None:
        if self.remind_before_work_hours < 1:
            raise ValueError("remind_before_work_hours must be >= 1")


@dataclass(frozen=True)
class ResolvedConfig:
    reminder_hours: int | None
    escalation_days: int
    escalation_mode: str


@dataclass
class ScanReport:
    now: datetime
    lookahead_days: int
    candidates: int = 0
    reminders: int = 0
    overdue_marks: int = 0
    escalations: int = 0
    remind_only_reminders: int = 0
    duplicates: int = 0
    retries: int = 0
    failures: list[str] = field(default_factory=list)
    notifications: list[dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "now": ensure_utc(self.now).isoformat(),
            "lookahead_days": self.lookahead_days,
            "candidates": self.candidates,
            "reminders": self.reminders,
            "overdue_marks": self.overdue_marks,
            "escalations": self.escalations,
            "remind_only_reminders": self.remind_only_reminders,
            "duplicates": self.duplicates,
            "retries": self.retries,
            "failures": list(self.failures),
            "notifications": list(self.notifications),
        }


class OverdueScanner:
    def __init__(
        self,
        session: Session,
        *,
        calendar_provider: CalendarProvider,
        notifier: Notifier,
        site_managers: SiteManagerDirectory,
        policy: EscalationPolicy | None = None,
        lookahead_days: int = 14,
        channel: str = "inapp",
        link_template: str = "https://sop.example/console/todos/{todo_id}",
        tz: tzinfo | None = None,
    ) -> None:
        self.session = session
        self.calendar_provider = calendar_provider
        self.notifier = notifier
        self.site_managers = site_managers
        self.policy = policy or EscalationPolicy()
        self.lookahead_days = lookahead_days
        self.channel = channel
        self.link_template = link_template
        self.tz = tz or fixed_tz(8)

    def run(self, now: datetime) -> ScanReport:
        now = ensure_utc(now)
        report = ScanReport(now=now, lookahead_days=self.lookahead_days)
        horizon = now + timedelta(days=self.lookahead_days)
        statement = (
            select(SopTodo)
            .where(
                SopTodo.status.in_(ACTIVE_STATUSES),
                SopTodo.deleted_at.is_(None),
                SopTodo.due_at <= horizon,
            )
            .order_by(SopTodo.due_at.asc(), SopTodo.id.asc())
        )
        todos = self.session.scalars(statement).all()
        report.candidates = len(todos)
        for todo in todos:
            self._evaluate(todo, now, report)
        self.session.flush()
        return report

    def _resolve_config(self, todo: SopTodo) -> ResolvedConfig:
        step: SopStep | None = todo.step
        template = step.template if step is not None else None
        if step is not None and step.remind_before_work_hours is not None:
            reminder_hours = step.remind_before_work_hours
        elif template is not None and template.remind_before_work_hours is not None:
            reminder_hours = template.remind_before_work_hours
        else:
            reminder_hours = self.policy.remind_before_work_hours
        if reminder_hours < 1:
            # Defence in depth: rows created before the constraint existed must
            # fail loudly instead of silently turning the reminder off.
            raise ValueError("remind_before_work_hours must be >= 1")

        if step is not None and step.escalation_after_work_days is not None:
            escalation_days = step.escalation_after_work_days
        elif template is not None and template.escalation_after_work_days is not None:
            escalation_days = template.escalation_after_work_days
        else:
            escalation_days = self.policy.escalate_after_work_days

        mode = step.escalation if step is not None else MODE_ESCALATE
        return ResolvedConfig(
            reminder_hours=reminder_hours,
            escalation_days=int(escalation_days),
            escalation_mode=mode,
        )

    def _evaluate(self, todo: SopTodo, now: datetime, report: ScanReport) -> None:
        due_at = as_utc(todo.due_at)
        config = self._resolve_config(todo)
        calendar = self.calendar_provider.for_scope(todo.org_id, todo.site_id)

        if (
            config.reminder_hours is not None
            and due_at > now
        ):
            try:
                remind_at = calendar.shift_working_hours(
                    due_at, config.reminder_hours, direction=-1
                )
            except CalendarError as exc:
                report.failures.append(
                    "calendar error for todo " + str(todo.id) + ": " + str(exc)
                )
                remind_at = None
            if remind_at is not None and now >= remind_at:
                if self._notify(
                    todo,
                    now=now,
                    level=0,
                    kind=KIND_REMIND_BEFORE_DUE,
                    target_user_id=todo.assignee_user_id,
                    target_role="assignee",
                    extra={"reminder_work_hours": config.reminder_hours},
                    report=report,
                ):
                    report.reminders += 1

        if now < due_at:
            return

        if todo.overdue_at is None:
            todo.overdue_at = now
            report.overdue_marks += 1
        if self._notify(
            todo,
            now=now,
            level=1,
            kind=KIND_OVERDUE,
            target_user_id=todo.assignee_user_id,
            target_role="assignee",
            extra={},
            report=report,
        ):
            todo.escalation_level = max(todo.escalation_level, 1)

        try:
            escalate_at = calendar.add_working_days(due_at, config.escalation_days)
        except CalendarError as exc:
            report.failures.append(
                "calendar error for todo " + str(todo.id) + ": " + str(exc)
            )
            return
        if now < escalate_at:
            return

        if config.escalation_mode == MODE_REMIND_ONLY:
            if self._notify(
                todo,
                now=now,
                level=1,
                kind=KIND_REMIND_REPEAT,
                target_user_id=todo.assignee_user_id,
                target_role="assignee",
                extra={"remind_only": True, "escalation_blocked": True},
                report=report,
            ):
                report.remind_only_reminders += 1
            return

        manager = self.site_managers.manager_of(todo.site_id)
        if not manager:
            report.failures.append(
                "no site manager for site " + str(todo.site_id) + " (todo " + str(todo.id) + ")"
            )
            return
        if self._notify(
            todo,
            now=now,
            level=2,
            kind=KIND_ESCALATE_MANAGER,
            target_user_id=manager,
            target_role="site_manager",
            extra={"site_id": todo.site_id, "assignee_user_id": todo.assignee_user_id},
            report=report,
        ):
            report.escalations += 1
            todo.escalation_level = 2
            if todo.escalated_at is None:
                todo.escalated_at = now

    def _link_for(self, todo: SopTodo) -> str:
        if todo.link_url:
            return todo.link_url
        return self.link_template.format(todo_id=str(todo.id))

    def _body_for(self, todo: SopTodo, kind: str, link: str, extra: dict) -> str:
        due_local = as_utc(todo.due_at).astimezone(self.tz).strftime("%Y-%m-%d %H:%M")
        title = todo.title
        if kind == KIND_REMIND_BEFORE_DUE:
            hours = extra.get("reminder_work_hours", self.policy.remind_before_work_hours)
            return (
                "待办「" + title + "」将于 " + due_local + " 截止，剩余不足 "
                + str(hours) + " 个工作小时，请尽快处理：" + link
            )
        if kind == KIND_OVERDUE:
            return "待办「" + title + "」已逾期（截止 " + due_local + "），请尽快完成：" + link
        if kind == KIND_ESCALATE_MANAGER:
            days = self._resolve_config(todo).escalation_days
            return (
                "待办「" + title + "」已逾期超过 " + str(days) + " 个工作日（截止 "
                + due_local + "），已升级至会所主管，详情：" + link
            )
        return "待办「" + title + "」已逾期（截止 " + due_local + "），提醒执行人尽快处理：" + link

    def _notify(
        self,
        todo: SopTodo,
        *,
        now: datetime,
        level: int,
        kind: str,
        target_user_id: str,
        target_role: str,
        extra: dict,
        report: ScanReport,
    ) -> bool:
        link = self._link_for(todo)
        log_id = uuid.uuid4()
        payload = {
            "todo_title": todo.title,
            "due_at": as_utc(todo.due_at).isoformat(),
            "site_id": todo.site_id,
            "notify_kind": kind,
            "escalation_level": level,
        }
        payload.update(extra)
        statement = (
            dialect_insert(self.session, SopNotifyLog)
            .values(
                id=log_id,
                todo_id=todo.id,
                org_id=todo.org_id,
                site_id=todo.site_id,
                escalation_level=level,
                notify_kind=kind,
                target_user_id=target_user_id,
                target_role=target_role,
                channel=self.channel,
                link_url=link,
                payload=payload,
                delivery_status=DELIVERY_PENDING,
                created_at=now,
                updated_at=now,
                created_by=SCAN_ACTOR,
            )
            .on_conflict_do_nothing(
                index_elements=["todo_id", "escalation_level", "notify_kind"]
            )
            .returning(SopNotifyLog.id)
        )
        # rowcount is not reliable for INSERT .. ON CONFLICT (PostgreSQL reports
        # -1), so the claim is decided by RETURNING: a conflict yields no row.
        claimed_id = self.session.execute(statement).scalar_one_or_none()
        if claimed_id is None:
            existing = self.session.scalars(
                select(SopNotifyLog).where(
                    SopNotifyLog.todo_id == todo.id,
                    SopNotifyLog.escalation_level == level,
                    SopNotifyLog.notify_kind == kind,
                )
            ).first()
            if existing is None or existing.delivery_status != DELIVERY_FAILED:
                report.duplicates += 1
                return False
            # A previously failed delivery may be retried; it is still one row.
            log = existing
            log.delivery_status = DELIVERY_PENDING
            log.error = None
            log.target_user_id = target_user_id
            log.target_role = target_role
            log.link_url = link
            log.payload = payload
            log.updated_at = now
            report.retries += 1
        else:
            log = self.session.get(SopNotifyLog, claimed_id)
        notification = Notification(
            todo_id=str(todo.id),
            todo_title=todo.title,
            escalation_level=level,
            notify_kind=kind,
            target_user_id=target_user_id,
            target_role=target_role,
            channel=self.channel,
            link_url=link,
            body=self._body_for(todo, kind, link, extra),
        )
        error = None
        try:
            message_id = self.notifier.send(notification)
        except Exception as exc:  # recorded, not swallowed
            message_id = None
            error = (type(exc).__name__ + ": " + str(exc))[:500]
            log.delivery_status = DELIVERY_FAILED
            log.error = error
            report.failures.append(
                "notification failed for todo " + str(todo.id) + ": " + error
            )
        else:
            log.delivery_status = DELIVERY_SENT
            log.message_id = message_id
            log.sent_at = now
        log.updated_at = now
        report.notifications.append(
            {
                "notify_log_id": str(log.id),
                "todo_id": str(log.todo_id),
                "escalation_level": log.escalation_level,
                "notify_kind": log.notify_kind,
                "target_user_id": log.target_user_id,
                "target_role": log.target_role,
                "delivery_status": log.delivery_status,
                "message_id": message_id,
                "link_url": log.link_url,
                "body": notification.body,
            }
        )
        return True
