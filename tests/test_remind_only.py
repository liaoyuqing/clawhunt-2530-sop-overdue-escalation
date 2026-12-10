"""AC4: a remind_only step reminds again but never escalates."""

from __future__ import annotations

from sqlalchemy import select

from app.models.sop import (
    KIND_ESCALATE_MANAGER,
    KIND_OVERDUE,
    KIND_REMIND_BEFORE_DUE,
    KIND_REMIND_REPEAT,
    MODE_REMIND_ONLY,
    SopNotifyLog,
)
from tests.factories import local, make_step, make_template, make_todo

DUE = local(2026, 12, 14, 18)


def test_remind_only_step_stops_at_the_executor(session, make_scanner, notifier):
    template = make_template(session)
    step = make_step(session, template, mode=MODE_REMIND_ONLY)
    todo = make_todo(session, due_at=DUE, step=step)
    scanner = make_scanner(notifier=notifier)

    scanner.run(local(2026, 12, 14, 14, 0))
    assert [n.notify_kind for n in notifier.sent] == [KIND_REMIND_BEFORE_DUE]

    scanner.run(local(2026, 12, 14, 18, 0))
    assert [n.notify_kind for n in notifier.sent] == [
        KIND_REMIND_BEFORE_DUE,
        KIND_OVERDUE,
    ]

    report = scanner.run(local(2026, 12, 15, 18, 0))
    assert report.escalations == 0
    assert report.remind_only_reminders == 1
    assert [n.notify_kind for n in notifier.sent] == [
        KIND_REMIND_BEFORE_DUE,
        KIND_OVERDUE,
        KIND_REMIND_REPEAT,
    ]
    repeated = notifier.sent[-1]
    assert repeated.escalation_level == 1
    assert repeated.target_user_id == "u-alice"
    assert repeated.target_role == "assignee"

    session.refresh(todo)
    assert todo.escalation_level == 1
    assert todo.escalated_at is None
    rows = session.scalars(select(SopNotifyLog)).all()
    assert all(row.escalation_level != 2 for row in rows)
    assert not any(row.notify_kind == KIND_ESCALATE_MANAGER for row in rows)


def test_remind_only_rerun_does_not_repeat_the_reminder(session, make_scanner, notifier):
    template = make_template(session)
    step = make_step(session, template, mode=MODE_REMIND_ONLY)
    make_todo(session, due_at=DUE, step=step)
    scanner = make_scanner(notifier=notifier)
    first = scanner.run(local(2026, 12, 15, 18, 0))
    assert first.remind_only_reminders == 1
    sent = list(notifier.sent)

    second = scanner.run(local(2026, 12, 15, 18, 0))
    assert second.remind_only_reminders == 0
    assert second.notifications == []
    assert notifier.sent == sent


def test_remind_only_still_works_without_a_manager(session, make_scanner, notifier):
    class EmptyDirectory:
        def manager_of(self, site_id: str):
            return None

    template = make_template(session)
    step = make_step(session, template, mode=MODE_REMIND_ONLY)
    make_todo(session, due_at=DUE, step=step)
    report = make_scanner(notifier=notifier, directory=EmptyDirectory()).run(
        local(2026, 12, 15, 18, 0)
    )
    assert report.failures == []
    assert report.remind_only_reminders == 1
