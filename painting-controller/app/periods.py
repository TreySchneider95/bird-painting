"""Accumulation periods: which slice of the detection history one painting shows.

Calendar periods are computed from *local dates* in the configured zone and only
then turned into instants, so a week that contains a daylight-saving change is
167 or 169 hours long rather than drifting by an hour. All instants are aware UTC.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum
from zoneinfo import ZoneInfo


class Mode(StrEnum):
    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"
    YEARLY = "yearly"
    ALL_TIME = "all_time"  # never resets on its own; a manual reset starts a new one
    MANUAL = "manual"  # only POST /reset starts a new painting
    ROLLING = "rolling"  # the last N hours; nothing to archive


CALENDAR_MODES = frozenset({Mode.DAILY, Mode.WEEKLY, Mode.MONTHLY, Mode.YEARLY})

WEEKDAYS = {
    name: index
    for index, name in enumerate(
        ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
    )
}


def local_midnight(day: date, tz: ZoneInfo) -> datetime:
    """The first instant of `day` in `tz`, in UTC.

    `fold=0` resolves both oddities correctly: where a DST jump skips midnight,
    the pre-transition offset lands exactly on the transition (the day's first
    real instant); where midnight happens twice, it picks the first.
    """
    return datetime.combine(day, time(), tzinfo=tz).astimezone(UTC)


def local_date(instant: datetime, tz: ZoneInfo) -> date:
    return instant.astimezone(tz).date()


def floor_midnight(instant: datetime, tz: ZoneInfo) -> datetime:
    return local_midnight(local_date(instant, tz), tz)


def ceil_midnight(instant: datetime, tz: ZoneInfo) -> datetime:
    floor = floor_midnight(instant, tz)
    if floor == instant:
        return floor
    return local_midnight(local_date(instant, tz) + timedelta(days=1), tz)


def is_midnight(instant: datetime, tz: ZoneInfo) -> bool:
    return floor_midnight(instant, tz) == instant


@dataclass(frozen=True)
class Bounds:
    start: datetime | None
    end: datetime | None


def calendar_bounds(mode: Mode, instant: datetime, tz: ZoneInfo, week_start: int = 0) -> Bounds:
    """The calendar period of `mode` that contains `instant`: [start, end)."""
    day = local_date(instant, tz)
    if mode is Mode.DAILY:
        first, after = day, day + timedelta(days=1)
    elif mode is Mode.WEEKLY:
        first = day - timedelta(days=(day.weekday() - week_start) % 7)
        after = first + timedelta(days=7)
    elif mode is Mode.MONTHLY:
        first = day.replace(day=1)
        after = (first + timedelta(days=32)).replace(day=1)
    elif mode is Mode.YEARLY:
        first = day.replace(month=1, day=1)
        after = first.replace(year=first.year + 1)
    else:
        raise ValueError(f"{mode} has no calendar bounds")
    return Bounds(local_midnight(first, tz), local_midnight(after, tz))


def initial_bounds(mode: Mode, instant: datetime, tz: ZoneInfo, week_start: int = 0) -> Bounds:
    """Bounds for a period opened automatically at `instant`."""
    if mode in CALENDAR_MODES:
        return calendar_bounds(mode, instant, tz, week_start)
    return Bounds(None, None)


def reset_bounds(mode: Mode, instant: datetime, tz: ZoneInfo, week_start: int = 0) -> Bounds:
    """Bounds for a period started by hand at `instant`: it begins now and, in a
    calendar mode, still ends on the natural boundary so the cycle stays aligned."""
    if mode in CALENDAR_MODES:
        return Bounds(instant, calendar_bounds(mode, instant, tz, week_start).end)
    return Bounds(instant, None)


def describe(mode: Mode, start: datetime | None, end: datetime | None, tz: ZoneInfo) -> str:
    """A human label for a period, e.g. 'Week of Mon 14 Dec 2026'."""
    if start is None:
        return "All time" if mode is not Mode.ROLLING else "Rolling window"
    local = start.astimezone(tz)
    if mode is Mode.DAILY:
        return local.strftime("%a %d %b %Y")
    if mode is Mode.WEEKLY:
        return "Week of " + local.strftime("%a %d %b %Y")
    if mode is Mode.MONTHLY:
        return local.strftime("%B %Y")
    if mode is Mode.YEARLY:
        return local.strftime("%Y")
    return "Since " + local.strftime("%a %d %b %Y %H:%M")
