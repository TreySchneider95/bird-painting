"""The BirdNET-Go-shaped API that Fugleramme reads, against a fake BirdNET-Go."""

from __future__ import annotations

import gzip
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.clock import RealClock
from app.config import Settings
from app.main import create_app

from .conftest import PNG, FakeReal

CATALOG = Path(__file__).parents[2] / "catalog" / "species.json"


class FakeBirdNET:
    """Records requests and answers like BirdNET-Go's /api/v2."""

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.summary = [
            {"scientific_name": "Cardinalis cardinalis", "common_name": "Northern Cardinal", "count": 4,
             "first_heard": "2026-12-14T07:00:00-06:00", "last_heard": "2026-12-17T08:00:00-06:00",
             "avg_confidence": 0.9, "max_confidence": 0.95},
            {"scientific_name": "Junco hyemalis", "common_name": "Dark-eyed Junco", "count": 1,
             "first_heard": "2026-12-15T07:00:00-06:00", "last_heard": "2026-12-15T07:00:00-06:00",
             "avg_confidence": 0.61, "max_confidence": 0.61},
        ]
        self.feed = [
            # newest first, as upstream
            {"id": 9, "date": "2026-12-17", "time": "11:00:00", "timestamp": "2026-12-17T11:00:00-06:00",
             "scientificName": "Cyanocitta cristata", "commonName": "Blue Jay", "confidence": 0.8,
             "verified": "false_positive"},
            {"id": 8, "date": "2026-12-17", "time": "10:00:00", "timestamp": "2026-12-17T10:00:00-06:00",
             "scientificName": "Sitta carolinensis", "commonName": "White-breasted Nuthatch",
             "confidence": 0.88, "verified": "unverified"},
            {"id": 7, "date": "2026-12-17", "time": "08:00:00", "timestamp": "2026-12-17T08:00:00-06:00",
             "scientificName": "Cardinalis cardinalis", "commonName": "Northern Cardinal",
             "confidence": 0.9, "verified": "unverified"},
            {"id": 1, "date": "2026-12-12", "time": "08:00:00", "timestamp": "2026-12-12T08:00:00-06:00",
             "scientificName": "Bubo virginianus", "commonName": "Great Horned Owl",
             "confidence": 0.9, "verified": "unverified"},
        ]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if request.url.host == "frame":
            if request.headers.get("if-none-match") == '"v1"':
                return httpx.Response(304, headers={"ETag": '"v1"'})
            return httpx.Response(200, content=PNG, headers={"ETag": '"v1"', "Content-Type": "image/png",
                                                              "Fugleramme-Rotation": "0"})
        if path == "/api/v2/analytics/species/summary":
            return httpx.Response(200, json=self.summary)
        if path == "/api/v2/detections/recent":
            limit = int(request.url.params.get("limit", 10))
            return httpx.Response(200, json=self.feed[:limit])
        if path == "/api/v2/species/dictionary/en":
            body = gzip.compress(json.dumps({"Cardinalis cardinalis": "Northern Cardinal"}).encode())
            return httpx.Response(200, content=body, headers={
                "Content-Encoding": "gzip", "ETag": '"dict"', "Content-Type": "application/json"})
        if path == "/api/v2/auth/login":
            return httpx.Response(200, json={"success": True, "redirectUrl": "/api/v2/auth/callback?code=x"})
        return httpx.Response(404, json={"error": "Not found"})

    def summary_params(self) -> list[dict]:
        return [dict(r.url.params) for r in self.requests if r.url.path.endswith("/species/summary")]


@pytest.fixture
def birdnet():
    return FakeBirdNET()


@pytest.fixture
def real():
    return FakeReal(datetime(2026, 12, 17, 18, 0, tzinfo=UTC))  # Thu 12:00 CST


