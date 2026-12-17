"""The on-disk library of real birdsong recordings.

    /data/sounds/<Genus_species>/<recording files>
    /data/sounds/<Genus_species>/attribution.json   # where each file came from, its licence

Recordings are downloaded on the BarPi (`fetch.py`) or dropped in by hand; they
are never committed to git. Any FLAC/MP3/Ogg/Opus/WAV that ffmpeg can read works.
"""

from __future__ import annotations

import json
import random
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

AUDIO_SUFFIXES = {".wav", ".mp3", ".ogg", ".oga", ".opus", ".flac", ".m4a"}
SAMPLE_RATE = 48_000
SOUNDSCAPE_KEY = "_soundscape"
# BirdNET-Go's own test recording (from its repository) and the species its
# docs list BirdNET finding in it.
SOUNDSCAPE_SPECIES = (
    "Poecile atricapillus",
    "Haemorhous mexicanus",
    "Cyanocitta cristata",
    "Junco hyemalis",
    "Spinus tristis",
)


def folder_name(scientific: str) -> str:
    return scientific.replace(" ", "_")


@dataclass
class Entry:
    key: str  # folder name
    scientific: str
    common: str
    clips: list[Path] = field(default_factory=list)
    attribution: list[dict] = field(default_factory=list)
    expect: tuple[str, ...] = ()  # species BirdNET-Go should report for it

    def as_json(self) -> dict:
        return {
            "key": self.key,
            "scientific": self.scientific,
            "common": self.common,
            "clips": [p.name for p in self.clips],
            "attribution": self.attribution,
            "expect": list(self.expect),
        }


class Library:
    def __init__(self, root: Path, common_names: dict[str, str] | None = None):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self._common = common_names or {}
        self._turn: dict[str, int] = {}

    def entries(self) -> list[Entry]:
        out = []
        for folder in sorted(p for p in self.root.iterdir() if p.is_dir()):
            clips = sorted(p for p in folder.iterdir() if p.suffix.lower() in AUDIO_SUFFIXES)
            if not clips:
                continue
            attribution_file = folder / "attribution.json"
            attribution = json.loads(attribution_file.read_text()) if attribution_file.exists() else []
            if folder.name == SOUNDSCAPE_KEY:
                out.append(Entry(folder.name, "Sample soundscape", "BirdNET-Go sample soundscape",
                                 clips, attribution, SOUNDSCAPE_SPECIES))
                continue
            scientific = folder.name.replace("_", " ")
            out.append(Entry(folder.name, scientific, self._common.get(scientific, scientific),
                             clips, attribution, (scientific,)))
        return out

    def find(self, scientific_or_key: str) -> Entry | None:
        wanted = folder_name(scientific_or_key).lower()
        return next((e for e in self.entries() if e.key.lower() == wanted), None)

    def pick(self, entry: Entry, randomize: bool = False) -> Path:
        """Round-robin through a species' clips, so repeats use different recordings."""
        if randomize:
            return random.choice(entry.clips)
        turn = self._turn.get(entry.key, 0)
        self._turn[entry.key] = turn + 1
        return entry.clips[turn % len(entry.clips)]


def decode(path: Path, max_seconds: float | None) -> bytes:
    """Any recording -> 48 kHz mono s16le PCM, loudness-normalised, via ffmpeg."""
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(path)]
    if max_seconds:
        cmd += ["-t", f"{max_seconds:g}"]
    cmd += [
        "-af", "loudnorm=I=-20:TP=-2:LRA=11",
        "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "s16le", "-",
    ]  # fmt: skip
    result = subprocess.run(cmd, capture_output=True, check=False, timeout=120)
    if result.returncode != 0 or not result.stdout:
        raise RuntimeError(f"ffmpeg could not decode {path.name}: {result.stderr.decode()[-300:]}")
    return result.stdout
