from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.channels import Channel, ChannelConfig
from app.clock import RealClock
from app.periods import Mode
from app.sources import aggregate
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


class FakeSource:
    """BirdNET-Go's detections, in memory: feed rows in upstream's shape, read
    back through the same aggregation the live source uses for partial days."""

    def __init__(self, real: FakeReal):
        self._real = real
        self.rows: list[dict] = []

    def add(self, scientific: str, common: str, at: datetime | None = None, confidence: float = 0.9) -> dict:
        at = (at or self._real()).astimezone(CHICAGO)
        row = {
            "id": len(self.rows) + 1,
            "date": at.strftime("%Y-%m-%d"),
            "time": at.strftime("%H:%M:%S"),
            "timestamp": at.isoformat(timespec="seconds"),
            "scientificName": scientific,
            "commonName": common,
            "confidence": confidence,
            "verified": "unverified",
        }
        self.rows.append(row)
        return row

    def _inside(self, lo: datetime | None, hi: datetime | None) -> list[dict]:
        out = []
        for row in self.rows:
            at = datetime.fromisoformat(row["timestamp"])
            if (lo is None or at >= lo) and (hi is None or at < hi):
                out.append(row)
        return sorted(out, key=lambda r: r["timestamp"], reverse=True)

    async def summary(self, lo, hi):
        rows = aggregate(self._inside(lo, hi), CHICAGO)
        return sorted(rows, key=lambda r: (-r["count"], r["scientific_name"]))

    async def recent(self, limit, lo, hi):
        return self._inside(lo, hi)[:limit]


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
def source(real):
    return FakeSource(real)


@pytest.fixture
def make_channel(store, real, source, frame_http, tmp_path):
    def make(mode: Mode = Mode.WEEKLY, frame_url: str | None = "http://frame") -> Channel:
        return Channel(
            ChannelConfig(
                name="live",
                mode=mode,
                tz=CHICAGO,
                frame_url=frame_url,
                archive_dir=tmp_path / "archives",
                settle_seconds=0,
            ),
            RealClock(real),
            source,
            store,
            frame_http,
            sleep=_no_sleep,
        )

    return make
