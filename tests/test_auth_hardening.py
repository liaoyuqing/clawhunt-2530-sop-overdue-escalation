"""Hardening: disable the stub header and bound scan replay."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.config import Settings
from app.main import create_app
from app.models.sop import SopNotifyLog
from app.services.notifier import RecordingNotifier
from tests.factories import local
from tests.test_api_escalations import _seed

T3 = local(2026, 12, 15, 18)


def _hardened_client(settings, engine, session_factory, iam) -> TestClient:
    hardened = replace(settings, stub_auth_enabled=False)
    application = create_app(
        settings=hardened,
        engine=engine,
        session_factory=session_factory,
        iam=iam,
        notifier=RecordingNotifier(),
    )
    return TestClient(application)


def test_stub_header_is_rejected_when_stub_auth_is_disabled(
    engine, session_factory, settings, iam
):
    with _hardened_client(settings, engine, session_factory, iam) as client:
        response = client.get(
            "/api/sop/escalations/my", headers={"X-Stub-User": "u-bob"}
        )
    assert response.status_code == 401
    assert "disabled" in response.json()["detail"]
    assert response.headers["www-authenticate"] == "Bearer"


def test_tasks_endpoint_rejects_stub_header_when_disabled(
    engine, session_factory, settings, iam
):
    with _hardened_client(settings, engine, session_factory, iam) as client:
        response = client.get("/api/sop/tasks", headers={"X-Stub-User": "u-bob"})
    assert response.status_code == 401
    assert "disabled" in response.json()["detail"]


def test_scan_run_rejects_an_instant_outside_the_replay_window(
    session, settings, iam, client
):
    _seed(session, settings, iam)
    response = client.post(
        "/api/sop/scan/run",
        headers={"X-Stub-User": "u-dave"},
        json={"now": (T3 + timedelta(hours=3)).isoformat()},
    )
    assert response.status_code == 422
    assert "replay window" in response.json()["detail"]
    assert "60 minutes" in response.json()["detail"]


def test_scan_run_accepts_an_instant_inside_the_replay_window(
    session, settings, iam, client
):
    _seed(session, settings, iam)
    before = session.scalar(select(func.count()).select_from(SopNotifyLog))
    response = client.post(
        "/api/sop/scan/run",
        headers={"X-Stub-User": "u-dave"},
        json={"now": (T3 - timedelta(minutes=30)).isoformat()},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["notifications"] == []
    assert payload["duplicates"] >= 1
    after = session.scalar(select(func.count()).select_from(SopNotifyLog))
    assert after == before


def test_stub_auth_is_disabled_by_default(engine, session_factory, iam):
    default = Settings.from_env({})
    assert default.stub_auth_enabled is False
    application = create_app(
        settings=default,
        engine=engine,
        session_factory=session_factory,
        iam=iam,
        notifier=RecordingNotifier(),
    )
    with TestClient(application) as client:
        response = client.get(
            "/api/sop/escalations/my", headers={"X-Stub-User": "u-bob"}
        )
    assert response.status_code == 401
    assert "disabled" in response.json()["detail"]
    assert response.headers["www-authenticate"] == "Bearer"


def test_scan_run_rejects_a_future_instant(session, settings, iam, client):
    _seed(session, settings, iam)
    response = client.post(
        "/api/sop/scan/run",
        headers={"X-Stub-User": "u-dave"},
        json={"now": (T3 + timedelta(minutes=10)).isoformat()},
    )
    assert response.status_code == 422
    assert "future" in response.json()["detail"]


def test_scan_run_accepts_thirty_seconds_of_clock_skew(session, settings, iam, client):
    _seed(session, settings, iam)
    response = client.post(
        "/api/sop/scan/run",
        headers={"X-Stub-User": "u-dave"},
        json={"now": (T3 + timedelta(seconds=30)).isoformat()},
    )
    assert response.status_code == 200
    assert response.json()["notifications"] == []
