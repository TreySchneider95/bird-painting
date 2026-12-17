"""Instant formatting shared by the store and the clock."""

from __future__ import annotations

from datetime import UTC, datetime

_DB_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"


def utcnow() -> datetime:
    return datetime.now(UTC)


def to_db(instant: datetime) -> str:
    """Fixed-width UTC text, so SQLite compares instants as strings correctly."""
    return instant.astimezone(UTC).strftime(_DB_FORMAT)


def from_db(text: str | None) -> datetime | None:
    if not text:
        return None
    return datetime.strptime(text, _DB_FORMAT).replace(tzinfo=UTC)
