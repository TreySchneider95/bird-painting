from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx

from app import engine as engine_mod
from app import scenarios
from app.engine import FRAME_BYTES, Engine
from app.fetch import Fetcher

RARITY = {"Cardinalis cardinalis": "common", "Turdus migratorius": "common",
          "Bubo virginianus": "uncommon", "Bubo scandiacus": "rare"}
AVAILABLE = list(RARITY)


def test_day_has_owls_at_night_and_fits_its_minutes():
    steps = scenarios.day(AVAILABLE, RARITY, minutes=20, clip_seconds=20, seed=1)
    night = [s for s in steps if s.kind == "play" and s.note.endswith("night")]
    assert night and all(s.species in scenarios.NOCTURNAL for s in night)
    total = sum(s.seconds for s in steps if s.kind == "silence") + 22 * sum(s.kind == "play" for s in steps)
    assert 17 * 60 <= total <= 23 * 60


def test_scenarios_are_reproducible_with_a_seed():
    assert scenarios.week(AVAILABLE, RARITY, seed=7) == scenarios.week(AVAILABLE, RARITY, seed=7)
    labels = {s.note.split(":")[0] for s in scenarios.week(AVAILABLE, RARITY, seed=7) if s.note}
    assert labels == {"Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"}


def test_sequence_puts_gaps_between_birds():
    steps = scenarios.sequence(["a", "b", "c"], gap_seconds=4)
    assert [s.kind for s in steps] == ["play", "silence", "play", "silence", "play"]


class NullPublisher:
    state = "publishing"
    url = "rtsp://test"
    restarts = 0
    last_error = None

    def __init__(self):
        self.frames = []

    def write(self, frame):
        self.frames.append(frame)

    def stop(self):
        pass


def make_engine(monkeypatch, pcm=b"\x01\x00" * 4800):  # 0.1 s of audio
    monkeypatch.setattr(engine_mod, "decode", lambda path, seconds: pcm)
    engine = Engine("rtsp://test", "http://bng")
    engine.publisher = NullPublisher()
    return engine


def drain(engine, frames):
    for _ in range(frames):
        engine.publisher.write(engine._next_frame())
        if engine.current and engine.current._future:
            engine.current._future.result()  # decoding is asynchronous


def test_engine_plays_then_returns_to_the_noise_floor(monkeypatch):
    engine = make_engine(monkeypatch)
    engine.play("Northern Cardinal", Path("c.wav"), "Cardinalis cardinalis", ("Cardinalis cardinalis",), 20)
    drain(engine, 20)
    assert all(len(f) == FRAME_BYTES for f in engine.publisher.frames)
    assert b"\x01\x00" * 10 in b"".join(engine.publisher.frames)
    item = engine.history[0]
    assert item.status == "done"
    assert item.verification["status"] == "pending"
    assert engine.current is None


def test_stop_cancels_everything(monkeypatch):
    engine = make_engine(monkeypatch)
    for _ in range(3):
        engine.play("Robin", Path("r.wav"), "Turdus migratorius", ("Turdus migratorius",), 20)
    drain(engine, 2)
    assert engine.stop() == 2
    assert engine.current is None and not engine.queue
    assert {i.status for i in engine.history} == {"cancelled"}


def test_verification_matches_species_and_time_window(monkeypatch):
    engine = make_engine(monkeypatch)
    item = engine.play("Cardinal", Path("c.wav"), "Cardinalis cardinalis", ("Cardinalis cardinalis",), 20)
    item.started_at = datetime.now(UTC) - timedelta(seconds=30)
    item.ended_at = datetime.now(UTC) - timedelta(seconds=10)
    item.verification = {"status": "pending"}
    stamp = (item.started_at + timedelta(seconds=12)).isoformat()
    engine._judge(item, [
        {"timestamp": stamp, "scientificName": "Junco hyemalis", "commonName": "Dark-eyed Junco", "confidence": 0.7},
        {"timestamp": stamp, "scientificName": "Cardinalis cardinalis", "commonName": "Northern Cardinal", "confidence": 0.93},
        {"timestamp": "2020-01-01T00:00:00+00:00", "scientificName": "Cardinalis cardinalis", "confidence": 0.99},
    ])
    assert item.verification["status"] == "detected"
    assert item.verification["confidence"] == 0.93
    assert len(item.verification["heard"]) == 2


