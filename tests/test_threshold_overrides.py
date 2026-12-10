"""Threshold precedence: step > template > deployment default (env)."""

from __future__ import annotations

import pytest
from sqlalchemy.exc import IntegrityError

from app.config import Settings
from app.services.scanner import EscalationPolicy
from tests.factories import local, make_step, make_template, make_todo

DUE = local(2026, 12, 14, 18)


def test_template_override_moves_the_reminder_to_09_00(session, make_scanner, notifier):
    template = make_template(session, remind_before_work_hours=8)
    step = make_step(session, template)
    make_todo(session, due_at=DUE, step=step)
    scanner = make_scanner(notifier=notifier)
    assert scanner.run(local(2026, 12, 14, 8, 59)).reminders == 0
    assert scanner.run(local(2026, 12, 14, 9, 0)).reminders == 1


def test_step_override_beats_the_template(session, make_scanner, notifier):
    template = make_template(session, remind_before_work_hours=8)
    step = make_step(session, template, remind_before_work_hours=2)
    make_todo(session, due_at=DUE, step=step)
    scanner = make_scanner(notifier=notifier)
    assert scanner.run(local(2026, 12, 14, 15, 59)).reminders == 0
    assert scanner.run(local(2026, 12, 14, 16, 0)).reminders == 1


def test_step_escalation_days_beat_the_template(session, make_scanner, notifier):
    template = make_template(session, escalation_after_work_days=1)
    step = make_step(session, template, escalation_after_work_days=2)
    todo = make_todo(session, due_at=DUE, step=step)
    scanner = make_scanner(notifier=notifier)
    assert scanner.run(local(2026, 12, 15, 18, 0)).escalations == 0
    session.refresh(todo)
    assert todo.escalation_level == 1
    assert scanner.run(local(2026, 12, 16, 18, 0)).escalations == 1
    session.refresh(todo)
    assert todo.escalation_level == 2


def test_template_escalation_days_apply_when_the_step_has_no_override(
    session, make_scanner, notifier
):
    template = make_template(session, escalation_after_work_days=2)
    step = make_step(session, template, escalation_after_work_days=None)
    make_todo(session, due_at=DUE, step=step)
    scanner = make_scanner(notifier=notifier)
    assert scanner.run(local(2026, 12, 15, 18, 0)).escalations == 0
    assert scanner.run(local(2026, 12, 16, 18, 0)).escalations == 1


def test_default_threshold_is_four_working_hours():
    assert Settings.from_env({}).remind_before_work_hours == 4
    assert EscalationPolicy().remind_before_work_hours == 4


def test_settings_reject_zero_and_accept_a_positive_override():
    # The threshold can be tuned but never switched off.
    with pytest.raises(ValueError, match="must be >= 1"):
        Settings.from_env({"SOP_REMIND_BEFORE_WORK_HOURS": "0"})
    assert Settings.from_env({"SOP_REMIND_BEFORE_WORK_HOURS": "1"}).remind_before_work_hours == 1


def test_policy_rejects_zero_reminder_hours():
    with pytest.raises(ValueError, match="must be >= 1"):
        EscalationPolicy(remind_before_work_hours=0)
    assert EscalationPolicy(remind_before_work_hours=1).remind_before_work_hours == 1


def test_database_rejects_zero_reminder_hours(session):
    with pytest.raises(IntegrityError):
        make_template(session, code="zero-hours", remind_before_work_hours=0)
    session.rollback()
    template = make_template(session, code="valid-hours", remind_before_work_hours=None)
    with pytest.raises(IntegrityError):
        make_step(session, template, remind_before_work_hours=0)
    session.rollback()


def test_policy_defaults_apply_when_nothing_overrides(session, make_scanner, notifier):
    template = make_template(session, remind_before_work_hours=None, escalation_after_work_days=None)
    step = make_step(session, template)
    make_todo(session, due_at=DUE, step=step)
    scanner = make_scanner(notifier=notifier, policy=EscalationPolicy(6, 2))
    assert scanner.run(local(2026, 12, 14, 11, 0)).reminders == 1
    assert scanner.run(local(2026, 12, 15, 18, 0)).escalations == 0
    assert scanner.run(local(2026, 12, 16, 18, 0)).escalations == 1


def test_settings_read_every_threshold_from_the_environment():
    settings = Settings.from_env(
        {
            "SOP_REMIND_BEFORE_WORK_HOURS": "6",
            "SOP_ESCALATE_AFTER_WORK_DAYS": "3",
            "SOP_SCAN_INTERVAL_MINUTES": "15",
            "SOP_TODO_LINK_TEMPLATE": "https://sop.example/t/{todo_id}",
            "SOP_TZ_OFFSET_HOURS": "8",
        }
    )
    assert settings.remind_before_work_hours == 6
    assert settings.escalate_after_work_days == 3
    assert settings.scan_interval_minutes == 15
    assert settings.todo_link("abc") == "https://sop.example/t/abc"
    assert settings.tz_offset_hours == 8


def test_scan_interval_default_is_fifteen_minutes():
    assert Settings.from_env({}).scan_interval_minutes == 15
