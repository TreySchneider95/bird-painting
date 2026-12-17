"""Compressed days and weeks of bird activity, as playlists.

Audio is real time: BirdNET-Go stamps detections with the wall clock, so a
"day" here is a time-lapse of a day's *pattern* (owls at night, a dawn chorus,
a quiet midday) squeezed into a few minutes. To test what a whole simulated
week does to the painting, use the controller's simulated detections and clock.
"""

from __future__ import annotations

import random
from dataclasses import dataclass

NOCTURNAL = {"Bubo virginianus", "Megascops asio", "Bubo scandiacus", "Strix varia"}

# (phase, share of the day's minutes, how many species call, density 0..1)
DAY_PHASES = (
    ("night", 0.10, 1, 0.3),
    ("dawn chorus", 0.30, 6, 1.0),
    ("morning", 0.20, 3, 0.6),
    ("midday", 0.15, 1, 0.25),
    ("evening", 0.15, 3, 0.5),
    ("dusk", 0.10, 1, 0.3),
)


@dataclass(frozen=True)
class Step:
    kind: str  # play | silence
    species: str = ""  # library key / scientific name
    seconds: float = 0.0
    note: str = ""


def _weights(keys: list[str], rarity: dict[str, str]) -> list[float]:
    return [{"common": 6, "uncommon": 2, "rare": 0.4}.get(rarity.get(k, "common"), 1) for k in keys]


def day(
    available: list[str],
    rarity: dict[str, str],
    minutes: float = 20,
    clip_seconds: float = 20,
    seed: int | None = None,
    label: str = "day",
) -> list[Step]:
    """One compressed day. `available` are scientific names with recordings."""
    rng = random.Random(seed)
    night = [k for k in available if k in NOCTURNAL]
    diurnal = [k for k in available if k not in NOCTURNAL] or available
    steps: list[Step] = []
    for phase, share, callers, density in DAY_PHASES:
        budget = minutes * 60 * share
        pool = night if phase in ("night", "dusk") and night else diurnal
        if not pool:
            steps.append(Step("silence", seconds=budget, note=f"{label}: {phase}"))
            continue
        chosen = rng.choices(pool, weights=_weights(pool, rarity), k=max(1, callers))
        slot = clip_seconds + 2  # a clip plus the engine's quiet tail
        plays = max(1, min(int(budget * density / slot), len(chosen) * 2))
        gap = max(0.0, (budget - plays * slot) / plays)
        steps.append(Step("silence", seconds=1, note=f"{label}: {phase}"))
        for i in range(plays):
            steps.append(Step("play", species=chosen[i % len(chosen)], note=f"{label}: {phase}"))
            if gap >= 1:
                steps.append(Step("silence", seconds=round(gap, 1)))
    return steps


def week(
    available: list[str],
    rarity: dict[str, str],
    minutes_per_day: float = 6,
    clip_seconds: float = 15,
    seed: int | None = None,
) -> list[Step]:
    """Seven compressed days. Common birds recur; uncommon and rare ones show up
    on only some days, so new species keep arriving through the week."""
    rng = random.Random(seed)
    steps: list[Step] = []
    regulars = [k for k in available if rarity.get(k, "common") == "common"]
    visitors = [k for k in available if k not in regulars]
    for index, name in enumerate(("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")):
        todays = list(regulars)
        todays += [v for v in visitors if rng.random() < (0.15 if rarity.get(v) == "rare" else 0.4)]
        steps += day(todays or available, rarity, minutes_per_day, clip_seconds,
                     seed=rng.randrange(1 << 30), label=name)
    return steps


def sequence(species: list[str], gap_seconds: float = 5) -> list[Step]:
    steps: list[Step] = []
    for i, name in enumerate(species):
        steps.append(Step("play", species=name))
        if gap_seconds and i < len(species) - 1:
            steps.append(Step("silence", seconds=gap_seconds))
    return steps
