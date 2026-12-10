"""SOP template, step, todo, notification log and calendar tables."""

from __future__ import annotations

import uuid
from datetime import date, datetime, time

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    SmallInteger,
    String,
    Time,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import AuditMixin, Base, SoftDeleteMixin, UUIDPrimaryKeyMixin

MODE_ESCALATE = "escalate"
MODE_REMIND_ONLY = "remind_only"
ESCALATION_MODES = (MODE_ESCALATE, MODE_REMIND_ONLY)

KIND_REMIND_BEFORE_DUE = "remind_before_due"
KIND_OVERDUE = "overdue"
KIND_ESCALATE_MANAGER = "escalate_manager"
KIND_REMIND_REPEAT = "remind_repeat"
NOTIFY_KINDS = (
    KIND_REMIND_BEFORE_DUE,
    KIND_OVERDUE,
    KIND_ESCALATE_MANAGER,
    KIND_REMIND_REPEAT,
)

STATUS_PENDING = "pending"
STATUS_IN_PROGRESS = "in_progress"
STATUS_COMPLETED = "completed"
STATUS_SKIPPED = "skipped"
STATUS_CANCELLED = "cancelled"
TODO_STATUSES = (
    STATUS_PENDING,
    STATUS_IN_PROGRESS,
    STATUS_COMPLETED,
    STATUS_SKIPPED,
    STATUS_CANCELLED,
)
ACTIVE_STATUSES = (STATUS_PENDING, STATUS_IN_PROGRESS)

DELIVERY_PENDING = "pending"
DELIVERY_SENT = "sent"
DELIVERY_FAILED = "failed"


class SopTemplate(Base, UUIDPrimaryKeyMixin, AuditMixin, SoftDeleteMixin):
    """A SOP template; the reminder threshold may be overridden here."""

    __tablename__ = "sop_template"

    org_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    site_id: Mapped[str | None] = mapped_column(String(64), index=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    remind_before_work_hours: Mapped[int | None] = mapped_column(Integer)
    escalation_after_work_days: Mapped[int | None] = mapped_column(Integer)

    steps: Mapped[list["SopStep"]] = relationship(
        back_populates="template", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint("org_id", "code", name="uq_sop_template_org_code"),
        CheckConstraint(
            "remind_before_work_hours IS NULL OR remind_before_work_hours >= 1",
            name="remind_hours_positive",
        ),
        CheckConstraint(
            "escalation_after_work_days IS NULL OR escalation_after_work_days >= 0",
            name="escalate_days_non_negative",
        ),
    )


class SopStep(Base, UUIDPrimaryKeyMixin, AuditMixin, SoftDeleteMixin):
    """A step of a template; carries the escalation mode and optional overrides."""

    __tablename__ = "sop_step"

    template_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sop_template.id", ondelete="CASCADE"), nullable=False, index=True
    )
    org_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    site_id: Mapped[str | None] = mapped_column(String(64), index=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    escalation: Mapped[str] = mapped_column(
        String(16), nullable=False, default=MODE_ESCALATE
    )
    remind_before_work_hours: Mapped[int | None] = mapped_column(Integer)
    escalation_after_work_days: Mapped[int | None] = mapped_column(Integer)

    template: Mapped[SopTemplate] = relationship(back_populates="steps", lazy="selectin")
    todos: Mapped[list["SopTodo"]] = relationship(back_populates="step")

    __table_args__ = (
        UniqueConstraint("template_id", "code", name="uq_sop_step_template_code"),
        CheckConstraint(
            "escalation IN ('escalate', 'remind_only')", name="escalation_mode_valid"
        ),
        CheckConstraint(
            "remind_before_work_hours IS NULL OR remind_before_work_hours >= 1",
            name="remind_hours_positive",
        ),
    )


class SopTodo(Base, UUIDPrimaryKeyMixin, AuditMixin, SoftDeleteMixin):
    """One SOP todo instance assigned to an executor of one site (club)."""

    __tablename__ = "sop_todo"

    step_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("sop_step.id", ondelete="SET NULL"), index=True
    )
    org_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    site_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    assignee_user_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    due_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=STATUS_PENDING
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    overdue_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    escalated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    escalation_level: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=0
    )
    link_url: Mapped[str | None] = mapped_column(String(500))

    step: Mapped[SopStep | None] = relationship(back_populates="todos", lazy="selectin")
    notifications: Mapped[list["SopNotifyLog"]] = relationship(
        back_populates="todo", cascade="all, delete-orphan"
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'in_progress', 'completed', 'skipped', 'cancelled')",
            name="todo_status_valid",
        ),
        CheckConstraint("escalation_level >= 0 AND escalation_level <= 2", name="escalation_level_range"),
        Index("ix_sop_todo_scan", "org_id", "status", "due_at"),
    )


class SopNotifyLog(Base, UUIDPrimaryKeyMixin, AuditMixin, SoftDeleteMixin):
    """Delivery record of one notification; the unique key is the idempotency guard."""

    __tablename__ = "sop_notify_log"

    todo_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sop_todo.id", ondelete="CASCADE"), nullable=False, index=True
    )
    org_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    site_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    escalation_level: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    notify_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    target_user_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    target_role: Mapped[str] = mapped_column(String(32), nullable=False)
    channel: Mapped[str] = mapped_column(String(16), nullable=False)
    link_url: Mapped[str | None] = mapped_column(String(500))
    payload: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    delivery_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=DELIVERY_PENDING
    )
    message_id: Mapped[str | None] = mapped_column(String(128))
    error: Mapped[str | None] = mapped_column(String(500))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    todo: Mapped[SopTodo] = relationship(back_populates="notifications", lazy="selectin")

    __table_args__ = (
        UniqueConstraint(
            "todo_id",
            "escalation_level",
            "notify_kind",
            name="uq_sop_notify_log_dedup",
        ),
        CheckConstraint(
            "escalation_level >= 0 AND escalation_level <= 2", name="log_level_range"
        ),
        CheckConstraint(
            "delivery_status IN ('pending', 'sent', 'failed')", name="delivery_status_valid"
        ),
        Index("ix_sop_notify_log_target", "org_id", "target_user_id", "escalation_level"),
    )


class SopCalendarDay(Base, UUIDPrimaryKeyMixin, AuditMixin, SoftDeleteMixin):
    """Calendar override row owned by S3-SOP-006 (this ticket only reads it)."""

    __tablename__ = "sop_calendar_day"

    org_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    site_id: Mapped[str | None] = mapped_column(String(64), index=True)
    work_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    is_workday: Mapped[bool] = mapped_column(Boolean, nullable=False)
    work_start: Mapped[time | None] = mapped_column(Time)
    work_end: Mapped[time | None] = mapped_column(Time)
    note: Mapped[str | None] = mapped_column(String(200))

    __table_args__ = (
        UniqueConstraint(
            "org_id", "site_id", "work_date", name="uq_sop_calendar_day_scope_date"
        ),
    )
