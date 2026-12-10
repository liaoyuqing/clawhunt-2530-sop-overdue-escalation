"""SOP endpoints: todo list, notify log, my escalations, manual scan."""

from __future__ import annotations

import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import (
    get_clock,
    get_iam,
    get_notifier,
    get_principal,
    get_session,
    get_settings,
    require_scan_admin,
)
from app.config import Settings
from app.domain.clock import Clock, ensure_utc
from app.models.sop import (
    ACTIVE_STATUSES,
    TODO_STATUSES,
    SopNotifyLog,
    SopTodo,
)
from app.schemas.sop import (
    EscalationItem,
    EscalationList,
    NotifyLogList,
    NotifyLogOut,
    PrincipalOut,
    ScanRequest,
    TodoList,
    TodoOut,
)
from app.services.factory import build_scanner
from app.services.iam import IamStub, Principal
from app.services.notifier import Notifier

router = APIRouter(prefix="/api/sop", tags=["sop"])
MAX_PAGE = 200


def _site_name(iam: IamStub, site_id: str) -> str | None:
    resolver = getattr(iam, "site_name", None)
    if resolver is None:
        return None
    return resolver(site_id)


def _link(todo: SopTodo, settings: Settings) -> str:
    return todo.link_url or settings.todo_link(str(todo.id))


def _list_meta(total: int, limit: int, offset: int) -> dict:
    return {"total": total, "limit": limit, "offset": offset}


@router.get("/tasks", response_model=TodoList)
def list_todos(
    status_filter: str | None = Query(default=None, alias="status"),
    site_id: str | None = None,
    assignee_user_id: str | None = None,
    overdue_only: bool = False,
    limit: int = Query(default=50, ge=1, le=MAX_PAGE),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
    iam: IamStub = Depends(get_iam),
    principal: Principal = Depends(get_principal),
) -> TodoList:
    conditions = [SopTodo.org_id == principal.org_id, SopTodo.deleted_at.is_(None)]
    if status_filter is not None:
        if status_filter not in TODO_STATUSES:
            raise HTTPException(
                status_code=422,
                detail="unknown status: " + status_filter,
            )
        conditions.append(SopTodo.status == status_filter)
    if site_id is not None:
        conditions.append(SopTodo.site_id == site_id)
    if assignee_user_id is not None:
        conditions.append(SopTodo.assignee_user_id == assignee_user_id)
    if overdue_only:
        conditions.append(SopTodo.overdue_at.is_not(None))

    total = session.scalar(select(func.count()).select_from(SopTodo).where(*conditions))
    rows = session.scalars(
        select(SopTodo)
        .where(*conditions)
        .order_by(SopTodo.due_at.asc(), SopTodo.id.asc())
        .limit(limit)
        .offset(offset)
    ).all()
    items = [
        TodoOut.from_todo(
            todo,
            link_url=_link(todo, settings),
            site_name=_site_name(iam, todo.site_id),
        )
        for todo in rows
    ]
    return TodoList(items=items, **_list_meta(int(total or 0), limit, offset))


@router.get("/notify-logs", response_model=NotifyLogList)
def list_notify_logs(
    todo_id: uuid.UUID | None = None,
    escalation_level: int | None = Query(default=None, ge=0, le=2),
    notify_kind: str | None = None,
    target_user_id: str | None = None,
    limit: int = Query(default=50, ge=1, le=MAX_PAGE),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_session),
    principal: Principal = Depends(get_principal),
) -> NotifyLogList:
    conditions = [
        SopNotifyLog.org_id == principal.org_id,
        SopNotifyLog.deleted_at.is_(None),
    ]
    if todo_id is not None:
        conditions.append(SopNotifyLog.todo_id == todo_id)
    if escalation_level is not None:
        conditions.append(SopNotifyLog.escalation_level == escalation_level)
    if notify_kind is not None:
        conditions.append(SopNotifyLog.notify_kind == notify_kind)
    if target_user_id is not None:
        conditions.append(SopNotifyLog.target_user_id == target_user_id)
    total = session.scalar(
        select(func.count()).select_from(SopNotifyLog).where(*conditions)
    )
    rows = session.scalars(
        select(SopNotifyLog)
        .where(*conditions)
        .order_by(SopNotifyLog.created_at.asc(), SopNotifyLog.id.asc())
        .limit(limit)
        .offset(offset)
    ).all()
    return NotifyLogList(
        items=[NotifyLogOut.from_row(row) for row in rows],
        **_list_meta(int(total or 0), limit, offset),
    )


