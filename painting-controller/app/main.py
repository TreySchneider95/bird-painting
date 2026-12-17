"""FastAPI app: detector facade, lifecycle loop, archive API, virtual display."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from . import api, display, facade
from .channels import Channel, ChannelConfig
from .clock import RealClock
from .config import Settings
from .sources import LiveSource
from .store import Store

log = logging.getLogger("painting-controller")


def create_app(
    settings: Settings | None = None, transport: httpx.AsyncBaseTransport | None = None
) -> FastAPI:
    settings = settings or Settings.from_env()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    archive_dir = settings.data_dir / "archives"
    store = Store(settings.data_dir / "controller.db")
    http = httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=5.0), transport=transport)
    tz = settings.zone

    channels: dict[str, Channel] = {
        "live": Channel(
            ChannelConfig(
                name="live",
                mode=settings.period_mode,
                tz=tz,
                week_start=settings.week_start_index,
                rolling_hours=settings.rolling_hours,
                min_confidence=settings.painting_min_confidence,
                frame_url=settings.live_frame_url,
                frame_public_url=f"http://{settings.public_host}:{settings.live_frame_public_port}",
                archive_dir=archive_dir,
                settle_seconds=settings.archive_settle_seconds,
                tick_seconds=settings.live_tick_seconds,
            ),
            RealClock(),
            LiveSource(http, settings.birdnet_go_url, tz),
            store,
            http,
        )
    }
    frames = {"live": settings.live_frame_url} if settings.live_frame_url else {}

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        tasks = [asyncio.create_task(channel.run(), name=channel.name) for channel in channels.values()]
        log.info("channels: %s", ", ".join(f"{c.name} ({c.mode.value})" for c in channels.values()))
        yield
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await http.aclose()
        store.close()

    app = FastAPI(
        title="Bird painting controller",
        version="0.1.0",
        lifespan=lifespan,
        description="Calendar periods and archives in front of Fugleramme.",
    )
    app.state.channels = channels
    app.state.store = store

    @app.get("/health")
    async def health():
        return {"status": "ok", "channels": {n: c.mode.value for n, c in channels.items()}}

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    async def index():
        return INDEX

    app.include_router(api.build_router(channels, store, archive_dir))
    app.include_router(display.build_router(frames, http))
    app.include_router(facade.build_router(channels, settings.birdnet_go_url.rstrip("/"), http))
    return app


INDEX = """<!doctype html><meta charset=utf-8><title>Bird painting</title>
<style>body{font:16px/1.5 system-ui;margin:2rem auto;max-width:40rem;padding:0 1rem}a{display:block}</style>
<h1>Bird painting</h1><div id=links></div>
<script>
const h = location.hostname, p = location.port;
const links = [
  ["BirdNET-Go (detections)", 8090, "/"],
  ["Painting (Fugleramme)", 8091, "/"],
  ["Virtual e-ink display", p, "/display/"],
  ["Controller API docs", p, "/docs"],
];
document.getElementById("links").innerHTML = links
  .map(([t, port, path]) => `<a href="http://${h}:${port}${path}">${t}</a>`).join("");
</script>"""
