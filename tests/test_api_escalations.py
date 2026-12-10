"""GET /api/sop/escalations/my and the operator endpoints, through HTTP."""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient

from app.db import make_session_factory
from app.main import create_app
from app.models.sop import KIND_ESCALATE_MANAGER, STATUS_COMPLETED, SopNotifyLog
from app.services.factory import build_scanner
from app.services.iam import DemoUser, IamStub, ROLE_OPERATOR
from app.services.notifier import RecordingNotifier
from tests.factories import local, make_todo

DUE = local(2026, 12, 14, 18)
T3 = local(2026, 12, 15, 18)


def _seed(session, settings, iam):
    from app.services.demo_data import seed_demo

    seed_demo(session, due_local=DUE)
    session.commit()
    build_scanner(session, settings, iam, notifier=RecordingNotifier()).run(T3)
    session.commit()


def test_manager_sees_only_todos_of_his_own_site(session, settings, iam, client):
    _seed(session, settings, iam)
    bob = client.get("/api/sop/escalations/my", headers={"X-Stub-User": "u-bob"})
    assert bob.status_code == 200
    body = bob.json()
    assert body["principal"]["user_id"] == "u-bob"
    assert body["total"] == 1
    item = body["items"][0]
    assert item["todo"]["site_id"] == "site-river"
    assert item["todo"]["title"] == "闭店安全检查（虚构）"
    assert item["escalation_level"] == 2
    assert item["notify_kind"] == "escalate_manager"
    assert item["target_role"] == "site_manager"
    assert item["target_user_id"] == "u-bob"
    assert item["delivery_status"] == "sent"
    assert str(item["todo"]["todo_id"]) in item["todo"]["link_url"]

    carol = client.get("/api/sop/escalations/my", headers={"X-Stub-User": "u-carol"})
    assert carol.status_code == 200
    assert carol.json()["total"] == 1
    assert carol.json()["items"][0]["todo"]["site_id"] == "site-hill"
    assert carol.json()["items"][0]["todo"]["title"] == "闭店设备巡检（虚构）"


def test_executor_and_admin_have_no_escalations(session, settings, iam, client):
    _seed(session, settings, iam)
    for user in ("u-alice", "u-dave"):
        response = client.get("/api/sop/escalations/my", headers={"X-Stub-User": user})
        assert response.status_code == 200
        assert response.json()["total"] == 0
        assert response.json()["items"] == []


def test_missing_or_unknown_identity_is_rejected(client):
    assert client.get("/api/sop/escalations/my").status_code == 401
    assert (
        client.get(
            "/api/sop/escalations/my", headers={"X-Stub-User": "u-nobody"}
        ).status_code
        == 401
    )


def test_closed_escalation_is_hidden_unless_requested(
    session, settings, iam, client, session_factory
):
    _seed(session, settings, iam)
    with session_factory() as db:
        from sqlalchemy import select

        from app.models.sop import SopTodo

        todo = db.scalars(
            select(SopTodo).where(SopTodo.title == "闭店安全检查（虚构）")
        ).one()
        todo.status = STATUS_COMPLETED
        db.commit()

    hidden = client.get("/api/sop/escalations/my", headers={"X-Stub-User": "u-bob"})
    assert hidden.json()["total"] == 0

    included = client.get(
        "/api/sop/escalations/my?include_closed=true",
        headers={"X-Stub-User": "u-bob"},
    )
    assert included.json()["total"] == 1

    explicit = client.get(
        "/api/sop/escalations/my?status=completed", headers={"X-Stub-User": "u-bob"}
    )
    assert explicit.json()["total"] == 1
    assert explicit.json()["items"][0]["todo"]["status"] == "completed"


def test_unknown_status_filter_is_422(client):
    response = client.get(
        "/api/sop/escalations/my?status=whatever", headers={"X-Stub-User": "u-bob"}
    )
    assert response.status_code == 422


