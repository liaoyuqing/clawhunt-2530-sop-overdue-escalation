"""Periodic scan worker: configured interval, dependencies and HTTP independence."""

from __future__ import annotations

import json
import logging
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.cli import main as cli_main
from app.config import Settings
from app.db import create_db_engine, make_session_factory
from app.domain.clock import ensure_utc
from app.main import create_app
from app.models.sop import SopNotifyLog
from app.services.iam import DemoUser, IamStub, ROLE_SOP_ADMIN
from app.services.notifier import LoggingNotifier, RecordingNotifier
from app.services.runtime import load_scan_dependencies
from app.services.scanner import OverdueScanner
from app.worker.scan import run_scan_loop
from tests.factories import local, make_step, make_template, make_todo


class StepClock:
    """A fake clock advanced only by the injected sleep."""

    def __init__(self, start):
        self._now = ensure_utc(start)

    def now(self):
        return self._now

    def advance(self, seconds: float) -> None:
        self._now = self._now + timedelta(seconds=seconds)


class ListHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


def _quiet_notifier() -> LoggingNotifier:
    logger = logging.getLogger("tests.scan_worker.quiet")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    logger.handlers.clear()
    logger.addHandler(ListHandler())
    return LoggingNotifier(logger=logger)


def test_worker_interval_comes_from_settings_default_15_and_override(session_factory):
    cases = [({}, 900), ({"SOP_SCAN_INTERVAL_MINUTES": "7"}, 420)]
    for env, expected_seconds in cases:
        settings = Settings.from_env(env)
        assert settings.stub_auth_enabled is False
        clock = StepClock(local(2026, 12, 15, 18))
        sleeps: list[float] = []

        def fake_sleep(seconds, _clock=clock, _sleeps=sleeps):
            _sleeps.append(seconds)
            _clock.advance(seconds)

        reports = run_scan_loop(
            settings=settings,
            session_factory=session_factory,
            notifier=_quiet_notifier(),
            site_managers=IamStub(site_managers={"site-river": "u-real-manager"}),
            clock=clock,
            sleep=fake_sleep,
            max_ticks=3,
        )
        assert len(reports) == 3
        assert sleeps == [expected_seconds, expected_seconds]


def test_worker_calls_run_once_per_tick_with_each_injected_now(session_factory, monkeypatch):
    settings = Settings.from_env({"SOP_SCAN_INTERVAL_MINUTES": "7"})
    start = local(2026, 12, 15, 18)
    clock = StepClock(start)
    sleeps: list[float] = []
    calls = []
    real_run = OverdueScanner.run

    def spy_run(self, now):
        calls.append(now)
        return real_run(self, now)

    monkeypatch.setattr(OverdueScanner, "run", spy_run)

    def fake_sleep(seconds):
        sleeps.append(seconds)
        clock.advance(seconds)

    reports = run_scan_loop(
        settings=settings,
        session_factory=session_factory,
        notifier=_quiet_notifier(),
        site_managers=IamStub(site_managers={"site-river": "u-real-manager"}),
        clock=clock,
        sleep=fake_sleep,
        max_ticks=4,
    )
    base = ensure_utc(start)
    assert len(reports) == 4
    assert len(calls) == 4
    assert calls == [base + timedelta(minutes=7 * i) for i in range(4)]
    assert [report.now for report in reports] == calls
    assert sleeps == [420, 420, 420]


def test_worker_uses_logging_notifier_and_configured_manager_directory(
    session, session_factory, caplog
):
    template = make_template(session)
    step = make_step(session, template)
    make_todo(
        session,
        due_at=local(2026, 12, 14, 18),
        step=step,
        site_id="site-hill",
        assignee_user_id="u-alice",
    )
    session.commit()
    settings = Settings.from_env(
        {"SOP_SITE_MANAGERS_JSON": '{"site-hill": "u-hill-lead"}'}
    )
    assert settings.stub_auth_enabled is False
    dependencies = load_scan_dependencies(settings)
    assert isinstance(dependencies.notifier, LoggingNotifier)
    assert not isinstance(dependencies.notifier, RecordingNotifier)
    assert dependencies.site_managers.manager_of("site-hill") == "u-hill-lead"

    with caplog.at_level(logging.INFO, logger="sop.notify"):
        reports = run_scan_loop(
            settings=settings,
            session_factory=session_factory,
            notifier=dependencies.notifier,
            site_managers=dependencies.site_managers,
            clock=StepClock(local(2026, 12, 15, 18)),
            sleep=lambda seconds: None,
            max_ticks=1,
        )
    assert reports[0].escalations == 1
    with session_factory() as probe:
        rows = probe.scalars(select(SopNotifyLog)).all()
    escalation = [row for row in rows if row.notify_kind == "escalate_manager"]
    assert len(escalation) == 1
    row = escalation[0]
    assert row.target_user_id == "u-hill-lead"
    assert row.delivery_status == "sent"
    assert row.message_id.startswith("sop-")
    assert {item.target_user_id for item in rows} == {"u-alice", "u-hill-lead"}
    notify_payloads = [
        json.loads(record.getMessage())
        for record in caplog.records
        if record.name == "sop.notify"
    ]
    sent_escalation = [
        payload for payload in notify_payloads if payload["notify_kind"] == "escalate_manager"
    ]
    assert len(sent_escalation) == 1
    assert sent_escalation[0]["target_user_id"] == "u-hill-lead"
    assert sent_escalation[0]["message_id"] == row.message_id


