"""AC1: one scan function, three frozen instants, the full ladder."""

from __future__ import annotations

from sqlalchemy import select

from app.domain.clock import as_utc
from app.models.sop import (
    KIND_ESCALATE_MANAGER,
    KIND_OVERDUE,
    KIND_REMIND_BEFORE_DUE,
    SopNotifyLog,
)
from tests.factories import local, make_step, make_template, make_todo


def _kinds(session) -> list[str]:
    rows = session.scalars(select(SopNotifyLog).order_by(SopNotifyLog.created_at)).all()
    return [row.notify_kind for row in rows]


def test_three_frozen_instants_on_the_same_scan_function(session, make_scanner, notifier):
    template = make_template(session)
    step = make_step(session, template)
    todo = make_todo(session, due_at=local(2026, 12, 14, 18), step=step)
    scanner = make_scanner(notifier=notifier)

    # T0: 13:00 is exactly 5 working hours before the 18:00 deadline, so the
    # default 4-working-hour window has not opened yet.
    before = scanner.run(local(2026, 12, 14, 13, 0))
    assert before.reminders == 0
    assert before.overdue_marks == 0
    assert before.escalations == 0
    assert notifier.sent == []
    assert _kinds(session) == []
    # 13:59 is still before the window (one minute early).
    assert scanner.run(local(2026, 12, 14, 13, 59)).reminders == 0
    assert notifier.sent == []

    # T1: 14:00, exactly 4 working hours before the 18:00 deadline.
    reminder = scanner.run(local(2026, 12, 14, 14, 0))
    assert reminder.reminders == 1
    assert reminder.overdue_marks == 0
    assert [n.notify_kind for n in notifier.sent] == [KIND_REMIND_BEFORE_DUE]
    first = notifier.sent[0]
    assert first.escalation_level == 0
    assert first.target_user_id == "u-alice"
    assert first.target_role == "assignee"
    assert str(todo.id) in first.link_url
    assert str(todo.id) in first.body

    # T2: 18:00, the deadline itself -> overdue, still owned by the executor.
    overdue = scanner.run(local(2026, 12, 14, 18, 0))
    assert overdue.overdue_marks == 1
    session.refresh(todo)
    assert todo.overdue_at is not None
    assert todo.escalation_level == 1
    assert [n.notify_kind for n in notifier.sent] == [
        KIND_REMIND_BEFORE_DUE,
        KIND_OVERDUE,
    ]
    assert notifier.sent[-1].escalation_level == 1
    assert notifier.sent[-1].target_user_id == "u-alice"

    # T3: Tuesday 18:00, exactly one working day after the deadline.
    escalation = scanner.run(local(2026, 12, 15, 18, 0))
    assert escalation.escalations == 1
    session.refresh(todo)
    assert todo.escalation_level == 2
    assert todo.escalated_at is not None
    assert [n.notify_kind for n in notifier.sent] == [
        KIND_REMIND_BEFORE_DUE,
        KIND_OVERDUE,
        KIND_ESCALATE_MANAGER,
    ]
    escalated = notifier.sent[-1]
    assert escalated.escalation_level == 2
    assert escalated.target_user_id == "u-bob"
    assert escalated.target_role == "site_manager"
    assert str(todo.id) in escalated.link_url
    assert as_utc(todo.escalated_at) == as_utc(local(2026, 12, 15, 18))


def test_overdue_is_not_marked_one_minute_early(session, make_scanner, notifier):
    template = make_template(session)
    step = make_step(session, template)
    todo = make_todo(session, due_at=local(2026, 12, 14, 18), step=step)
    scanner = make_scanner(notifier=notifier)
    scanner.run(local(2026, 12, 14, 14, 0))

    report = scanner.run(local(2026, 12, 14, 17, 59))
    assert report.overdue_marks == 0
    assert report.escalations == 0
    session.refresh(todo)
    assert todo.overdue_at is None
    assert todo.escalation_level == 0


def test_escalation_waits_for_the_working_day_not_the_calendar_day(
    session, make_scanner, notifier
):
    template = make_template(session)
    step = make_step(session, template)
    todo = make_todo(session, due_at=local(2026, 12, 18, 18), step=step)  # Friday
    scanner = make_scanner(notifier=notifier)

    scanner.run(local(2026, 12, 18, 18, 0))
    session.refresh(todo)
    assert todo.escalation_level == 1

    # Saturday and Sunday are not working days; level 2 waits for Monday.
    saturday = scanner.run(local(2026, 12, 19, 18, 0))
    assert saturday.escalations == 0
    monday_early = scanner.run(local(2026, 12, 21, 17, 59))
    assert monday_early.escalations == 0

    monday = scanner.run(local(2026, 12, 21, 18, 0))
    assert monday.escalations == 1
    session.refresh(todo)
    assert todo.escalation_level == 2
    assert notifier.sent[-1].target_user_id == "u-bob"


def test_reminder_body_states_the_threshold(session, make_scanner, notifier):
    template = make_template(session, remind_before_work_hours=6)
    step = make_step(session, template)
    make_todo(session, due_at=local(2026, 12, 14, 18), step=step)
    scanner = make_scanner(notifier=notifier)
    scanner.run(local(2026, 12, 14, 11, 0))
    assert len(notifier.sent) == 1
    assert "6 个工作小时" in notifier.sent[0].body
