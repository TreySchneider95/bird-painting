"""A channel = a detection source + a clock + a painting lifecycle.

`live` reads BirdNET-Go on real time; `sim` reads simulated detections on the
simulated clock. Both run exactly the same lifecycle code, so the simulation
exercises what the real painting will do.

Lifecycle: the current period is persisted. When the clock passes its end, the
finished painting is archived (Fugleramme's rendered image + the species list
from the source) and the period containing "now" is opened. Because the state
is in SQLite and boundaries are recomputed from local dates, this survives
container restarts, reboots, outages and DST changes: after downtime the next
tick archives the stored period and jumps straight to the current one.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from .clock import Clock
from .periods import Mode, describe, initial_bounds, reset_bounds
from .sources import Source
from .store import Archive, Period, Store

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ChannelConfig:
    name: str
    mode: Mode
    tz: ZoneInfo
    week_start: int = 0
    rolling_hours: float = 168
    min_confidence: float = 0.0
    frame_url: str | None = None  # the Fugleramme painting this channel's detections
    frame_public_url: str | None = None
    archive_dir: Path = Path("/data/archives")
    settle_seconds: float = 8.0  # let Fugleramme catch up before capturing the image
    tick_seconds: float = 30.0


class Channel:
    def __init__(
        self,
        config: ChannelConfig,
        clock: Clock,
        source: Source,
        store: Store,
        http: httpx.AsyncClient,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    ):
        self.config = config
        self.clock = clock
        self.source = source
        self.store = store
        self._http = http
        self._sleep = sleep
        self._lock = asyncio.Lock()

    @property
    def name(self) -> str:
        return self.config.name

    @property
    def mode(self) -> Mode:
        return self.config.mode

    # -- periods -------------------------------------------------------------

    def period(self) -> Period:
        """The current period, opened on first use or when the mode changed."""
        current = self.store.current_period(self.name)
        if current is not None and current.mode == self.mode:
            return current
        now = self.clock.now()
        bounds = initial_bounds(self.mode, now, self.config.tz, self.config.week_start)
        if current is not None:
            log.warning(
                "%s: period mode changed %s -> %s; starting a new period without archiving",
                self.name,
                current.mode,
                self.mode,
            )
        return self.store.open_period(
            self.name, self.mode, bounds.start, bounds.end, "init", closed_at=now if current else None
        )

    def window(self) -> tuple[datetime | None, datetime | None]:
        """The slice of detections the painting shows right now, in source time."""
        if self.mode is Mode.ROLLING:
            return self.clock.now() - timedelta(hours=self.config.rolling_hours), None
        period = self.period()
        return period.start, period.end

    def label(self, period: Period) -> str:
        return describe(Mode(period.mode), period.start, period.end, self.config.tz)

    # -- reading -------------------------------------------------------------

    def keep_summary_row(self, row: dict[str, Any]) -> bool:
        best = row.get("max_confidence")
        return best is None or float(best) >= self.config.min_confidence

    def keep_feed_row(self, row: dict[str, Any]) -> bool:
        return float(row.get("confidence") or 0) >= self.config.min_confidence

    async def species(self, lo: datetime | None, hi: datetime | None) -> list[dict[str, Any]]:
        rows = await self.source.summary(lo, hi)
        return [row for row in rows if self.keep_summary_row(row)]

    async def painting(self) -> dict[str, Any]:
        period = self.period()
        lo, hi = self.window()
        species = await self.species(lo, hi)
        return {
            "channel": self.name,
            "mode": self.mode.value,
            "period": {
                "id": period.id,
                "label": self.label(period) if self.mode is not Mode.ROLLING else describe(Mode.ROLLING, None, None, self.config.tz),
                "start": lo.isoformat() if lo else None,
                "end": hi.isoformat() if hi else None,
                "started_by": period.started_by,
            },
            "clock": self.clock.now().isoformat(),
            "species_count": len(species),
            "species": [_species_entry(row) for row in species],
            "frame": self.config.frame_public_url,
        }

    # -- lifecycle -----------------------------------------------------------

    async def tick(self) -> Archive | None:
        """Close the current period if the clock has passed its end."""
        async with self._lock:
            period = self.period()
            now = self.clock.now()
            if period.end is None or now < period.end:
                return None
            archive = await self._archive(period, period.end)
            bounds = initial_bounds(self.mode, now, self.config.tz, self.config.week_start)
            if bounds.start is not None and bounds.start > period.end:
                log.warning(
                    "%s: clock jumped past %s; periods in between had no ticks and are skipped",
                    self.name,
                    period.end.isoformat(),
                )
            self.store.open_period(
                self.name, self.mode, bounds.start, bounds.end, "auto", closed_at=now
            )
            log.info("%s: archived '%s', new period from %s", self.name, archive.label, bounds.start)
            return archive

    async def reset(self) -> Archive:
        """Archive the painting as it stands and start an empty one now."""
        if self.mode is Mode.ROLLING:
            raise ValueError("a rolling window has nothing to reset")
        async with self._lock:
            period = self.period()
            now = self.clock.now()
            end = min(now, period.end) if period.end else now
            archive = await self._archive(period, end)
            bounds = reset_bounds(self.mode, now, self.config.tz, self.config.week_start)
            self.store.open_period(
                self.name, self.mode, bounds.start, bounds.end, "manual", closed_at=now
            )
            log.info("%s: manual reset; archived '%s'", self.name, archive.label)
            return archive

    async def _archive(self, period: Period, end: datetime) -> Archive:
        existing = self.store.archive_for_period(period.id)
        if existing is not None:  # a crash between archiving and advancing
            return existing
        await self._sleep(self.config.settle_seconds)
        # Raises Unavailable if the detector is down: the tick is retried later
        # and the painting stays on the old period until it can be archived.
        species = await self.species(period.start, end)
        image_file = image_sha = image_error = None
        if self.config.frame_url:
            try:
                response = await self._http.get(self.config.frame_url + "/collage.png", timeout=60)
                response.raise_for_status()
                folder = self.config.archive_dir / self.name
                folder.mkdir(parents=True, exist_ok=True)
                start = (period.start or end).astimezone(self.config.tz)
                name = f"{start:%Y-%m-%d}_{period.mode}_{period.id}.png"
                (folder / name).write_bytes(response.content)
                image_file = f"{self.name}/{name}"
                image_sha = hashlib.sha256(response.content).hexdigest()
            except (httpx.HTTPError, OSError) as error:
                image_error = f"{type(error).__name__}: {error}"
                log.warning("%s: archived without an image: %s", self.name, image_error)
        return self.store.add_archive(
            self.name,
            period,
            self.label(period),
            end,
            [_species_entry(row) for row in species],
            image_file,
            image_sha,
            image_error,
            self.clock.now(),
        )

    async def run(self) -> None:
        """The background lifecycle loop."""
        while True:
            try:
                await self.tick()
            except Exception as error:  # noqa: BLE001 - keep the loop alive, retry next tick
                log.warning("%s: lifecycle tick failed: %s", self.name, error)
            await asyncio.sleep(self.config.tick_seconds)


def _species_entry(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "scientific": row["scientific_name"],
        "common": row.get("common_name") or row["scientific_name"],
        "count": row.get("count", 0),
        "first_heard": row.get("first_heard"),
        "last_heard": row.get("last_heard"),
        "max_confidence": row.get("max_confidence"),
    }