def test_scan_dependencies_require_configured_directory_and_never_use_demo():
    with pytest.raises(RuntimeError, match="SOP_SITE_MANAGERS_JSON"):
        load_scan_dependencies(Settings.from_env({}))
    dependencies = load_scan_dependencies(
        Settings.from_env({"SOP_SITE_MANAGERS_JSON": '{"site-x": "u-real-lead"}'})
    )
    assert isinstance(dependencies.notifier, LoggingNotifier)
    assert dependencies.site_managers.manager_of("site-x") == "u-real-lead"
    assert dependencies.site_managers.manager_of("site-hill") is None
    for bad in ["[]", "{}", '{"": "u"}', '{"site-x": ""}', '{"site-x": 3}', "not-json"]:
        with pytest.raises(ValueError):
            load_scan_dependencies(Settings.from_env({"SOP_SITE_MANAGERS_JSON": bad}))


def test_scan_interval_must_be_at_least_one_minute():
    with pytest.raises(ValueError, match="scan_interval_minutes"):
        Settings.from_env({"SOP_SCAN_INTERVAL_MINUTES": "0"})
    with pytest.raises(ValueError, match="scan_interval_minutes"):
        Settings.from_env({"SOP_SCAN_INTERVAL_MINUTES": "-5"})
    assert Settings.from_env({"SOP_SCAN_INTERVAL_MINUTES": "1"}).scan_interval_minutes == 1


def test_worker_delivers_while_http_scan_is_401_with_stub_auth_disabled(
    engine, session, session_factory
):
    template = make_template(session)
    step = make_step(session, template)
    make_todo(session, due_at=local(2026, 12, 14, 18), step=step, site_id="site-hill")
    session.commit()
    settings = Settings.from_env(
        {"SOP_SITE_MANAGERS_JSON": '{"site-hill": "u-hill-lead"}'}
    )
    assert settings.stub_auth_enabled is False
    api_iam = IamStub(
        users=[DemoUser("u-sop-admin", "org-demo", "SOP admin", ROLE_SOP_ADMIN)]
    )
    application = create_app(
        settings=settings,
        engine=engine,
        session_factory=session_factory,
        iam=api_iam,
        notifier=LoggingNotifier(logger=logging.getLogger("tests.scan_worker.api")),
        clock=StepClock(local(2026, 12, 15, 18)),
    )
    with TestClient(application) as client:
        response = client.post("/api/sop/scan/run", headers={"X-Stub-User": "u-sop-admin"})
        assert response.status_code == 401
        assert "disabled" in response.json()["detail"]

    dependencies = load_scan_dependencies(settings)
    reports = run_scan_loop(
        settings=settings,
        session_factory=session_factory,
        notifier=dependencies.notifier,
        site_managers=dependencies.site_managers,
        clock=StepClock(local(2026, 12, 15, 18)),
        sleep=lambda seconds: None,
        max_ticks=1,
    )
    assert reports[0].escalations == 1
    with session_factory() as probe:
        escalation = probe.scalars(
            select(SopNotifyLog).where(SopNotifyLog.notify_kind == "escalate_manager")
        ).one()
    assert escalation.target_user_id == "u-hill-lead"
    assert escalation.delivery_status == "sent"


def test_cli_scan_uses_configured_notifier_and_manager_directory(
    tmp_path, monkeypatch, caplog
):
    monkeypatch.chdir(tmp_path)
    url = "sqlite+pysqlite:///cli-scan.db"
    monkeypatch.setenv("SOP_DATABASE_URL", url)
    monkeypatch.setenv(
        "SOP_SITE_MANAGERS_JSON",
        '{"site-river": "u-river-lead", "site-hill": "u-hill-lead"}',
    )
    monkeypatch.delenv("SOP_STUB_AUTH_ENABLED", raising=False)
    assert cli_main(["init-db"]) == 0
    assert cli_main(["seed-demo"]) == 0
    with caplog.at_level(logging.INFO, logger="sop.notify"):
        assert cli_main(["scan", "--now", "2026-12-15T18:00:00+08:00"]) == 0
    engine = create_db_engine(url)
    try:
        with make_session_factory(engine)() as probe:
            rows = probe.scalars(select(SopNotifyLog)).all()
    finally:
        engine.dispose()
    escalations = [row for row in rows if row.notify_kind == "escalate_manager"]
    assert {row.target_user_id for row in escalations} == {"u-river-lead", "u-hill-lead"}
    assert all(row.target_user_id not in {"u-bob", "u-carol"} for row in rows)
    assert all(row.delivery_status == "sent" for row in rows)
    assert all(row.message_id.startswith("sop-") for row in rows)
    notify_payloads = [
        json.loads(record.getMessage())
        for record in caplog.records
        if record.name == "sop.notify"
    ]
    assert {payload["target_user_id"] for payload in notify_payloads} >= {
        "u-river-lead",
        "u-hill-lead",
    }