@router.get("/escalations/my", response_model=EscalationList)
def my_escalations(
    status_filter: str | None = Query(default=None, alias="status"),
    include_closed: bool = False,
    limit: int = Query(default=50, ge=1, le=MAX_PAGE),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
    iam: IamStub = Depends(get_iam),
    principal: Principal = Depends(get_principal),
) -> EscalationList:
    """Todos escalated to the caller (level 2), newest escalation first."""

    conditions = [
        SopNotifyLog.org_id == principal.org_id,
        SopNotifyLog.escalation_level == 2,
        SopNotifyLog.target_user_id == principal.user_id,
        SopNotifyLog.deleted_at.is_(None),
        SopTodo.deleted_at.is_(None),
        SopTodo.org_id == principal.org_id,
    ]
    if status_filter is not None:
        if status_filter not in TODO_STATUSES:
            raise HTTPException(
                status_code=422,
                detail="unknown status: " + status_filter,
            )
        conditions.append(SopTodo.status == status_filter)
    elif not include_closed:
        conditions.append(SopTodo.status.in_(ACTIVE_STATUSES))

    base = (
        select(SopTodo, SopNotifyLog)
        .join(SopNotifyLog, SopNotifyLog.todo_id == SopTodo.id)
        .where(*conditions)
    )
    total = session.scalar(
        select(func.count())
        .select_from(SopTodo)
        .join(SopNotifyLog, SopNotifyLog.todo_id == SopTodo.id)
        .where(*conditions)
    )
    rows = session.execute(
        base.order_by(SopNotifyLog.created_at.desc(), SopTodo.id.asc())
        .limit(limit)
        .offset(offset)
    ).all()
    items = [
        EscalationItem.from_rows(
            todo,
            log,
            link_url=_link(todo, settings),
            site_name=_site_name(iam, todo.site_id),
        )
        for todo, log in rows
    ]
    return EscalationList(
        principal=PrincipalOut(
            user_id=principal.user_id,
            org_id=principal.org_id,
            role=principal.role,
            display_name=principal.display_name,
        ),
        items=items,
        **_list_meta(int(total or 0), limit, offset),
    )


@router.post("/scan/run")
def run_scan_now(
    payload: ScanRequest | None = None,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
    clock: Clock = Depends(get_clock),
    iam: IamStub = Depends(get_iam),
    notifier: Notifier = Depends(get_notifier),
    principal: Principal = Depends(require_scan_admin),
) -> dict:
    """Run one scan now (ops replay); accepts an explicit instant for backfills."""

    now = clock.now()
    if payload is not None and payload.now is not None:
        try:
            requested = ensure_utc(payload.now)
        except ValueError as exc:
            raise HTTPException(
                status_code=422,
                detail=str(exc),
            ) from exc
        window = timedelta(minutes=settings.scan_replay_window_minutes)
        if abs(requested - now) > window:
            raise HTTPException(
                status_code=422,
                detail=(
                    "now is outside the replay window of "
                    + str(settings.scan_replay_window_minutes)
                    + " minutes"
                ),
            )
        if requested > now + timedelta(minutes=1):
            raise HTTPException(
                status_code=422,
                detail="now is in the future; the scan clock only moves forward",
            )
        now = requested
    scanner = build_scanner(session, settings, iam, notifier=notifier)
    report = scanner.run(now)
    session.commit()
    return report.as_dict()
