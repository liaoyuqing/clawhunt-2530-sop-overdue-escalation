"""AC3: level 2 always goes to the manager of the todo's own site."""

from __future__ import annotations

from sqlalchemy import select

from app.models.sop import KIND_ESCALATE_MANAGER, SopNotifyLog
from app.services.iam import DemoUser, IamStub, ROLE_SITE_MANAGER
from app.services.notifier import RecordingNotifier
from tests.factories import local, make_step, make_template, make_todo

DUE = local(2026, 12, 14, 18)
T3 = local(2026, 12, 15, 18)


def _escalations(session) -> dict:
    rows = session.scalars(
        select(SopNotifyLog).where(SopNotifyLog.notify_kind == KIND_ESCALATE_MANAGER)
    ).all()
    return {str(row.todo_id): row for row in rows}


def test_each_backlog_item_escalates_to_its_own_site_manager(session, make_scanner, iam):
    template = make_template(session)
    step = make_step(session, template)
    river = make_todo(session, due_at=DUE, step=step, site_id="site-river", assignee_user_id="u-alice")
    hill = make_todo(
        session,
        due_at=DUE,
        step=step,
        site_id="site-hill",
        assignee_user_id="u-dave",
        title="闭店设备巡检（虚构）",
    )
    scanner = make_scanner(notifier=RecordingNotifier())
    scanner.run(T3)

    rows = _escalations(session)
    assert set(rows) == {str(river.id), str(hill.id)}
    assert rows[str(river.id)].target_user_id == "u-bob"
    assert rows[str(hill.id)].target_user_id == "u-carol"
    assert rows[str(river.id)].target_user_id == iam.manager_of("site-river")
    assert rows[str(hill.id)].target_user_id == iam.manager_of("site-hill")
    for row in rows.values():
        assert row.target_role == "site_manager"
        assert row.escalation_level == 2


def test_manager_lookup_is_not_hardcoded(session, make_scanner):
    """Swap the directory and the escalation target swaps with it."""

    swapped = IamStub(
        users=[
            DemoUser("u-bob", "org-demo", "主管乙（虚构）", ROLE_SITE_MANAGER, ("site-river",)),
            DemoUser("u-carol", "org-demo", "主管丙（虚构）", ROLE_SITE_MANAGER, ("site-hill",)),
        ],
        site_managers={"site-river": "u-carol", "site-hill": "u-bob"},
    )
    template = make_template(session)
    step = make_step(session, template)
    river = make_todo(session, due_at=DUE, step=step, site_id="site-river")
    hill = make_todo(
        session, due_at=DUE, step=step, site_id="site-hill", title="闭店设备巡检（虚构）"
    )
    scanner = make_scanner(notifier=RecordingNotifier(), directory=swapped)
    scanner.run(T3)

    rows = _escalations(session)
    assert rows[str(river.id)].target_user_id == "u-carol"
    assert rows[str(hill.id)].target_user_id == "u-bob"


def test_assignee_never_receives_the_level_two_notification(session, make_scanner, notifier):
    template = make_template(session)
    step = make_step(session, template)
    make_todo(session, due_at=DUE, step=step, site_id="site-river", assignee_user_id="u-alice")
    scanner = make_scanner(notifier=notifier)
    scanner.run(T3)

    level_two = [n for n in notifier.sent if n.escalation_level == 2]
    assert [n.target_user_id for n in level_two] == ["u-bob"]
    assert notifier.sent[-1].target_user_id != "u-alice"


def test_missing_manager_is_reported_and_does_not_silently_escalate(
    session, make_scanner, notifier
):
    class EmptyDirectory:
        def manager_of(self, site_id: str):
            return None

    template = make_template(session)
    step = make_step(session, template)
    make_todo(session, due_at=DUE, step=step, site_id="site-river")
    scanner = make_scanner(notifier=notifier, directory=EmptyDirectory())
    report = scanner.run(T3)

    assert report.escalations == 0
    assert any("no site manager" in failure for failure in report.failures)
    assert _escalations(session) == {}
    # The overdue notice to the executor still goes out; only level 2 is absent.
    assert [n.escalation_level for n in notifier.sent] == [1]


def test_escalation_link_prefers_the_todo_link(session, make_scanner, notifier):
    template = make_template(session)
    step = make_step(session, template)
    make_todo(
        session,
        due_at=DUE,
        step=step,
        link_url="https://sop.example/console/todos/00000000-0000-0000-0000-000000000001",
    )
    scanner = make_scanner(notifier=notifier)
    scanner.run(T3)
    level_two = [n for n in notifier.sent if n.escalation_level == 2]
    assert level_two
    assert level_two[0].link_url.endswith("00000000-0000-0000-0000-000000000001")
    assert level_two[0].link_url in level_two[0].body
