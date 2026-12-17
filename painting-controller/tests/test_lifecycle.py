"""The accelerated weekly lifecycle from the Phase 1A acceptance list."""

from datetime import UTC, datetime, timedelta

import pytest

from app.channels import Channel, ChannelConfig
from app.clock import SimClock
from app.periods import Mode
from app.sources import SimSource, Unavailable
from app.store import Store

from .conftest import CHICAGO, PNG, run


def add(store, clock, scientific, common, at=None, confidence=0.9):
    return store.add_sim_detection(at or clock.now(), scientific, common, confidence, datetime.now(UTC))


def names(channel):
    return [s["common"] for s in run(channel.painting())["species"]]


def test_a_simulated_week_in_five_minutes(make_sim, store, real, tmp_path):
    channel, clock = make_sim()
    clock.set_speed(7 * 24 * 3600 / 300)

    # 1. A fresh week starts empty.
    painting = run(channel.painting())
    assert painting["species"] == []
    assert painting["period"]["label"] == "Week of Mon 14 Dec 2026"

    # 2-3. A cardinal, then a robin.
    add(store, clock, "Cardinalis cardinalis", "Northern Cardinal")
    real.tick(seconds=5)
    add(store, clock, "Turdus migratorius", "American Robin")
    assert sorted(names(channel)) == ["American Robin", "Northern Cardinal"]

    # 4. Another cardinal is one more detection, not a second bird.
    real.tick(seconds=5)
    add(store, clock, "Cardinalis cardinalis", "Northern Cardinal")
    species = run(channel.painting())["species"]
    assert len(species) == 2
    assert {s["common"]: s["count"] for s in species}["Northern Cardinal"] == 2

    # 5. Several more.
    for sci, common in [("Cyanocitta cristata", "Blue Jay"), ("Junco hyemalis", "Dark-eyed Junco")]:
        real.tick(seconds=5)
        add(store, clock, sci, common)
    assert len(names(channel)) == 4

    # Nothing to archive before the boundary.
    assert run(channel.tick()) is None

    # 6. Past Monday midnight (simulated): five real minutes is more than enough.
    real.tick(minutes=5)
    assert clock.now() > datetime(2026, 12, 21, 6, 0, tzinfo=UTC)
    archive = run(channel.tick())

    # 7. The finished week is archived with its image and species list.
    assert archive is not None
    assert archive.label == "Week of Mon 14 Dec 2026"
    assert archive.end == datetime(2026, 12, 21, 6, 0, tzinfo=UTC)  # Mon 00:00 CST
    assert sorted(s["common"] for s in archive.species) == [
        "American Robin",
        "Blue Jay",
        "Dark-eyed Junco",
        "Northern Cardinal",
    ]
    assert (tmp_path / "archives" / archive.image_file).read_bytes() == PNG

    # 8. The new week starts empty, and history survives.
    painting = run(channel.painting())
    assert painting["species"] == []
    assert painting["period"]["label"] == "Week of Mon 21 Dec 2026"
    assert store.sim_detections(None, None)  # nothing deleted


def test_detections_after_the_boundary_wait_for_the_next_painting(make_sim, store):
    channel, clock = make_sim()
    end = channel.period().end
    add(store, clock, "Bubo virginianus", "Great Horned Owl", at=end + timedelta(hours=1))
    assert names(channel) == []  # in the future and in next week's period
    clock.set(end + timedelta(hours=2))
    run(channel.tick())
    assert names(channel) == ["Great Horned Owl"]


def test_state_survives_a_restart(make_sim, store, real, frame_http, tmp_path):
    channel, clock = make_sim()
    first = channel.period()
    add(store, clock, "Cardinalis cardinalis", "Northern Cardinal")
    path = store.path
    store.close()

    reopened = Store(path)
    clock2 = SimClock(reopened, real=real)
    channel2 = Channel(
        ChannelConfig(name="sim", mode=Mode.WEEKLY, tz=CHICAGO, archive_dir=tmp_path, settle_seconds=0),
        clock2,
        SimSource(reopened, clock2, CHICAGO),
        reopened,
        frame_http,
    )
    assert channel2.period() == first
    assert names(channel2) == ["Northern Cardinal"]
    reopened.close()


def test_long_downtime_archives_once_and_jumps_to_now(make_sim, store):
    channel, clock = make_sim()
    first = channel.period()
    clock.advance(timedelta(days=24))  # three weeks "offline"
    archive = run(channel.tick())
    assert archive.period_id == first.id
    current = channel.period()
    assert current.start <= clock.now() < current.end
    assert run(channel.tick()) is None
    assert len(store.archives("sim")) == 1


def test_detector_outage_postpones_the_reset(make_sim, store):
    channel, clock = make_sim()
    first = channel.period()

    class Down:
        async def summary(self, lo, hi):
            raise Unavailable("BirdNET-Go is down")

        async def recent(self, limit, lo, hi):
            raise Unavailable("BirdNET-Go is down")

    channel.source = Down()
    clock.advance(timedelta(days=8))
    with pytest.raises(Unavailable):
        run(channel.tick())
    assert channel.period() == first  # still on the old week, nothing lost
    assert store.archives("sim") == []


def test_missing_frame_image_still_archives_the_species(make_sim, store):
    channel, clock = make_sim(frame_url="http://frame-that-404s/nope")
    channel.period()
    add(store, clock, "Cardinalis cardinalis", "Northern Cardinal")
    clock.advance(timedelta(days=8))
    archive = run(channel.tick())
    assert archive.image_file is None
    assert "404" in archive.image_error
    assert archive.species[0]["common"] == "Northern Cardinal"


def test_archiving_is_idempotent_after_a_crash(make_sim, store):
    channel, clock = make_sim()
    period = channel.period()
    clock.advance(timedelta(days=8))
    first = run(channel._archive(period, period.end))  # crash before the period advanced
    archive = run(channel.tick())
    assert archive.id == first.id
    assert len(store.archives("sim")) == 1


def test_manual_reset_starts_empty_now(make_sim, store, real):
    channel, clock = make_sim()
    add(store, clock, "Cardinalis cardinalis", "Northern Cardinal")
    real.tick(seconds=1)
    archive = run(channel.reset())
    assert [s["common"] for s in archive.species] == ["Northern Cardinal"]
    assert names(channel) == []
    assert channel.period().started_by == "manual"
    assert channel.period().end == datetime(2026, 12, 21, 6, 0, tzinfo=UTC)


def test_rolling_window_cannot_be_reset(make_sim):
    channel, _ = make_sim(mode=Mode.ROLLING)
    with pytest.raises(ValueError):
        run(channel.reset())


def test_sim_clock_never_jumps_when_speed_changes(store, real):
    clock = SimClock(store, real=real)
    clock.set_speed(100)
    real.tick(seconds=10)
    before = clock.now()
    clock.set_speed(1)
    assert clock.now() == before
    real.tick(seconds=10)
    assert clock.now() == before + timedelta(seconds=10)
