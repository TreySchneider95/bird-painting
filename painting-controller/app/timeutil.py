"""Instant parsing and formatting shared by the store, the sources and the API."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

_DB_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"
_DURATION = re.compile(r"^\s*([+-])?\s*(\d+(?:\.\d+)?)\s*([smhdw])\s*$")
_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}


def utcnow() -> datetime:
    return datetime.now(UTC)


def to_db(instant: datetime) -> str:
    """Fixed-width UTC text, so SQLite compares instants as strings correctly."""
    return instant.astimezone(UTC).strftime(_DB_FORMAT)


def from_db(text: str | None) -> datetime | None:
    if not text:
        return None
    return datetime.strptime(text, _DB_FORMAT).replace(tzinfo=UTC)


def parse_instant(text: str) -> datetime:
    """ISO 8601; a stamp without an offset is rejected rather than guessed."""
    value = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    if value.tzinfo is None:
        raise ValueError(f"{text!r} has no UTC offset")
    return value.astimezone(UTC)


def parse_duration(text: str) -> timedelta:
    """'90s', '15m', '2h', '-1d', '1w' -> timedelta."""
    match = _DURATION.match(text)
    if not match:
        raise ValueError(f"{text!r} is not a duration like 30s, 15m, 2h, 1d or 1w")
    sign, amount, unit = match.groups()
    seconds = float(amount) * _UNITS[unit]
    return timedelta(seconds=-seconds if sign == "-" else seconds)


def parse_when(text: str, now: datetime) -> datetime:
    """An absolute ISO instant, or a duration relative to `now` ('-2h', '+30m')."""
    try:
        return now + parse_duration(text)
    except ValueError:
        return parse_instant(text)
