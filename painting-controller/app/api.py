"""The controller's own API: painting status, archives, resets and the simulation.

Image delivery is deliberately NOT here: Fugleramme already serves the painting
(/collage.png, /frame.png, /frame.e6) with ETags for low-power clients. This API
adds only what Fugleramme has no notion of: periods, archives and simulation.
"""

from __future__ import annotations

import random
from datetime import timedelta
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .catalog import Catalog, Species
from .channels import Channel
from .clock import SimClock
from .periods import CALENDAR_MODES, Mode, calendar_bounds
from .sources import Unavailable
from .store import Archive, Store
from .timeutil import parse_duration, parse_when, utcnow


class AddDetections(BaseModel):
    species: str = Field(description="Scientific name, common name or catalog alias")
    at: str | None = Field(
        None, description="ISO instant or offset from the simulated now, e.g. '-2h'. Default: now"
    )
    count: int = Field(1, ge=1, le=500)
    spacing: str = Field("2m", description="Gap between repeated detections")
    confidence: float = Field(0.9, ge=0.0, le=1.0)


class Populate(BaseModel):
    species_count: int = Field(8, ge=1, le=60)
    detections_per_species: int = Field(3, ge=1, le=50)
    include_rare: bool = True
    include_no_artwork: bool = False
    seed: int | None = None


class ClockChange(BaseModel):
    speed: float | None = Field(None, ge=0, description="Simulated seconds per real second")
    advance: str | None = Field(None, description="Duration like '6h' or '2d'")
    to_next_boundary: bool = Field(False, description="Jump just past the current period's end")
    set: str | None = Field(None, description="Absolute ISO instant")
    preset: Literal["realtime", "fast-week", "fast-day"] | None = None


PRESETS = {
    "realtime": 1.0,
    "fast-week": 7 * 24 * 3600 / 300,  # one week in five minutes
    "fast-day": 24 * 3600 / 120,  # one day in two minutes
}


def _archive_json(archive: Archive, request: Request) -> dict:
    return {
        "id": archive.id,
        "label": archive.label,
        "mode": archive.mode,
        "start": archive.start.isoformat() if archive.start else None,
        "end": archive.end.isoformat(),
        "created_at": archive.created_at.isoformat(),
        "species_count": len(archive.species),
        "species": archive.species,
        "image_url": str(
            request.url_for("archive_image", name=archive.channel, archive_id=archive.id)
        )
        if archive.image_file
        else None,
        "image_sha256": archive.image_sha256,
        "image_error": archive.image_error,
    }


