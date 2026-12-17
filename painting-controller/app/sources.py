"""Where a channel's detections come from, already windowed to a period.

Both sources answer in BirdNET-Go's own `/api/v2` response shapes (the slice
Fugleramme reads), so the facade can hand rows straight to Fugleramme:

  summary rows  {scientific_name, common_name, count, first_heard, last_heard,
                 avg_confidence, max_confidence, ...}
  feed rows     {id, date, time, timestamp, scientificName, commonName,
                 confidence, verified, ...}
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol
from zoneinfo import ZoneInfo

import httpx

from .clock import SimClock
from .periods import ceil_midnight, floor_midnight, local_date
from .store import Store

FEED_MAX = 1000  # BirdNET-Go caps /detections/recent at 1000 rows
API = "/api/v2"


class Unavailable(Exception):
    """The upstream detector could not answer. Never confused with 'no birds'."""


class Source(Protocol):
    async def summary(self, lo: datetime | None, hi: datetime | None) -> list[dict[str, Any]]: ...

    async def recent(
        self, limit: int, lo: datetime | None, hi: datetime | None
    ) -> list[dict[str, Any]]: ...


def stamp(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(UTC) if parsed.tzinfo else None


def _feed_instant(row: dict[str, Any], tz: ZoneInfo) -> datetime | None:
    """A feed row's instant: its own offset-carrying timestamp, else its bare
    station-local date and time (BirdNET-Go before 20260321)."""
    found = stamp(row.get("timestamp"))
    if found:
        return found
    try:
        bare = datetime.fromisoformat(f"{row['date']}T{row['time']}")
    except (KeyError, ValueError):
        return None
    return bare.replace(tzinfo=tz).astimezone(UTC)


def aggregate(rows: Iterable[dict[str, Any]], tz: ZoneInfo) -> list[dict[str, Any]]:
    """Feed rows -> summary rows, false positives excluded as upstream does."""
    groups: dict[str, list[tuple[datetime, dict[str, Any]]]] = {}
    for row in rows:
        if row.get("verified") == "false_positive":
            continue
        at = _feed_instant(row, tz)
        if at is None:
            continue
        groups.setdefault(row["scientificName"], []).append((at, row))
    out = []
    for name, group in groups.items():
        confidences = [float(r.get("confidence") or 0) for _, r in group]
        out.append(
            {
                "scientific_name": name,
                "common_name": group[0][1].get("commonName") or "",
                "count": len(group),
                "first_heard": min(at for at, _ in group).astimezone(tz).isoformat(timespec="seconds"),
                "last_heard": max(at for at, _ in group).astimezone(tz).isoformat(timespec="seconds"),
                "avg_confidence": round(sum(confidences) / len(confidences), 4),
                "max_confidence": max(confidences),
            }
        )
    return out


def merge(parts: Iterable[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Several summaries of disjoint windows -> one, most detections first."""
    merged: dict[str, dict[str, Any]] = {}
    for part in parts:
        for row in part:
            name = row["scientific_name"]
            held = merged.get(name)
            if held is None:
                merged[name] = dict(row)
                continue
            total = held["count"] + row["count"]
            if held.get("avg_confidence") is not None and row.get("avg_confidence") is not None:
                held["avg_confidence"] = round(
                    (held["avg_confidence"] * held["count"] + row["avg_confidence"] * row["count"])
                    / total,
                    4,
                )
            held["count"] = total
            held["max_confidence"] = max(
                held.get("max_confidence") or 0, row.get("max_confidence") or 0
            )
            for field, keep in (("first_heard", min), ("last_heard", max)):
                stamps = [s for s in (held.get(field), row.get(field)) if stamp(s)]
                if stamps:
                    held[field] = keep(stamps, key=lambda s: stamp(s))
    return sorted(merged.values(), key=lambda r: (-r["count"], r["scientific_name"]))


