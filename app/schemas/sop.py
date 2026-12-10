"""Response schemas. Every datetime is serialised as an aware UTC string."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.domain.clock import as_utc
from app.models.sop import SopNotifyLog, SopTodo


class PrincipalOut(BaseModel):
    user_id: str
    org_id: str
    role: str
    display_name: str


class TodoOut(BaseModel):
    todo_id: uuid.UUID
    title: str
    status: str
    org_id: str
    site_id: str
    site_name: str | None = None
    assignee_user_id: str
    due_at: datetime
    overdue_at: datetime | None = None
    escalated_at: datetime | None = None
    escalation_level: int
    link_url: str

    @classmethod
    def from_todo(cls, todo: SopTodo, *, link_url: str, site_name: str | None = None) -> "TodoOut":
        return cls(
            todo_id=todo.id,
            title=todo.title,
            status=todo.status,
            org_id=todo.org_id,
            site_id=todo.site_id,
            site_name=site_name,
            assignee_user_id=todo.assignee_user_id,
            due_at=as_utc(todo.due_at),
            overdue_at=as_utc(todo.overdue_at) if todo.overdue_at else None,
            escalated_at=as_utc(todo.escalated_at) if todo.escalated_at else None,
            escalation_level=todo.escalation_level,
            link_url=link_url,
        )


class EscalationItem(BaseModel):
    todo: TodoOut
    notify_log_id: uuid.UUID
    escalation_level: int
    notify_kind: str
    target_user_id: str
    target_role: str
    channel: str
    delivery_status: str
    sent_at: datetime | None = None
    error: str | None = None

    @classmethod
    def from_rows(
        cls, todo: SopTodo, log: SopNotifyLog, *, link_url: str, site_name: str | None
    ) -> "EscalationItem":
        return cls(
            todo=TodoOut.from_todo(todo, link_url=link_url, site_name=site_name),
            notify_log_id=log.id,
            escalation_level=log.escalation_level,
            notify_kind=log.notify_kind,
            target_user_id=log.target_user_id,
            target_role=log.target_role,
            channel=log.channel,
            delivery_status=log.delivery_status,
            sent_at=as_utc(log.sent_at) if log.sent_at else None,
            error=log.error,
        )


class NotifyLogOut(BaseModel):
    notify_log_id: uuid.UUID
    todo_id: uuid.UUID
    org_id: str
    site_id: str
    escalation_level: int
    notify_kind: str
    target_user_id: str
    target_role: str
    channel: str
    link_url: str | None = None
    delivery_status: str
    message_id: str | None = None
    error: str | None = None
    sent_at: datetime | None = None
    created_at: datetime

    @classmethod
    def from_row(cls, log: SopNotifyLog) -> "NotifyLogOut":
        return cls(
            notify_log_id=log.id,
            todo_id=log.todo_id,
            org_id=log.org_id,
            site_id=log.site_id,
            escalation_level=log.escalation_level,
            notify_kind=log.notify_kind,
            target_user_id=log.target_user_id,
            target_role=log.target_role,
            channel=log.channel,
            link_url=log.link_url,
            delivery_status=log.delivery_status,
            message_id=log.message_id,
            error=log.error,
            sent_at=as_utc(log.sent_at) if log.sent_at else None,
            created_at=as_utc(log.created_at),
        )


class EscalationList(BaseModel):
    principal: PrincipalOut
    items: list[EscalationItem]
    total: int
    limit: int
    offset: int


class TodoList(BaseModel):
    items: list[TodoOut]
    total: int
    limit: int
    offset: int


class NotifyLogList(BaseModel):
    items: list[NotifyLogOut]
    total: int
    limit: int
    offset: int


class ScanRequest(BaseModel):
    now: datetime | None = Field(
        default=None,
        description="Optional replay instant; defaults to the server clock.",
    )


class HealthOut(BaseModel):
    status: str
    service: str