@pytest.fixture
def client(tmp_path, birdnet, real):
    settings = Settings(
        data_dir=tmp_path,
        catalog_path=CATALOG,
        birdnet_go_url="http://bng",
        live_channel_enabled=True,
        live_frame_url="http://frame",
        sim_frame_url="http://frame",
        archive_settle_seconds=0,
    )
    app = create_app(settings, transport=httpx.MockTransport(birdnet))
    app.state.channels["live"].clock = RealClock(real)
    sim = app.state.channels["sim"]
    sim.clock._real = real
    sim.source._clock._real = real
    return TestClient(app)  # no `with`: the background lifecycle loops stay off


def test_live_summary_is_clipped_to_the_calendar_week(client, birdnet):
    rows = client.get("/live/api/v2/analytics/species/summary").json()
    assert [r["scientific_name"] for r in rows] == ["Cardinalis cardinalis", "Junco hyemalis"]
    assert birdnet.summary_params()[-1] == {"start_date": "2026-12-14", "end_date": "2026-12-20"}


def test_requested_dates_intersect_the_week(client, birdnet):
    client.get("/live/api/v2/analytics/species/summary?start_date=2026-12-10&end_date=2026-12-17")
    assert birdnet.summary_params()[-1] == {"start_date": "2026-12-14", "end_date": "2026-12-17"}
    before = len(birdnet.requests)
    assert client.get("/live/api/v2/analytics/species/summary?start_date=2026-12-01&end_date=2026-12-05").json() == []
    assert len(birdnet.requests) == before  # nothing to ask upstream


def test_recent_drops_rows_from_before_the_week(client):
    rows = client.get("/live/api/v2/detections/recent?limit=10").json()
    assert [r["id"] for r in rows] == [9, 8, 7]


def test_min_confidence_filter(tmp_path, birdnet, real):
    settings = Settings(data_dir=tmp_path, catalog_path=CATALOG, birdnet_go_url="http://bng",
                        live_channel_enabled=True, painting_min_confidence=0.7)
    app = create_app(settings, transport=httpx.MockTransport(birdnet))
    app.state.channels["live"].clock = RealClock(real)
    rows = TestClient(app).get("/live/api/v2/analytics/species/summary").json()
    assert [r["scientific_name"] for r in rows] == ["Cardinalis cardinalis"]


def test_after_a_midday_reset_partial_days_come_from_the_feed(client, birdnet, real):
    real.tick(hours=-3)  # reset at Thu 09:00 CST
    assert client.post("/api/v1/live/reset").status_code == 200
    real.tick(hours=3)
    rows = client.get("/live/api/v2/analytics/species/summary").json()
    # Full days Fri..Sun from the summary endpoint ...
    assert birdnet.summary_params()[-1] == {"start_date": "2026-12-18", "end_date": "2026-12-20"}
    by_name = {r["scientific_name"]: r for r in rows}
    # ... plus Thursday after 09:00 off the feed: the nuthatch at 10:00 counts,
    # the cardinal at 08:00 is before the reset, the false-positive jay never counts.
    assert by_name["Sitta carolinensis"]["count"] == 1
    assert by_name["Cardinalis cardinalis"]["count"] == 4  # summary rows only (fake ignores dates)
    assert "Cyanocitta cristata" not in by_name


def test_reset_archives_the_image(client, tmp_path):
    archived = client.post("/api/v1/live/reset").json()["archived"]
    assert archived["species_count"] == 3  # Mon-Wed summary + Thursday morning off the feed
    image = client.get(archived["image_url"])
    assert image.content == PNG
    assert client.get(archived["image_url"], headers={"If-None-Match": image.headers["etag"]}).status_code == 304


def test_names_pass_through_with_their_etag(client):
    response = client.get("/live/api/v2/species/dictionary/en", headers={"Accept-Encoding": "gzip"})
    assert response.headers["etag"] == '"dict"'
    assert response.json() == {"Cardinalis cardinalis": "Northern Cardinal"}


def test_login_callback_stays_inside_the_channel(client):
    body = client.post("/live/api/v2/auth/login", json={"username": "u", "password": "p"}).json()
    assert body["redirectUrl"] == "/live/api/v2/auth/callback?code=x"


