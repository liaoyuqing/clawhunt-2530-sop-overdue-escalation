"""Runtime dependency wiring for the scan worker and operator CLI.

The periodic worker must never fall back to RecordingNotifier (memory only,
loses real deliveries) or to IamStub.demo() (fictional managers).  This module
builds the deployment-configured ports of the reference implementation:

* notifications: LoggingNotifier, one structured JSON line per delivery;
* site managers: SOP_SITE_MANAGERS_JSON, a JSON object site_id -> user id.

A deployment that already has S2-IAM or a real notification channel passes
its own Notifier and SiteManagerDirectory to app.worker.scan.run_scan_loop or
run_scan_once; no other code changes are needed.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from app.config import Settings
from app.services.iam import IamStub, SiteManagerDirectory
from app.services.notifier import LoggingNotifier, Notifier


@dataclass(frozen=True)
class ScanDependencies:
    """Ports used by every scheduled or one-shot production scan."""

    notifier: Notifier
    site_managers: SiteManagerDirectory


def parse_site_managers(raw: str) -> dict[str, str]:
    """Parse the configured site_id -> manager user id mapping."""

    text = (raw or "").strip()
    if not text:
        raise RuntimeError(
            "SOP_SITE_MANAGERS_JSON is required: a JSON object mapping site_id to manager user_id"
        )
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError("SOP_SITE_MANAGERS_JSON is not valid JSON: " + str(exc)) from exc
    if (
        not isinstance(data, dict)
        or not data
        or not all(
            isinstance(site, str)
            and site.strip()
            and isinstance(manager, str)
            and manager.strip()
            for site, manager in data.items()
        )
    ):
        raise ValueError(
            "SOP_SITE_MANAGERS_JSON must be a non-empty JSON object of site_id -> manager user_id strings"
        )
    return {site.strip(): manager.strip() for site, manager in data.items()}


def load_scan_dependencies(settings: Settings) -> ScanDependencies:
    """Build configured production ports; never demo/test doubles."""

    return ScanDependencies(
        notifier=LoggingNotifier(),
        site_managers=IamStub(site_managers=parse_site_managers(settings.site_managers_json)),
    )
