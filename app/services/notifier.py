"""Notification channel boundary.

The production deployment picks a channel (in-app inbox, enterprise WeChat,
mail) per SOP template. This ticket ships an in-app channel plus a recording
channel used by the tests, so the scan logic never depends on a vendor SDK and
never sends data outside the tenant.
"""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass, field
from typing import Protocol

LOGGER = logging.getLogger("sop.notify")


@dataclass(frozen=True)
class Notification:
    todo_id: str
    todo_title: str
    escalation_level: int
    notify_kind: str
    target_user_id: str
    target_role: str
    channel: str
    link_url: str
    body: str


class Notifier(Protocol):
    def send(self, notification: Notification) -> str:
        ...


class RecordingNotifier:
    """Collects notifications in memory; used by tests and the demo."""

    def __init__(self) -> None:
        self.sent: list[Notification] = []

    def send(self, notification: Notification) -> str:
        self.sent.append(notification)
        return "rec-" + str(len(self.sent))


class LoggingNotifier:
    """Writes one structured JSON line per notification (in-app channel stub)."""

    def __init__(self, logger: logging.Logger | None = None) -> None:
        self._logger = logger or LOGGER

    def send(self, notification: Notification) -> str:
        message_id = "sop-" + uuid.uuid4().hex[:12]
        self._logger.info(
            json.dumps(
                {
                    "message_id": message_id,
                    "todo_id": notification.todo_id,
                    "target_user_id": notification.target_user_id,
                    "notify_kind": notification.notify_kind,
                    "escalation_level": notification.escalation_level,
                    "channel": notification.channel,
                    "link_url": notification.link_url,
                },
                ensure_ascii=False,
            )
        )
        return message_id


class FailingNotifier:
    """Always raises; used to prove the scan records a failed delivery."""

    def __init__(self, message: str = "channel unavailable") -> None:
        self.sent: list[Notification] = []
        self._message = message

    def send(self, notification: Notification) -> str:
        self.sent.append(notification)
        raise RuntimeError(self._message)
