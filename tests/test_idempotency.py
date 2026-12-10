"""AC2: rerunning the scan never sends the same notification twice."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.db import dialect_insert
from app.models.sop import (
    DELIVERY_FAILED,
    DELIVERY_SENT,
    KIND_ESCALATE_MANAGER,
    KIND_OVERDUE,
    SopNotifyLog,
)
from app.services.notifier import FailingNotifier, RecordingNotifier
from tests.factories import local, make_step, make_template, make_todo

DUE = local(2026, 12, 14, 18)
T3 = local(2026, 12, 15, 18)


def _seed(session, *, site_id: str = "site-river"):
    template = make_template(session)
    step = make_step(session, template)
    return make_todo(session, due_at=DUE, step=step, site_id=site_id)


def test_second_run_at_the_same_instant_sends_nothing(session, make_scanner, notifier):
    todo = _seed(session)
    scanner = make_scanner(notifier=notifier)

    first = scanner.run(T3)
    assert first.escalations == 1
    session.refresh(todo)
    assert todo.escalation_level == 2
    sent = list(notifier.sent)
    assert [n.notify_kind for n in sent] == [KIND_OVERDUE, KIND_ESCALATE_MANAGER]
    rows = session.scalars(select(SopNotifyLog)).all()
    assert len(rows) == 2

    second = scanner.run(T3)
    assert second.notifications == []
    assert second.escalations == 0
    assert second.duplicates == 2
    assert notifier.sent == sent
    assert len(session.scalars(select(SopNotifyLog)).all()) == 2


def test_three_consecutive_runs_keep_one_row_per_kind(session, make_scanner, notifier):
    _seed(session)
    scanner = make_scanner(notifier=notifier)
    for _ in range(3):
        scanner.run(T3)
    rows = session.scalars(select(SopNotifyLog)).all()
    assert len(rows) == 2
    assert sorted(row.notify_kind for row in rows) == [
        KIND_ESCALATE_MANAGER,
        KIND_OVERDUE,
    ]
    assert all(row.delivery_status == DELIVERY_SENT for row in rows)
    assert len(notifier.sent) == 2


def test_second_scanner_instance_on_the_same_database_is_deduped(
    session, make_scanner, notifier
):
    _seed(session)
    first_scanner = make_scanner(notifier=notifier)
    first_scanner.run(T3)

    second_notifier = RecordingNotifier()
    second_scanner = make_scanner(notifier=second_notifier)
    report = second_scanner.run(T3)
    assert report.notifications == []
    assert second_notifier.sent == []
    assert len(session.scalars(select(SopNotifyLog)).all()) == 2


def test_database_unique_key_rejects_a_manual_duplicate(session):
    todo = _seed(session)
    common = dict(
        todo_id=todo.id,
        org_id="org-demo",
        site_id=todo.site_id,
        target_user_id="u-alice",
        target_role="assignee",
        channel="inapp",
        payload={},
        created_by="test",
    )
    session.add(
        SopNotifyLog(escalation_level=1, notify_kind=KIND_OVERDUE, **common)
    )
    session.flush()
    session.add(
        SopNotifyLog(escalation_level=1, notify_kind=KIND_OVERDUE, **common)
    )
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


def test_on_conflict_returning_is_the_same_claim_on_both_databases(session):
    """First claim returns the id; the duplicate claim returns None.

    The exact same assertion runs under SQLite and PostgreSQL because the
    suite is executed twice with two SOP_TEST_DATABASE_URL values.
    """

    todo = _seed(session)

    def claim():
        statement = (
            dialect_insert(session, SopNotifyLog)
            .values(
                id=uuid.uuid4(),
                todo_id=todo.id,
                org_id=todo.org_id,
                site_id=todo.site_id,
                escalation_level=1,
                notify_kind=KIND_OVERDUE,
                target_user_id="u-alice",
                target_role="assignee",
                channel="inapp",
                payload={},
                delivery_status="pending",
                created_at=T3,
                updated_at=T3,
                created_by="test",
            )
            .on_conflict_do_nothing(
                index_elements=["todo_id", "escalation_level", "notify_kind"]
            )
            .returning(SopNotifyLog.id)
        )
        return session.execute(statement).scalar_one_or_none()

    first = claim()
    second = claim()
    assert first is not None
    assert second is None
    assert session.get(SopNotifyLog, first).delivery_status == "pending"


def test_failed_delivery_is_retried_once_and_then_deduped(session, make_scanner):
    _seed(session)
    failing = FailingNotifier()
    broken = make_scanner(notifier=failing)
    first = broken.run(local(2026, 12, 14, 18, 0))
    assert first.failures
    assert len(failing.sent) == 1
    row = session.scalars(
        select(SopNotifyLog).where(SopNotifyLog.notify_kind == KIND_OVERDUE)
    ).one()
    assert row.delivery_status == DELIVERY_FAILED
    assert row.error is not None

    recording = RecordingNotifier()
    fixed = make_scanner(notifier=recording)
    second = fixed.run(local(2026, 12, 14, 18, 0))
    assert second.retries == 1
    assert second.duplicates == 0
    assert [n.notify_kind for n in recording.sent] == [KIND_OVERDUE]
    session.refresh(row)
    assert row.delivery_status == DELIVERY_SENT

    third = fixed.run(local(2026, 12, 14, 18, 0))
    assert third.retries == 0
    assert third.duplicates == 1
    assert len(recording.sent) == 1
