"""The BirdNET-Go-shaped API that Fugleramme reads, against a fake BirdNET-Go."""

from __future__ import annotations

import gzip
import json
from datetime import UTC, datetime

import httpx
import pytest
from fastapi.testclient import TestClient

from app.clock import RealClock
from app.config import Settings
from app.main import create_app

from .conftest import PNG, FakeReal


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
        birdnet_go_url="http://bng",
        live_frame_url="http://frame",
        archive_settle_seconds=0,
    )
    app = create_app(settings, transport=httpx.MockTransport(birdnet))
    app.state.channels["live"].clock = RealClock(real)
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
    settings = Settings(data_dir=tmp_path, birdnet_go_url="http://bng", painting_min_confidence=0.7)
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


def test_display_proxy_is_conditional(client):
    first = client.get("/display/frames/live/frame.png")
    assert first.status_code == 200 and first.content == PNG
    assert first.headers["fugleramme-rotation"] == "0"
    again = client.get("/display/frames/live/frame.png", headers={"If-None-Match": first.headers["etag"]})
    assert again.status_code == 304
    assert client.get("/display/frames/live/admin").status_code == 404
