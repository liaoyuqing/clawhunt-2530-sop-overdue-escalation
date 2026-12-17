"""Periodic SOP overdue scan worker (python -m app.worker.scan).

Every tick takes the current instant from the injected clock and calls
OverdueScanner.run(now) through run_scan_once.  The loop reads the period from
Settings.scan_interval_minutes (SOP_SCAN_INTERVAL_MINUTES, default 15) and
uses the Notifier and SiteManagerDirectory supplied by the caller.  The worker
never calls POST /api/sop/scan/run, so production stub-auth being disabled
(SOP_STUB_AUTH_ENABLED=false, HTTP 401) cannot block scheduled scans.

Usage:
    python -m app.worker.scan            # run forever, one scan every interval
    python -m app.worker.scan --once     # run one tick and exit
    python -m app.worker.scan --ticks 3  # run a fixed number of ticks
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from datetime import datetime
from typing import Callable

from sqlalchemy.orm import Session

from app.config import Settings
from app.db import create_db_engine, make_session_factory
from app.domain.clock import Clock, SystemClock, ensure_utc
from app.services.factory import build_scanner
from app.services.iam import SiteManagerDirectory
from app.services.notifier import Notifier
from app.services.runtime import load_scan_dependencies
from app.services.scanner import ScanReport

LOGGER = logging.getLogger("sop.scan.worker")


def run_scan_once(
    *,
    settings: Settings,
    session_factory: Callable[[], Session],
    notifier: Notifier,
    site_managers: SiteManagerDirectory,
    now: datetime | None = None,
    clock: Clock | None = None,
) -> ScanReport:
    """Run one OverdueScanner.run(now) in its own session and commit it."""

    instant = now if now is not None else (clock or SystemClock()).now()
    instant = ensure_utc(instant)
    with session_factory() as session:
        scanner = build_scanner(
            session, settings, site_managers, notifier=notifier
        )
        report = scanner.run(instant)
        session.commit()
    return report


def _log_report(logger: logging.Logger, settings: Settings, report: ScanReport) -> None:
    summary = {
        "event": "scan_tick",
        "now": report.now.isoformat(),
        "interval_minutes": settings.scan_interval_minutes,
        "candidates": report.candidates,
        "reminders": report.reminders,
        "overdue_marks": report.overdue_marks,
        "escalations": report.escalations,
        "remind_only_reminders": report.remind_only_reminders,
        "duplicates": report.duplicates,
        "retries": report.retries,
        "failures": len(report.failures),
    }
    logger.info(json.dumps(summary, ensure_ascii=False))
    for failure in report.failures:
        logger.warning("scan failure: %s", failure)


def run_scan_loop(
    *,
    settings: Settings,
    session_factory: Callable[[], Session],
    notifier: Notifier,
    site_managers: SiteManagerDirectory,
    clock: Clock | None = None,
    sleep: Callable[[float], None] = time.sleep,
    max_ticks: int | None = None,
    logger: logging.Logger | None = None,
) -> list[ScanReport]:
    """Tick OverdueScanner.run(now) every configured interval.

    The clock and sleep are injectable so tests can advance time without
    waiting.  After each tick the loop sleeps exactly
    settings.scan_interval_minutes * 60 seconds before the next tick; there is
    no sleep after the final tick when max_ticks is set.
    """

    if max_ticks is not None and max_ticks < 1:
        raise ValueError("max_ticks must be >= 1 or None")
    active_clock = clock or SystemClock()
    active_logger = logger or LOGGER
    interval_seconds = settings.scan_interval_minutes * 60
    reports: list[ScanReport] = []
    while max_ticks is None or len(reports) < max_ticks:
        report = run_scan_once(
            settings=settings,
            session_factory=session_factory,
            notifier=notifier,
            site_managers=site_managers,
            clock=active_clock,
        )
        reports.append(report)
        _log_report(active_logger, settings, report)
        if max_ticks is not None and len(reports) >= max_ticks:
            break
        sleep(interval_seconds)
    return reports


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.worker.scan",
        description="Periodic SOP overdue scan worker (OverdueScanner.run every configured interval).",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true", help="run one scan tick and exit")
    mode.add_argument("--ticks", type=int, default=None, metavar="N", help="stop after N ticks")
    args = parser.parse_args(argv)
    if args.ticks is not None and args.ticks < 1:
        parser.error("--ticks must be >= 1")
    level_name = os.environ.get("SOP_LOG_LEVEL", "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)
    if not isinstance(level, int):
        level = logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    settings = Settings.from_env()
    try:
        dependencies = load_scan_dependencies(settings)
    except (RuntimeError, ValueError) as exc:
        LOGGER.error("scan worker configuration error: %s", exc)
        return 2
    engine = create_db_engine(settings.database_url)
    session_factory = make_session_factory(engine)
    ticks = 1 if args.once else args.ticks
    LOGGER.info(
        "scan worker starting interval_minutes=%s stub_auth_enabled=%s",
        settings.scan_interval_minutes,
        settings.stub_auth_enabled,
    )
    try:
        run_scan_loop(
            settings=settings,
            session_factory=session_factory,
            notifier=dependencies.notifier,
            site_managers=dependencies.site_managers,
            max_ticks=ticks,
            logger=LOGGER,
        )
    except KeyboardInterrupt:
        LOGGER.info("scan worker interrupted; stopping")
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(main())