def test_verification_gives_up_after_the_window(monkeypatch):
    engine = make_engine(monkeypatch)
    item = engine.play("Owl", Path("o.wav"), "Bubo virginianus", ("Bubo virginianus",), 20)
    item.started_at = datetime.now(UTC) - timedelta(minutes=10)
    item.ended_at = datetime.now(UTC) - timedelta(minutes=9)
    item.verification = {"status": "pending"}
    engine._judge(item, [])
    assert item.verification["status"] == "missed"


def test_commons_takes_only_free_licences_and_skips_spoken_names(tmp_path):
    def page(title, licence, mime="audio/mpeg", size=500_000):
        return {"title": title, "imageinfo": [{"url": f"https://upload.example/{title[5:]}", "size": size, "mime": mime,
                "descriptionurl": "https://commons.example/" + title,
                "extmetadata": {"LicenseShortName": {"value": licence}, "Artist": {"value": "<a>Someone</a>"}}}]}

    pages = {str(i): p for i, p in enumerate([
        page("File:Cardinalis cardinalis - Northern Cardinal XC12345.mp3", "CC BY-SA 4.0"),
        page("File:LL-Q1860 (eng)-Cardinalis cardinalis.wav", "CC BY-SA 4.0", mime="audio/wav"),
        page("File:Cardinalis cardinalis song.ogg", "CC BY-NC 4.0", mime="application/ogg"),
        page("File:Northern Cardinal (Cardinalis cardinalis).mp3", "Public domain"),
        page("File:Unrelated frog.mp3", "CC0"),
        page("File:Cardinalis cardinalis tiny.mp3", "CC0", size=1000),
    ])}

    def handler(request):
        return httpx.Response(200, json={"query": {"pages": pages}})

    fetcher = Fetcher(tmp_path, client=httpx.Client(transport=httpx.MockTransport(handler)), sleep=lambda s: None)
    found = fetcher.commons("Cardinalis cardinalis", "Northern Cardinal", limit=5)
    titles = [f.attribution["title"] for f in found]
    assert titles[0].endswith("XC12345.mp3")  # xeno-canto mirrors first
    assert set(titles) == {
        "File:Cardinalis cardinalis - Northern Cardinal XC12345.mp3",
        "File:Northern Cardinal (Cardinalis cardinalis).mp3",
    }
    assert found[0].attribution["artist"] == "Someone"


def test_fetch_records_attribution_and_skips_existing(tmp_path):
    calls = []

    def handler(request):
        calls.append(request.url.path)
        if request.url.host == "commons.wikimedia.org":
            return httpx.Response(200, json={"query": {"pages": {"1": {
                "title": "File:Turdus migratorius XC1.ogg",
                "imageinfo": [{"url": "https://upload.example/robin.ogg", "size": 90_000, "mime": "application/ogg",
                               "extmetadata": {"LicenseShortName": {"value": "CC BY-SA 3.0"}}}]}}}})
        return httpx.Response(200, content=b"OggS fake audio")

    fetcher = Fetcher(tmp_path, client=httpx.Client(transport=httpx.MockTransport(handler)), sleep=lambda s: None)
    assert "1 new" in fetcher.species("Turdus migratorius", "American Robin")
    assert (tmp_path / "Turdus_migratorius" / "robin.ogg").read_bytes() == b"OggS fake audio"
    assert "0 new" in fetcher.species("Turdus migratorius", "American Robin")
    ledger = (tmp_path / "Turdus_migratorius" / "attribution.json").read_text()
    assert "CC BY-SA 3.0" in ledger