def test_unknown_channel(client):
    assert client.get("/nope/api/v2/ping").status_code == 404


def test_sim_detections_reach_the_sim_facade_only(client, real):
    added = client.post("/api/v1/sim/detections", json={"species": "cardinal"}).json()
    assert added["new_to_painting"] is True
    assert added["species"]["scientific"] == "Cardinalis cardinalis"
    sim_rows = client.get("/sim/api/v2/analytics/species/summary").json()
    assert [r["scientific_name"] for r in sim_rows] == ["Cardinalis cardinalis"]
    again = client.post("/api/v1/sim/detections", json={"species": "Northern Cardinal"}).json()
    assert again["new_to_painting"] is False
    assert client.get("/sim/api/v2/analytics/species/summary").json()[0]["count"] == 2


def test_sim_stamps_are_rebased_onto_real_time(client, real):
    client.post("/api/v1/sim/clock", json={"advance": "2d"})
    client.post("/api/v1/sim/detections", json={"species": "robin", "at": "-3h"})
    row = client.get("/sim/api/v2/detections/recent?limit=1").json()[0]
    shown = datetime.fromisoformat(row["timestamp"])
    assert shown == real.now - timedelta(hours=3)  # 3 h before *real* now, not sim now
    assert (row["date"], row["time"]) == (shown.strftime("%Y-%m-%d"), shown.strftime("%H:%M:%S"))
    summary = client.get("/sim/api/v2/analytics/species/summary").json()[0]
    assert datetime.fromisoformat(summary["first_heard"]) == real.now - timedelta(hours=3)


def test_the_controller_api_and_archives_keep_simulated_time(client, real):
    client.post("/api/v1/sim/clock", json={"advance": "2d"})
    client.post("/api/v1/sim/detections", json={"species": "robin", "at": "-3h"})
    sim_now = datetime.fromisoformat(client.get("/api/v1/sim/clock").json()["now"])
    entry = client.get("/api/v1/sim/painting").json()["species"][0]
    assert datetime.fromisoformat(entry["first_heard"]) == sim_now.replace(microsecond=0) - timedelta(hours=3)


def test_unknown_species_is_refused(client):
    assert client.post("/api/v1/sim/detections", json={"species": "dragon"}).status_code == 422
    ok = client.post("/api/v1/sim/detections", json={"species": "Zonotrichia querula"}).json()
    assert ok["has_artwork"] is False


def test_fast_week_via_the_api(client, real):
    client.post("/api/v1/sim/clock", json={"preset": "fast-week"})
    client.post("/api/v1/sim/detections", json={"species": "cardinal"})
    client.post("/api/v1/sim/clock", json={"to_next_boundary": True})
    sim = client.app.state.channels["sim"]
    import asyncio

    archive = asyncio.run(sim.tick())
    assert archive and [s["common"] for s in archive.species] == ["Northern Cardinal"]
    history = client.get("/api/v1/sim/history").json()
    assert history[0]["label"] == "Week of Mon 14 Dec 2026"
    assert client.get("/api/v1/sim/painting").json()["species"] == []


def test_reset_all_wipes_only_the_simulation(client):
    client.post("/api/v1/sim/detections", json={"species": "cardinal"})
    client.post("/api/v1/sim/reset")
    assert client.post("/api/v1/sim/reset-all").json()["species"] == []
    assert client.get("/api/v1/sim/detections").json() == []
    assert client.get("/api/v1/sim/history").json() == []


def test_display_proxy_is_conditional(client):
    first = client.get("/display/frames/live/frame.png")
    assert first.status_code == 200 and first.content == PNG
    assert first.headers["fugleramme-rotation"] == "0"
    again = client.get("/display/frames/live/frame.png", headers={"If-None-Match": first.headers["etag"]})
    assert again.status_code == 304
    assert client.get("/display/frames/live/admin").status_code == 404