def build_router(
    channels: dict[str, Channel],
    store: Store,
    sim_clock: SimClock,
    catalog: Catalog,
    archive_dir: Path,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1")

    def channel_for(name: str) -> Channel:
        channel = channels.get(name)
        if channel is None:
            raise HTTPException(404, f"no channel {name!r} (enabled: {', '.join(channels)})")
        return channel

    def sim() -> Channel:
        return channel_for("sim")

    # -- paintings -------------------------------------------------------------

    @router.get("/channels")
    async def list_channels():
        return {
            name: {"mode": c.mode.value, "frame": c.config.frame_public_url}
            for name, c in channels.items()
        }

    @router.get("/{name}/painting")
    async def painting(name: str):
        try:
            return await channel_for(name).painting()
        except Unavailable as error:
            raise HTTPException(502, str(error)) from error

    @router.get("/{name}/history")
    async def history(name: str, request: Request):
        channel_for(name)
        return [_archive_json(a, request) for a in store.archives(name)]

    @router.get("/{name}/history/{archive_id}/image", name="archive_image")
    async def archive_image(name: str, archive_id: int, request: Request):
        archive = store.archive(name, archive_id)
        if archive is None or not archive.image_file:
            raise HTTPException(404, "no image for that archive")
        etag = f'"{archive.image_sha256}"'
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers={"ETag": etag})
        path = archive_dir / archive.image_file
        if not path.is_file():
            raise HTTPException(410, "the archived image file is gone")
        return FileResponse(path, media_type="image/png", headers={"ETag": etag})

    @router.post("/{name}/reset")
    async def reset(name: str, request: Request):
        try:
            archive = await channel_for(name).reset()
        except ValueError as error:
            raise HTTPException(409, str(error)) from error
        except Unavailable as error:
            raise HTTPException(502, f"detector unavailable, nothing reset: {error}") from error
        return {"archived": _archive_json(archive, request), "painting": await channel_for(name).painting()}

    # -- simulation ------------------------------------------------------------

    @router.get("/catalog")
    async def get_catalog():
        return [s.__dict__ for s in catalog.species]

    def resolve(name: str) -> Species:
        try:
            return catalog.resolve(name)
        except KeyError as error:
            raise HTTPException(
                422, f"unknown species {name!r}: use a catalog name or a scientific name"
            ) from error

    @router.get("/sim/clock")
    async def get_clock():
        channel = sim()
        period = channel.period()
        return {
            "now": sim_clock.now().astimezone(channel.config.tz).isoformat(),
            "speed": sim_clock.speed,
            "offset_seconds": round(sim_clock.offset().total_seconds(), 1),
            "period_end": period.end.astimezone(channel.config.tz).isoformat() if period.end else None,
            "presets": PRESETS,
        }

    @router.post("/sim/clock")
    async def change_clock(change: ClockChange):
        try:
            if change.set:
                sim_clock.set(parse_when(change.set, sim_clock.now()))
            if change.advance:
                sim_clock.advance(parse_duration(change.advance))
            if change.to_next_boundary:
                end = sim().period().end
                if end is None:
                    raise ValueError(f"a {sim().mode.value} period has no scheduled end")
                if end > sim_clock.now():
                    sim_clock.set(end + timedelta(seconds=1))
            speed = PRESETS[change.preset] if change.preset else change.speed
            if speed is not None:
                sim_clock.set_speed(speed)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        return await get_clock()

    @router.post("/sim/detections")
    async def add_detections(body: AddDetections):
        species = resolve(body.species)
        try:
            first = parse_when(body.at, sim_clock.now()) if body.at else sim_clock.now()
            spacing = parse_duration(body.spacing)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        channel = sim()
        lo, hi = channel.window()
        before = {row["scientific_name"] for row in await channel.species(lo, hi)}
        added = [
            store.add_sim_detection(
                first + spacing * i, species.scientific, species.common, body.confidence, utcnow()
            )
            for i in range(body.count)
        ]
        in_period = [d for d in added if (lo is None or d.at >= lo) and (hi is None or d.at < hi)]
        return {
            "species": species.__dict__,
            "added": len(added),
            "at": [d.at.isoformat() for d in added],
            "in_current_period": len(in_period),
            "future": sum(d.at > sim_clock.now() for d in added),
            "new_to_painting": species.scientific not in before and bool(in_period),
            "has_artwork": species.artwork,
        }

    @router.get("/sim/detections")
    async def list_detections(limit: int = 100):
        return [
            {
                "id": d.id,
                "at": d.at.isoformat(),
                "scientific": d.scientific,
                "common": d.common,
                "confidence": d.confidence,
            }
            for d in store.sim_detections(None, None, limit=max(1, min(limit, 5000)))
        ]

    @router.post("/sim/populate")
    async def populate(body: Populate):
        """Fill the current simulated period with a plausible mix of species."""
        rng = random.Random(body.seed)
        pool = [
            s
            for s in catalog.species
            if (body.include_rare or s.rarity != "rare")
            and (body.include_no_artwork or s.artwork)
        ]
        weights = [{"common": 6, "uncommon": 2, "rare": 0.5}.get(s.rarity, 1) for s in pool]
        chosen: list[Species] = []
        while pool and len(chosen) < body.species_count:
            pick = rng.choices(range(len(pool)), weights=weights)[0]
            chosen.append(pool.pop(pick))
            weights.pop(pick)
        now = sim_clock.now()
        lo, _ = sim().window()
        start = lo or now - timedelta(days=7)
        span = max((now - start).total_seconds(), 60)
        added = 0
        for species in chosen:
            for _ in range(body.detections_per_species):
                at = start + timedelta(seconds=rng.uniform(0, span))
                store.add_sim_detection(
                    at, species.scientific, species.common, round(rng.uniform(0.75, 0.99), 2), utcnow()
                )
                added += 1
        return {"species": [s.common for s in chosen], "detections": added}

    @router.post("/sim/reset-all")
    async def wipe_simulation(align: Literal["now", "next-period"] = "now"):
        """Delete every simulated detection, the simulated archives and clock.
        Never touches the live channel or BirdNET-Go. `align=next-period` starts
        the simulated clock exactly at the next period boundary (e.g. Monday
        00:00), so a fresh simulated week runs from its very beginning."""
        for file in store.wipe_channel("sim"):
            (archive_dir / file).unlink(missing_ok=True)
        store.wipe_simulation()
        sim_clock.reset()
        channel = sim()
        if align == "next-period" and channel.mode in CALENDAR_MODES:
            bounds = calendar_bounds(channel.mode, sim_clock.now(), channel.config.tz, channel.config.week_start)
            sim_clock.set(bounds.end)
        return await channel.painting()

    @router.get("/sim/boundaries")
    async def boundaries():
        """The next period boundaries, handy when testing DST weeks."""
        channel = sim()
        if channel.mode.value not in ("daily", "weekly", "monthly", "yearly"):
            return []
        instant, out = sim_clock.now(), []
        for _ in range(4):
            bounds = calendar_bounds(Mode(channel.mode), instant, channel.config.tz, channel.config.week_start)
            out.append(
                {
                    "start": bounds.start.astimezone(channel.config.tz).isoformat(),
                    "end": bounds.end.astimezone(channel.config.tz).isoformat(),
                    "hours": (bounds.end - bounds.start).total_seconds() / 3600,
                }
            )
            instant = bounds.end
        return out

    return router
