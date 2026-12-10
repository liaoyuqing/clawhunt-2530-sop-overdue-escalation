"""FastAPI application factory.

Runtime singletons (settings, clock, IAM, notifier, session factory) live on
app.state so tests can replace them without touching module globals. The scan
worker calls the same OverdueScanner with an injected instant.
"""

from __future__ import annotations

from fastapi import FastAPI

from app.api.routes_sop import router as sop_router
from app.config import Settings
from app.db import create_db_engine, make_session_factory
from app.domain.clock import Clock, SystemClock
from app.models.base import Base
from app.schemas.sop import HealthOut
from app.services.iam import IamStub
from app.services.notifier import LoggingNotifier, Notifier

SERVICE_NAME = "sop-overdue-escalation"


def create_app(
    *,
    settings: Settings | None = None,
    engine=None,
    session_factory=None,
    clock: Clock | None = None,
    iam: IamStub | None = None,
    notifier: Notifier | None = None,
    create_schema: bool | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    engine = engine or create_db_engine(settings.database_url)
    session_factory = session_factory or make_session_factory(engine)

    app = FastAPI(
        title="会员空间平台 - SOP 待办超时提醒与逐级升级",
        version="1.0.0",
        description="S3-SOP-013 reference implementation (fictional demo data only).",
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.clock = clock or SystemClock()
    app.state.iam = iam or IamStub.demo()
    app.state.notifier = notifier or LoggingNotifier()

    app.include_router(sop_router)

    @app.get("/healthz", response_model=HealthOut, tags=["ops"])
    def healthz() -> HealthOut:
        return HealthOut(status="ok", service=SERVICE_NAME)

    if create_schema is None:
        create_schema = settings.auto_create_schema
    if create_schema:
        # Local/demo convenience only; production schema comes from Alembic.
        Base.metadata.create_all(engine)
    return app


app = create_app()
