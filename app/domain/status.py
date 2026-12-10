"""Todo status vocabulary shared by the scanner and the API."""

from __future__ import annotations

from app.models.sop import ACTIVE_STATUSES, TODO_STATUSES

CLOSED_STATUSES = tuple(status for status in TODO_STATUSES if status not in ACTIVE_STATUSES)

__all__ = ["ACTIVE_STATUSES", "CLOSED_STATUSES", "TODO_STATUSES"]