class LiveSource:
    """BirdNET-Go's detections, read through its documented REST API.

    The summary endpoint filters on whole local dates, which is exactly what a
    calendar period is. A window that starts or ends mid-day (a manual reset)
    has its partial days counted off the detection feed instead.
    """

    def __init__(self, client: httpx.AsyncClient, base_url: str, tz: ZoneInfo):
        self._client = client
        self.base_url = base_url.rstrip("/")
        self._tz = tz

    async def _get(self, path: str, **params: Any) -> Any:
        query = {k: v for k, v in params.items() if v not in ("", None)}
        try:
            response = await self._client.get(self.base_url + API + path, params=query)
        except httpx.HTTPError as error:
            raise Unavailable(f"{self.base_url} unreachable: {error}") from error
        if response.status_code != 200:
            raise Unavailable(f"GET {path} answered {response.status_code}")
        return response.json()

    async def summary(self, lo: datetime | None, hi: datetime | None) -> list[dict[str, Any]]:
        if lo is None and hi is None:
            return await self._get("/analytics/species/summary")
        tz = self._tz
        full_lo = ceil_midnight(lo, tz) if lo else None
        full_hi = floor_midnight(hi, tz) if hi else None
        parts: list[list[dict[str, Any]]] = []
        edges: list[tuple[datetime | None, datetime | None]] = []
        if full_lo is None or full_hi is None or full_lo < full_hi:
            start = local_date(full_lo, tz).isoformat() if full_lo else ""
            end = (local_date(full_hi, tz) - timedelta(days=1)).isoformat() if full_hi else ""
            parts.append(
                await self._get("/analytics/species/summary", start_date=start, end_date=end)
            )
            if lo is not None and full_lo is not None and lo < full_lo:
                edges.append((lo, full_lo))
            if hi is not None and full_hi is not None and full_hi < hi:
                edges.append((full_hi, hi))
        else:
            edges.append((lo, hi))
        if edges:
            feed = await self._get("/detections/recent", limit=FEED_MAX)
            for a, b in edges:
                inside = [
                    row
                    for row in feed
                    if (at := _feed_instant(row, tz)) is not None
                    and (a is None or at >= a)
                    and (b is None or at < b)
                ]
                parts.append(aggregate(inside, tz))
        return merge(parts)

    async def recent(
        self, limit: int, lo: datetime | None, hi: datetime | None
    ) -> list[dict[str, Any]]:
        # The window always ends at or after now, so the newest `limit` rows in
        # it are among the newest `limit` rows overall.
        rows = await self._get("/detections/recent", limit=min(max(limit, 1), FEED_MAX))
        return [
            row
            for row in rows
            if (at := _feed_instant(row, self._tz)) is not None
            and (lo is None or at >= lo)
            and (hi is None or at < hi)
        ]


class SimSource:
    """Simulated detections from the controller's own store.

    Stored and reported in simulated time. The facade rebases rows onto real
    time on their way to Fugleramme (see facade.rebase), which judges "new"
    and "recent" against its own wall clock; the controller's own API and the
    archives keep simulated time, so they agree with the period labels.
    """

    def __init__(self, store: Store, clock: SimClock, tz: ZoneInfo):
        self._store = store
        self._clock = clock
        self._tz = tz

    def _local(self, at: datetime) -> datetime:
        return at.astimezone(self._tz)

    def _capped(self, hi: datetime | None) -> datetime:
        """Nothing from the simulated future; a detection stamped exactly now counts."""
        now = self._clock.now() + timedelta(milliseconds=1)
        return now if hi is None or hi > now else hi

    async def summary(self, lo: datetime | None, hi: datetime | None) -> list[dict[str, Any]]:
        rows = self._store.sim_detections(lo, self._capped(hi))
        groups: dict[str, list] = {}
        for row in rows:
            groups.setdefault(row.scientific, []).append(row)
        out = []
        for name, group in groups.items():
            confidences = [r.confidence for r in group]
            out.append(
                {
                    "scientific_name": name,
                    "common_name": group[0].common,
                    "count": len(group),
                    "first_heard": self._local(min(r.at for r in group)).isoformat(timespec="seconds"),
                    "last_heard": self._local(max(r.at for r in group)).isoformat(timespec="seconds"),
                    "avg_confidence": round(sum(confidences) / len(confidences), 4),
                    "max_confidence": max(confidences),
                }
            )
        return sorted(out, key=lambda r: (-r["count"], r["scientific_name"]))

    async def recent(
        self, limit: int, lo: datetime | None, hi: datetime | None
    ) -> list[dict[str, Any]]:
        out = []
        for row in self._store.sim_detections(lo, self._capped(hi), limit=limit):
            at = self._local(row.at)
            out.append(
                {
                    "id": row.id,
                    "date": at.strftime("%Y-%m-%d"),
                    "time": at.strftime("%H:%M:%S"),
                    "timestamp": at.isoformat(timespec="seconds"),
                    "beginTime": at.isoformat(timespec="seconds"),
                    "endTime": (at + timedelta(seconds=3)).isoformat(timespec="seconds"),
                    "speciesCode": "",
                    "scientificName": row.scientific,
                    "commonName": row.common,
                    "confidence": row.confidence,
                    "verified": "unverified",
                    "locked": False,
                    "source": "simulation",
                }
            )
        return out
