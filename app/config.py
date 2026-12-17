"""Environment-only configuration.

Every value comes from an environment variable (or the process environment);
nothing is read from a file and no secret has a default.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import time, timedelta, tzinfo

DEFAULT_TODO_LINK_TEMPLATE = "https://sop.example/console/todos/{todo_id}"
DEFAULT_REMIND_BEFORE_WORK_HOURS = 4


def _env(env: dict, name: str, default: str | None = None) -> str | None:
    value = env.get(name)
    if value is None or value == "":
        return default
    return value


def _env_int(env: dict, name: str, default: int) -> int:
    raw = _env(env, name)
    if raw is None:
        return default
    return int(raw)


def _env_bool(env: dict, name: str, default: bool) -> bool:
    raw = _env(env, name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_time(env: dict, name: str, default: time | None) -> time | None:
    raw = _env(env, name)
    if raw is None:
        return default
    hour, minute = raw.split(":")[:2]
    return time(int(hour), int(minute))


@dataclass(frozen=True)
class Settings:
    """Runtime configuration; construct with Settings.from_env()."""

    database_url: str = "sqlite+pysqlite:///:memory:"
    todo_link_template: str = DEFAULT_TODO_LINK_TEMPLATE
    remind_before_work_hours: int = DEFAULT_REMIND_BEFORE_WORK_HOURS
    escalate_after_work_days: int = 1
    scan_interval_minutes: int = 15
    lookahead_days: int = 14
    tz_offset_hours: int = 8
    work_start: time = time(9, 0)
    work_end: time = time(18, 0)
    break_start: time | None = time(12, 0)
    break_end: time | None = time(13, 0)
    notify_channel: str = "inapp"
    auto_create_schema: bool = False
    stub_auth_enabled: bool = False
    scan_replay_window_minutes: int = 60
    site_managers_json: str = ""

    def __post_init__(self) -> None:
        # The threshold may be tuned per deployment, template or step, but it can
        # never be switched off: "no reminder" is not a supported configuration.
        if self.remind_before_work_hours < 1:
            raise ValueError("remind_before_work_hours must be >= 1")
        if self.scan_replay_window_minutes < 0:
            raise ValueError("scan_replay_window_minutes must be >= 0")
        if self.scan_interval_minutes < 1:
            raise ValueError("scan_interval_minutes must be >= 1")

    @classmethod
    def from_env(cls, env: dict | None = None) -> "Settings":
        source = os.environ if env is None else env
        return cls(
            database_url=_env(source, "SOP_DATABASE_URL", cls.database_url),
            todo_link_template=_env(
                source, "SOP_TODO_LINK_TEMPLATE", DEFAULT_TODO_LINK_TEMPLATE
            ),
            remind_before_work_hours=_env_int(
                source, "SOP_REMIND_BEFORE_WORK_HOURS", DEFAULT_REMIND_BEFORE_WORK_HOURS
            ),
            escalate_after_work_days=_env_int(source, "SOP_ESCALATE_AFTER_WORK_DAYS", 1),
            scan_interval_minutes=_env_int(source, "SOP_SCAN_INTERVAL_MINUTES", 15),
            lookahead_days=_env_int(source, "SOP_LOOKAHEAD_DAYS", 14),
            tz_offset_hours=_env_int(source, "SOP_TZ_OFFSET_HOURS", 8),
            work_start=_env_time(source, "SOP_WORK_START", time(9, 0)),
            work_end=_env_time(source, "SOP_WORK_END", time(18, 0)),
            break_start=_env_time(source, "SOP_BREAK_START", time(12, 0)),
            break_end=_env_time(source, "SOP_BREAK_END", time(13, 0)),
            notify_channel=_env(source, "SOP_NOTIFY_CHANNEL", "inapp"),
            auto_create_schema=_env_bool(source, "SOP_AUTO_CREATE_SCHEMA", False),
            stub_auth_enabled=_env_bool(source, "SOP_STUB_AUTH_ENABLED", False),
            scan_replay_window_minutes=_env_int(
                source, "SOP_SCAN_REPLAY_WINDOW_MINUTES", 60
            ),
            site_managers_json=_env(source, "SOP_SITE_MANAGERS_JSON", ""),
        )

    @property
    def tz(self) -> tzinfo:
        return tzinfo_fixed(self.tz_offset_hours)

    def todo_link(self, todo_id: str) -> str:
        return self.todo_link_template.format(todo_id=str(todo_id))


def tzinfo_fixed(offset_hours: int) -> tzinfo:
    return _FixedOffset(offset_hours)


class _FixedOffset(tzinfo):
    """UTC+offset timezone without a tz database (no DST for the target market)."""

    def __init__(self, hours: int) -> None:
        self._offset = timedelta(hours=hours)

    def utcoffset(self, dt):
        return self._offset

    def tzname(self, dt):
        return "UTC" + str(int(self._offset.total_seconds() // 3600))

    def dst(self, dt):
        return timedelta(0)

    def __repr__(self) -> str:
        return "FixedOffset(" + str(self._offset) + ")"
