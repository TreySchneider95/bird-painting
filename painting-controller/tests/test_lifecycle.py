"""The weekly lifecycle: an empty Monday, birds added through the week, the
finished week archived at the boundary. Runs on a controllable clock and an
in-memory detection source, so no test sleeps or touches the host clock."""

from datetime import UTC, datetime, timedelta

import pytest

from app.channels import Channel, ChannelConfig
from app.clock import RealClock
from app.periods import Mode
from app.sources import Unavailable
from app.store import Store

from .conftest import CHICAGO, PNG, run

MONDAY = datetime(2026, 12, 21, 6, 0, tzinfo=UTC)  # Mon 21 Dec 00:00 CST


def names(channel):
    return [s["common"] for s in run(channel.painting())["species"]]


def test_a_calendar_week(make_channel, source, store, real, tmp_path):
    channel = make_channel()

    # 1. The week (from Monday) starts empty.
    painting = run(channel.painting())
    assert painting["species"] == []
    assert painting["period"]["label"] == "Week of Mon 14 Dec 2026"

    # 2-3. A cardinal, then a robin.
    source.add("Cardinalis cardinalis", "Northern Cardinal")
    real.tick(hours=3)
    source.add("Turdus migratorius", "American Robin")
    assert sorted(names(channel)) == ["American Robin", "Northern Cardinal"]

    # 4. Another cardinal is one more detection, not a second bird.
    real.tick(hours=3)
    source.add("Cardinalis cardinalis", "Northern Cardinal")
    species = run(channel.painting())["species"]
    assert len(species) == 2
    assert {s["common"]: s["count"] for s in species}["Northern Cardinal"] == 2

    # 5. Several more over the weekend.
    for sci, common in [("Cyanocitta cristata", "Blue Jay"), ("Junco hyemalis", "Dark-eyed Junco")]:
        real.tick(days=1)
        source.add(sci, common)
    assert len(names(channel)) == 4

    # Nothing to archive before the boundary.
    assert run(channel.tick()) is None

    # 6. Past Monday midnight.
    real.now = MONDAY + timedelta(seconds=30)
    archive = run(channel.tick())

    # 7. The finished week is archived with its image and species list.
    assert archive is not None
    assert archive.label == "Week of Mon 14 Dec 2026"
    assert archive.end == MONDAY
    assert sorted(s["common"] for s in archive.species) == [
        "American Robin",
        "Blue Jay",
        "Dark-eyed Junco",
        "Northern Cardinal",
    ]
    assert (tmp_path / "archives" / archive.image_file).read_bytes() == PNG

    # 8. The new week starts empty; the detections themselves are untouched.
    painting = run(channel.painting())
    assert painting["species"] == []
    assert painting["period"]["label"] == "Week of Mon 21 Dec 2026"
    assert len(source.rows) == 5


def test_birds_after_the_boundary_belong_to_the_next_week(make_channel, source, real):
    channel = make_channel()
    channel.period()  # this week's painting is open
    source.add("Cardinalis cardinalis", "Northern Cardinal")
    real.now = MONDAY + timedelta(hours=1)
    source.add("Bubo virginianus", "Great Horned Owl")
    # Not archived yet: the painting still shows last week, without the owl.
    assert names(channel) == ["Northern Cardinal"]
    run(channel.tick())
    assert names(channel) == ["Great Horned Owl"]


def test_state_survives_a_restart(make_channel, source, store, real, frame_http, tmp_path):
    channel = make_channel()
    first = channel.period()
    source.add("Cardinalis cardinalis", "Northern Cardinal")
    path = store.path
    store.close()

    reopened = Store(path)
    channel2 = Channel(
        ChannelConfig(name="live", mode=Mode.WEEKLY, tz=CHICAGO, archive_dir=tmp_path, settle_seconds=0),
        RealClock(real),
        source,
        reopened,
        frame_http,
    )
    assert channel2.period() == first
    assert names(channel2) == ["Northern Cardinal"]
    reopened.close()


def test_long_downtime_archives_once_and_jumps_to_now(make_channel, store, real):
    channel = make_channel()
    first = channel.period()
    real.tick(days=24)  # three weeks offline
    archive = run(channel.tick())
    assert archive.period_id == first.id
    current = channel.period()
    assert current.start <= real() < current.end
    assert run(channel.tick()) is None
    assert len(store.archives("live")) == 1


def test_detector_outage_postpones_the_reset(make_channel, store, real):
    channel = make_channel()
    first = channel.period()

    class Down:
        async def summary(self, lo, hi):
            raise Unavailable("BirdNET-Go is down")

        async def recent(self, limit, lo, hi):
            raise Unavailable("BirdNET-Go is down")

    channel.source = Down()
    real.tick(days=8)
    with pytest.raises(Unavailable):
        run(channel.tick())
    assert channel.period() == first  # still on the old week, nothing lost
    assert store.archives("live") == []


def test_missing_frame_image_still_archives_the_species(make_channel, source, real):
    channel = make_channel(frame_url="http://frame-that-404s/nope")
    channel.period()
    source.add("Cardinalis cardinalis", "Northern Cardinal")
    real.tick(days=8)
    archive = run(channel.tick())
    assert archive.image_file is None
    assert "404" in archive.image_error
    assert archive.species[0]["common"] == "Northern Cardinal"


def test_archiving_is_idempotent_after_a_crash(make_channel, store, real):
    channel = make_channel()
    period = channel.period()
    real.tick(days=8)
    first = run(channel._archive(period, period.end))  # crash before the period advanced
    archive = run(channel.tick())
    assert archive.id == first.id
    assert len(store.archives("live")) == 1


def test_manual_reset_starts_empty_now(make_channel, source, real):
    channel = make_channel()
    source.add("Cardinalis cardinalis", "Northern Cardinal")
    real.tick(seconds=1)
    archive = run(channel.reset())
    assert [s["common"] for s in archive.species] == ["Northern Cardinal"]
    assert names(channel) == []
    assert channel.period().started_by == "manual"
    assert channel.period().end == MONDAY


def test_rolling_window_cannot_be_reset(make_channel):
    channel = make_channel(mode=Mode.ROLLING)
    with pytest.raises(ValueError):
        run(channel.reset())
