"""Injectable clock plus UTC normalisation helpers.

Business code never calls datetime.now(): the scan task receives an explicit
"now" and the API reads it from app.state.clock, so tests can freeze time
without patching the standard library.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Protocol

UTC = timezone.utc


class Clock(Protocol):
    def now(self) -> datetime:
        ...


class SystemClock:
    """Wall clock (UTC, timezone aware)."""

    def now(self) -> datetime:
        return datetime.now(tz=UTC)


class FrozenClock:
    """Deterministic clock: time only moves when the test moves it."""

    def __init__(self, moment: datetime) -> None:
        self._moment = ensure_utc(moment)

    @property
    def moment(self) -> datetime:
        return self._moment

    def now(self) -> datetime:
        return self._moment

    def set(self, moment: datetime) -> datetime:
        self._moment = ensure_utc(moment)
        return self._moment

    def advance(self, **kwargs) -> datetime:
        self._moment = self._moment + timedelta(**kwargs)
        return self._moment


def ensure_utc(value: datetime) -> datetime:
    """Normalise to UTC; a naive value is rejected instead of guessed.

    SQLite drops tzinfo when reading DateTime(timezone=True), so callers that
    load rows should pass them through as_utc() instead.
    """
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("naive datetime is not allowed; pass a timezone-aware value")
    return value.astimezone(UTC)


def as_utc(value: datetime) -> datetime:
    """Attach UTC to a naive value read back from a database column."""
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def parse_iso(value: str) -> datetime:
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    return ensure_utc(parsed)
