"""Which todos the scan touches: statuses, soft delete, lookahead, defaults."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from app.models.sop import (
    KIND_ESCALATE_MANAGER,
    STATUS_CANCELLED,
    STATUS_COMPLETED,
    STATUS_IN_PROGRESS,
    STATUS_SKIPPED,
    SopNotifyLog,
)
from tests.factories import local, make_step, make_template, make_todo

DUE = local(2026, 12, 14, 18)
T3 = local(2026, 12, 15, 18)


def test_closed_statuses_are_never_notified(session, make_scanner, notifier):
    template = make_template(session)
    step = make_step(session, template)
    for status in (STATUS_COMPLETED, STATUS_SKIPPED, STATUS_CANCELLED):
        make_todo(session, due_at=DUE, step=step, status=status, title="已关闭待办 " + status)
    report = make_scanner(notifier=notifier).run(T3)
    assert report.candidates == 0
    assert notifier.sent == []
    assert session.scalars(select(SopNotifyLog)).all() == []


def test_in_progress_todo_is_still_scanned(session, make_scanner, notifier):
    template = make_template(session)
    step = make_step(session, template)
    todo = make_todo(session, due_at=DUE, step=step, status=STATUS_IN_PROGRESS)
    report = make_scanner(notifier=notifier).run(T3)
    assert report.candidates == 1
    assert report.escalations == 1
    session.refresh(todo)
    assert todo.escalation_level == 2


def test_soft_deleted_todo_is_skipped(session, make_scanner, notifier):
    template = make_template(session)
    step = make_step(session, template)
    todo = make_todo(session, due_at=DUE, step=step)
    todo.deleted_at = local(2026, 12, 13, 12)
    session.flush()
    report = make_scanner(notifier=notifier).run(T3)
    assert report.candidates == 0
    assert notifier.sent == []


def test_todo_beyond_the_lookahead_is_not_loaded(session, make_scanner, notifier):
    template = make_template(session)
    step = make_step(session, template)
    make_todo(session, due_at=local(2027, 6, 1, 18), step=step)
    report = make_scanner(notifier=notifier).run(T3)
    assert report.candidates == 0
    assert notifier.sent == []


def test_todo_without_a_step_uses_the_deployment_defaults(session, make_scanner, notifier):
    make_todo(session, due_at=DUE, step=None, title="无步骤待办（虚构）")
    scanner = make_scanner(notifier=notifier)
    assert scanner.run(local(2026, 12, 14, 14, 0)).reminders == 1
    assert scanner.run(T3).escalations == 1
    assert [n.notify_kind for n in notifier.sent][-1] == KIND_ESCALATE_MANAGER


def test_empty_scan_reports_zeroes(session, make_scanner, notifier):
    report = make_scanner(notifier=notifier).run(T3)
    payload = report.as_dict()
    assert payload["candidates"] == 0
    assert payload["reminders"] == 0
    assert payload["overdue_marks"] == 0
    assert payload["escalations"] == 0
    assert payload["failures"] == []
    assert payload["now"].endswith("+00:00")


def test_scan_rejects_a_naive_instant(make_scanner, notifier):
    import pytest

    from app.domain.work_calendar import NaiveDateTimeError
    from datetime import datetime

    scanner = make_scanner(notifier=notifier)
    with pytest.raises(ValueError):
        scanner.run(datetime(2026, 12, 14, 18, 0))