def test_scan_endpoint_requires_an_admin_role(session, settings, iam, client):
    _seed(session, settings, iam)
    forbidden = client.post(
        "/api/sop/scan/run",
        json={"now": "2026-12-15T18:00:00+08:00"},
        headers={"X-Stub-User": "u-alice"},
    )
    assert forbidden.status_code == 403

    ok = client.post(
        "/api/sop/scan/run",
        json={"now": "2026-12-15T18:00:00+08:00"},
        headers={"X-Stub-User": "u-dave"},
    )
    assert ok.status_code == 200
    payload = ok.json()
    assert payload["now"] == "2026-12-15T10:00:00+00:00"
    assert payload["duplicates"] >= 1
    assert payload["notifications"] == []


def test_scan_endpoint_rejects_a_naive_instant(client):
    response = client.post(
        "/api/sop/scan/run",
        json={"now": "2026-12-15T18:00:00"},
        headers={"X-Stub-User": "u-dave"},
    )
    assert response.status_code == 422


def test_todo_list_filters(session, settings, iam, client):
    _seed(session, settings, iam)
    completed = client.get(
        "/api/sop/tasks?status=completed", headers={"X-Stub-User": "u-dave"}
    )
    assert completed.json()["total"] == 1
    assert completed.json()["items"][0]["title"] == "闭店卫生复核（虚构）"

    hill = client.get("/api/sop/tasks?site_id=site-hill", headers={"X-Stub-User": "u-dave"})
    assert hill.json()["total"] == 2

    overdue = client.get("/api/sop/tasks?overdue_only=true", headers={"X-Stub-User": "u-dave"})
    assert overdue.json()["total"] == 3


def test_notify_log_filters(session, settings, iam, client):
    _seed(session, settings, iam)
    bob = client.get(
        "/api/sop/notify-logs?escalation_level=2&target_user_id=u-bob",
        headers={"X-Stub-User": "u-dave"},
    )
    assert bob.json()["total"] == 1
    assert bob.json()["items"][0]["notify_kind"] == "escalate_manager"

    escalations = client.get(
        "/api/sop/notify-logs?notify_kind=escalate_manager",
        headers={"X-Stub-User": "u-dave"},
    )
    assert escalations.json()["total"] == 2


def test_healthz(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "sop-overdue-escalation"}


def test_another_org_sees_nothing(engine, session_factory, settings):
    other = IamStub(
        users=[DemoUser("u-eve", "org-other", "外部用户（虚构）", ROLE_OPERATOR)],
        site_managers={},
    )
    application = create_app(
        settings=settings,
        engine=engine,
        session_factory=session_factory,
        iam=other,
        notifier=RecordingNotifier(),
    )
    with TestClient(application) as other_client:
        response = other_client.get(
            "/api/sop/escalations/my", headers={"X-Stub-User": "u-eve"}
        )
        assert response.status_code == 200
        assert response.json()["total"] == 0


def test_cross_org_escalation_with_the_same_user_id_is_invisible(
    session, settings, iam, client
):
    """A target_user_id collision across orgs must not leak the other org."""

    _seed(session, settings, iam)
    other = make_todo(
        session,
        due_at=DUE,
        org_id="org-other",
        title="别家会所待办（虚构）",
    )
    session.add(
        SopNotifyLog(
            id=uuid.uuid4(),
            todo_id=other.id,
            org_id="org-other",
            site_id=other.site_id,
            escalation_level=2,
            notify_kind=KIND_ESCALATE_MANAGER,
            target_user_id="u-bob",
            target_role="site_manager",
            channel="inapp",
            payload={},
            delivery_status="sent",
            created_at=T3,
            updated_at=T3,
            created_by="test",
        )
    )
    session.commit()

    response = client.get(
        "/api/sop/escalations/my", headers={"X-Stub-User": "u-bob"}
    )
    assert response.status_code == 200
    assert response.json()["total"] == 1
    ids = [item["todo"]["todo_id"] for item in response.json()["items"]]
    assert len(ids) == 1
    assert str(other.id) not in ids
