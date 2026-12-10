"""Request dependencies: session, IAM principal, runtime singletons."""

from __future__ import annotations

from typing import Iterator

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.config import Settings
from app.domain.clock import Clock
from app.services.iam import HEADER_USER, IamAuthError, IamStub, Principal
from app.services.notifier import Notifier


def get_session(request: Request) -> Iterator[Session]:
    factory = request.app.state.session_factory
    session = factory()
    try:
        yield session
    finally:
        session.close()


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_clock(request: Request) -> Clock:
    return request.app.state.clock


def get_iam(request: Request) -> IamStub:
    return request.app.state.iam


def get_notifier(request: Request) -> Notifier:
    return request.app.state.notifier


def get_principal(
    request: Request,
    settings: Settings = Depends(get_settings),
    iam: IamStub = Depends(get_iam),
) -> Principal:
    if not settings.stub_auth_enabled:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="stub header authentication is disabled; use a Bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        return iam.authenticate(request.headers.get(HEADER_USER))
    except IamAuthError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Stub"},
        ) from exc


def require_scan_admin(principal: Principal = Depends(get_principal)) -> Principal:
    if not principal.can_run_scan:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="scan requires the sop_admin or org_admin role",
        )
    return principal
