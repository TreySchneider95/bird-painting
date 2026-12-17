from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.periods import (
    Mode,
    calendar_bounds,
    ceil_midnight,
    describe,
    floor_midnight,
    local_midnight,
    reset_bounds,
)

CHICAGO = ZoneInfo("America/Chicago")


def at(text: str, tz=CHICAGO) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=tz).astimezone(UTC)


def hours(bounds) -> float:
    return (bounds.end - bounds.start).total_seconds() / 3600


def test_week_starts_monday_midnight_local():
    bounds = calendar_bounds(Mode.WEEKLY, at("2026-12-17T15:30"), CHICAGO)
    assert bounds.start == at("2026-12-14T00:00")
    assert bounds.end == at("2026-12-21T00:00")
    assert bounds.start.astimezone(CHICAGO).weekday() == 0


def test_monday_midnight_belongs_to_the_new_week():
    instant = at("2026-12-21T00:00")
    assert calendar_bounds(Mode.WEEKLY, instant, CHICAGO).start == instant
    assert calendar_bounds(Mode.WEEKLY, instant - timedelta(microseconds=1), CHICAGO).end == instant


def test_configurable_week_start():
    bounds = calendar_bounds(Mode.WEEKLY, at("2026-12-17T12:00"), CHICAGO, week_start=6)  # Sunday
    assert bounds.start == at("2026-12-13T00:00")


@pytest.mark.parametrize(
    ("instant", "expected_hours"),
    [
        ("2026-03-05T12:00", 167),  # spring forward on Sun 8 Mar 2026
        ("2026-10-28T12:00", 169),  # fall back on Sun 1 Nov 2026
        ("2026-12-17T12:00", 168),
    ],
)
def test_dst_weeks_keep_local_midnights(instant, expected_hours):
    bounds = calendar_bounds(Mode.WEEKLY, at(instant), CHICAGO)
    assert hours(bounds) == expected_hours
    assert bounds.start.astimezone(CHICAGO).hour == 0
    assert bounds.end.astimezone(CHICAGO).hour == 0


def test_dst_day_lengths():
    assert hours(calendar_bounds(Mode.DAILY, at("2026-03-08T12:00"), CHICAGO)) == 23
    assert hours(calendar_bounds(Mode.DAILY, at("2026-11-01T12:00"), CHICAGO)) == 25


def test_midnight_skipped_by_dst_is_the_transition():
    # Chile springs forward at local midnight: 2026-09-06 00:00 never happens.
    santiago = ZoneInfo("America/Santiago")
    first = local_midnight(date(2026, 9, 6), santiago)
    assert first.astimezone(santiago).date() == date(2026, 9, 6)
    assert first.astimezone(santiago).hour == 1
    assert (first - timedelta(seconds=1)).astimezone(santiago).date() == date(2026, 9, 5)


def test_month_and_year():
    m = calendar_bounds(Mode.MONTHLY, at("2026-12-17T12:00"), CHICAGO)
    assert (m.start, m.end) == (at("2026-12-01T00:00"), at("2027-01-01T00:00"))
    y = calendar_bounds(Mode.YEARLY, at("2026-02-28T12:00"), CHICAGO)
    assert (y.start, y.end) == (at("2026-01-01T00:00"), at("2027-01-01T00:00"))


def test_floor_and_ceil():
    t = at("2026-12-17T15:30")
    assert floor_midnight(t, CHICAGO) == at("2026-12-17T00:00")
    assert ceil_midnight(t, CHICAGO) == at("2026-12-18T00:00")
    assert ceil_midnight(at("2026-12-17T00:00"), CHICAGO) == at("2026-12-17T00:00")


def test_manual_reset_in_weekly_mode_keeps_the_monday_boundary():
    now = at("2026-12-16T14:05")
    bounds = reset_bounds(Mode.WEEKLY, now, CHICAGO)
    assert bounds.start == now
    assert bounds.end == at("2026-12-21T00:00")
    assert reset_bounds(Mode.MANUAL, now, CHICAGO).end is None


def test_labels():
    start = at("2026-12-14T00:00")
    assert describe(Mode.WEEKLY, start, None, CHICAGO) == "Week of Mon 14 Dec 2026"
    assert describe(Mode.ALL_TIME, None, None, CHICAGO) == "All time"
