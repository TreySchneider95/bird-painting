from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.channels import Channel, ChannelConfig
from app.clock import SimClock
from app.periods import Mode
from app.sources import SimSource
from app.store import Store

CHICAGO = ZoneInfo("America/Chicago")
PNG = b"\x89PNG\r\n\x1a\nfake-collage"


class FakeReal:
    """A controllable real-time clock, so tests never sleep or touch the host clock."""

    def __init__(self, start: datetime):
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def tick(self, **kwargs) -> None:
        self.now += timedelta(**kwargs)


def run(coro):
    return asyncio.run(coro)


async def _no_sleep(_seconds: float) -> None:
    return None


@pytest.fixture
def real():
    # Thursday 17 Dec 2026, 09:00 in Chicago.
    return FakeReal(datetime(2026, 12, 17, 15, 0, tzinfo=UTC))


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "controller.db")
    yield s
    s.close()


@pytest.fixture
def frame_calls():
    return []


@pytest.fixture
def frame_http(frame_calls):
    """Stands in for Fugleramme's /collage.png."""

    def handler(request: httpx.Request) -> httpx.Response:
        frame_calls.append(str(request.url))
        if request.url.path == "/collage.png":
            return httpx.Response(200, content=PNG, headers={"ETag": '"abc"'})
        return httpx.Response(404)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.fixture
def make_sim(store, real, frame_http, tmp_path):
    def make(mode: Mode = Mode.WEEKLY, frame_url: str | None = "http://frame") -> tuple[Channel, SimClock]:
        clock = SimClock(store, real=real)
        channel = Channel(
            ChannelConfig(
                name="sim",
                mode=mode,
                tz=CHICAGO,
                frame_url=frame_url,
                archive_dir=tmp_path / "archives",
                settle_seconds=0,
            ),
            clock,
            SimSource(store, clock, CHICAGO),
            store,
            frame_http,
            sleep=_no_sleep,
        )
        return channel, clock

    return make
