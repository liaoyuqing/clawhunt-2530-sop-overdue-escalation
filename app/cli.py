"""Operator CLI: init-db, seed-demo, scan (deployment one-shot), demo.

    python -m app.cli init-db
    python -m app.cli seed-demo --due 2026-12-14T18:00:00+08:00
    python -m app.cli scan --now 2026-12-14T14:00:00+08:00   # configured Notifier + manager directory
    python -m app.cli demo                                    # in-memory demo only

`scan` uses load_scan_dependencies (LoggingNotifier + SOP_SITE_MANAGERS_JSON),
never RecordingNotifier or IamStub.demo().  `demo` uses an in-memory SQLite
database, RecordingNotifier and IamStub.demo() purely for a printed
walkthrough; it must not be used for production scans or against production data.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys

from sqlalchemy import select

from app.config import Settings
from app.db import create_db_engine, make_session_factory
from app.domain.clock import parse_iso
from app.models.base import Base
from app.models.sop import SopNotifyLog
from app.services.demo_data import seed_demo
from app.services.factory import build_scanner
from app.services.iam import IamStub
from app.services.notifier import RecordingNotifier
from app.services.runtime import load_scan_dependencies
from app.worker.scan import run_scan_once


def _factory(settings: Settings):
    engine = create_db_engine(settings.database_url)
    return engine, make_session_factory(engine)


def _emit(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def cmd_init_db(args) -> int:
    settings = Settings.from_env()
    engine, _ = _factory(settings)
    Base.metadata.create_all(engine)
    print("schema created")
    return 0


def cmd_seed_demo(args) -> int:
    settings = Settings.from_env()
    engine, factory = _factory(settings)
    Base.metadata.create_all(engine)
    due = parse_iso(args.due)
    with factory() as session:
        ids = seed_demo(session, due_local=due)
        session.commit()
    _emit(
        {
            "template_id": str(ids["template_id"]),
            "step_escalate_id": str(ids["step_escalate_id"]),
            "step_remind_only_id": str(ids["step_remind_only_id"]),
            "todos": {code: str(value) for code, value in ids["todos"].items()},
        }
    )
    return 0


def _configure_scan_logging() -> None:
    """Make LoggingNotifier INFO records visible in standalone CLI runs."""

    level_name = os.environ.get("SOP_LOG_LEVEL", "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)
    if not isinstance(level, int):
        level = logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )


def cmd_scan(args) -> int:
    """One-shot deployment scan using the configured notifier and directory."""

    settings = Settings.from_env()
    _configure_scan_logging()
    try:
        dependencies = load_scan_dependencies(settings)
    except (RuntimeError, ValueError) as exc:
        print("scan configuration error: " + str(exc), file=sys.stderr)
        return 2
    engine, factory = _factory(settings)
    try:
        now = parse_iso(args.now) if args.now else None
        report = run_scan_once(
            settings=settings,
            session_factory=factory,
            notifier=dependencies.notifier,
            site_managers=dependencies.site_managers,
            now=now,
        )
    finally:
        engine.dispose()
    _emit(report.as_dict())
    return 0


def cmd_demo(args) -> int:
    """In-memory demo only: RecordingNotifier + IamStub.demo + memory SQLite.

    Never point this at production data: notifications stay in memory while the
    in-memory log rows read sent; use `scan` or app.worker.scan for real runs.
    """

    settings = Settings.from_env({"SOP_DATABASE_URL": "sqlite+pysqlite:///:memory:"})
    engine = create_db_engine(settings.database_url)
    factory = make_session_factory(engine)
    Base.metadata.create_all(engine)
    due = parse_iso(args.due)
    notifier = RecordingNotifier()
    steps = [
        ("scan before the reminder window", "2026-12-14T10:00:00+08:00"),
        ("reminder window (4 work hours left)", "2026-12-14T14:00:00+08:00"),
        ("due instant", "2026-12-14T18:00:00+08:00"),
        ("one working day after due", "2026-12-15T18:00:00+08:00"),
        ("rerun at the same instant", "2026-12-15T18:00:00+08:00"),
    ]
    with factory() as session:
        ids = seed_demo(session, due_local=due)
        session.commit()
        print("seeded todos: " + json.dumps({k: str(v) for k, v in ids["todos"].items()}, ensure_ascii=False))
        code_by_id = {str(value): code for code, value in ids["todos"].items()}
        for label, instant in steps:
            scanner = build_scanner(session, settings, IamStub.demo(), notifier=notifier)
            report = scanner.run(parse_iso(instant))
            session.commit()
            summary = report.as_dict()
            summary.pop("notifications", None)
            print("\n== " + label + " @ " + instant)
            print(json.dumps(summary, ensure_ascii=False))
            for note in report.notifications:
                print(
                    "   -> " + note["notify_kind"] + " level=" + str(note["escalation_level"])
                    + " to=" + note["target_user_id"] + " (" + note["target_role"] + ")"
                    + " todo=" + note["todo_id"] + " (" + code_by_id.get(note["todo_id"], "?") + ")"
                    + " status=" + note["delivery_status"] + " link=" + note["link_url"]
                )
        rows = session.scalars(select(SopNotifyLog)).all()
        print("\nnotify log rows: " + str(len(rows)))
        for row in sorted(rows, key=lambda r: (r.notify_kind, r.escalation_level)):
            print(
                "   " + row.notify_kind + " level=" + str(row.escalation_level)
                + " target=" + row.target_user_id + " status=" + row.delivery_status
            )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sop-escalation")
    sub = parser.add_subparsers(dest="command", required=True)

    init_db = sub.add_parser("init-db", help="create the schema on the configured database")
    init_db.set_defaults(func=cmd_init_db)

    seed = sub.add_parser("seed-demo", help="insert the fictional demo dataset")
    seed.add_argument("--due", default="2026-12-14T18:00:00+08:00")
    seed.set_defaults(func=cmd_seed_demo)

    scan = sub.add_parser(
        "scan",
        help="run one deployment scan (configured notifier + SOP_SITE_MANAGERS_JSON; never demo doubles)",
    )
    scan.add_argument("--now", default=None)
    scan.set_defaults(func=cmd_scan)

    demo = sub.add_parser(
        "demo",
        help="in-memory demo only (RecordingNotifier + demo directory); never for production",
    )
    demo.add_argument("--due", default="2026-12-14T18:00:00+08:00")
    demo.set_defaults(func=cmd_demo)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
