"""Fixtures: isolated schema, injectable clock/calendar/IAM, API client.

The suite runs on SQLite by default. Set SOP_TEST_DATABASE_URL to a
PostgreSQL 16 DSN (e.g. postgresql+psycopg://user:pass@host:5432/db) to run the
exact same tests against PostgreSQL; each test creates its own schema and drops
it afterwards, so no table is shared between runs.
"""

from __future__ import annotations

import os
import uuid
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import create_db_engine, make_session_factory
from app.domain.clock import FrozenClock
from app.domain.work_calendar import WorkCalendar, WorkProfile, fixed_tz
from app.main import create_app
from app.models.base import Base
from app.services.calendar_provider import StaticCalendarProvider
from app.services.iam import IamStub
from app.services.notifier import RecordingNotifier
from app.services.scanner import EscalationPolicy, OverdueScanner
from tests.factories import local

TZ8 = fixed_tz(8)


def _sqlite_or_pg() -> str:
    return os.environ.get("SOP_TEST_DATABASE_URL", "").strip()


@pytest.fixture(scope="session")
def engine() -> Engine:
    url = _sqlite_or_pg() or "sqlite+pysqlite:///:memory:"
    if url.startswith("postgresql"):
        schema = "s2530_" + uuid.uuid4().hex[:8]
        admin = create_engine(url, future=True)
        with admin.begin() as connection:
            connection.execute(text('CREATE SCHEMA "' + schema + '"'))
        eng = create_engine(
            url,
            future=True,
            connect_args={"options": "-csearch_path=" + schema},
        )
        Base.metadata.create_all(eng)
        try:
            yield eng
        finally:
            eng.dispose()
            with admin.begin() as connection:
                connection.execute(text('DROP SCHEMA "' + schema + '" CASCADE'))
            admin.dispose()
    else:
        eng = create_db_engine(url)
        Base.metadata.create_all(eng)
        try:
            yield eng
        finally:
            eng.dispose()


@pytest.fixture(autouse=True)
def _clean_tables(engine: Engine):
    """Empty every table after each test; the schema itself is created once."""

    yield
    with engine.begin() as connection:
        for table in reversed(Base.metadata.sorted_tables):
            connection.execute(table.delete())


@pytest.fixture()
def session_factory(engine: Engine):
    return make_session_factory(engine)


@pytest.fixture()
def session(session_factory) -> Session:
    db = session_factory()
    try:
        yield db
    finally:
        db.rollback()
        db.close()


@pytest.fixture()
def settings() -> Settings:
    return Settings.from_env(
        {
            "SOP_DATABASE_URL": "sqlite+pysqlite:///:memory:",
            "SOP_STUB_AUTH_ENABLED": "true",
        }
    )


@pytest.fixture()
def iam() -> IamStub:
    return IamStub.demo()


@pytest.fixture()
def notifier() -> RecordingNotifier:
    return RecordingNotifier()


@pytest.fixture()
def calendar() -> WorkCalendar:
    return WorkCalendar(profile=WorkProfile(tz_offset_hours=8))


@pytest.fixture()
def make_scanner(session: Session, settings: Settings, iam: IamStub, calendar: WorkCalendar):
    def _make(
        *,
        notifier=None,
        cal: WorkCalendar | None = None,
        policy: EscalationPolicy | None = None,
        directory=None,
    ) -> OverdueScanner:
        return OverdueScanner(
            session,
            calendar_provider=StaticCalendarProvider(cal or calendar),
            notifier=notifier or RecordingNotifier(),
            site_managers=directory or iam,
            policy=policy or EscalationPolicy(),
            lookahead_days=settings.lookahead_days,
            channel=settings.notify_channel,
            link_template=settings.todo_link_template,
            tz=TZ8,
        )

    return _make


@pytest.fixture()
def app(session_factory, engine, settings: Settings, iam: IamStub):
    application = create_app(
        settings=settings,
        engine=engine,
        session_factory=session_factory,
        iam=iam,
        notifier=RecordingNotifier(),
        clock=FrozenClock(local(2026, 12, 15, 18)),
    )
    return application


@pytest.fixture()
def client(app) -> TestClient:
    with TestClient(app) as test_client:
        yield test_client
