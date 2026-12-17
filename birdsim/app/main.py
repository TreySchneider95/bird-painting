"""birdsim: a development-only simulated microphone with a small API and web UI."""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import scenarios
from .engine import Engine
from .fetch import Fetcher
from .library import SOUNDSCAPE_KEY, Library

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
log = logging.getLogger("birdsim")
# The verifier polls BirdNET-Go every 5 s; one line per request is noise.
logging.getLogger("httpx").setLevel(logging.WARNING)

DATA = Path(os.environ.get("DATA_DIR", "/data"))
CATALOG = Path(os.environ.get("CATALOG_PATH", "/catalog/species.json"))
RTSP_URL = os.environ.get("RTSP_URL", "rtsp://mediamtx:8554/birdsim")
BIRDNET_GO_URL = os.environ.get("BIRDNET_GO_URL", "http://birdnet-go:8080")
XC_KEY = os.environ.get("XENO_CANTO_API_KEY", "")
STATIC = Path(__file__).parent / "static"


def _load_catalog() -> list[dict]:
    return json.loads(CATALOG.read_text())["species"] if CATALOG.exists() else []


catalog = _load_catalog()
common_names = {s["scientific"]: s["common"] for s in catalog}
rarity = {s["scientific"]: s.get("rarity", "common") for s in catalog}
library = Library(DATA / "sounds", common_names)
engine = Engine(RTSP_URL, BIRDNET_GO_URL)
fetch_state: dict = {"running": False, "log": []}


def _key(name: str) -> str:
    return re.sub(r"[^a-z]", "", name.lower())


def resolve(name: str) -> str:
    """Catalog name/alias/scientific name -> scientific name (or the soundscape)."""
    if _key(name) in {"soundscape", "sample", _key(SOUNDSCAPE_KEY)}:
        return SOUNDSCAPE_KEY
    for s in catalog:
        if _key(name) in {_key(s["scientific"]), _key(s["common"]), *map(_key, s.get("aliases", []))}:
            return s["scientific"]
    return " ".join(name.replace("_", " ").split())


class Play(BaseModel):
    species: str
    seconds: float | None = Field(20, ge=1, le=600, description="Longest stretch of the recording to play; null = all")
    repeat: int = Field(1, ge=1, le=20)
    gap: float = Field(5, ge=0, le=600)


class Silence(BaseModel):
    seconds: float = Field(ge=1, le=24 * 3600)


class Sequence(BaseModel):
    species: list[str]
    gap: float = Field(5, ge=0, le=600)
    seconds: float | None = Field(20, ge=1, le=600)


class Day(BaseModel):
    minutes: float = Field(20, ge=2, le=24 * 60)
    seconds: float = Field(20, ge=3, le=120)
    seed: int | None = None


class Week(BaseModel):
    minutes_per_day: float = Field(6, ge=2, le=24 * 60)
    seconds: float = Field(15, ge=3, le=120)
    seed: int | None = None


class Fetch(BaseModel):
    species: list[str] | None = None  # default: the whole catalog
    per_species: int = Field(2, ge=1, le=5)
    soundscape: bool = True


@asynccontextmanager
async def lifespan(_: FastAPI):
    engine.start()
    yield
    engine.shutdown()


app = FastAPI(title="birdsim", version="0.1.0", lifespan=lifespan,
              description="Development-only simulated microphone for BirdNET-Go.")


def _enqueue(name: str, seconds: float | None) -> dict:
    entry = library.find(resolve(name))
    if entry is None:
        raise HTTPException(404, f"no recordings for {name!r}: fetch them first (POST /api/library/fetch)")
    clip = library.pick(entry)
    max_seconds = None if entry.key == SOUNDSCAPE_KEY else seconds
    item = engine.play(entry.common, clip, entry.scientific, entry.expect, max_seconds)
    return item.as_json()


def _run(steps: list[scenarios.Step], seconds: float | None) -> dict:
    queued = []
    for step in steps:
        if step.kind == "play":
            queued.append(_enqueue(step.species, seconds))
        else:
            queued.append(engine.silence(step.seconds).as_json())
    plays = [q for q in queued if q["kind"] == "play"]
    return {"queued": len(queued), "plays": len(plays), "ids": [q["id"] for q in plays],
            "species": sorted({q["label"] for q in plays})}


@app.get("/health")
def health():
    return {"status": "ok", "publisher": engine.publisher.state}


@app.get("/", include_in_schema=False)
def ui():
    return FileResponse(STATIC / "index.html")


@app.get("/api/library")
def get_library():
    entries = [e.as_json() for e in library.entries()]
    have = {e["key"] for e in entries}
    missing = [s["common"] for s in catalog if s["scientific"].replace(" ", "_") not in have]
    return {"entries": entries, "missing_from_catalog": missing}


@app.post("/api/library/fetch", status_code=202)
def fetch(body: Fetch):
    if fetch_state["running"]:
        raise HTTPException(409, "a download is already running")
    wanted = [resolve(n) for n in body.species] if body.species else [s["scientific"] for s in catalog]

    def work() -> None:
        fetcher = Fetcher(library.root, XC_KEY)
        try:
            if body.soundscape:
                fetch_state["log"].append(fetcher.soundscape())
            for scientific in wanted:
                if scientific == SOUNDSCAPE_KEY:
                    continue
                try:
                    line = fetcher.species(scientific, common_names.get(scientific, scientific), body.per_species)
                except Exception as error:  # noqa: BLE001 - report and continue with the next bird
                    line = f"{scientific}: failed ({error})"
                log.info(line)
                fetch_state["log"].append(line)
        finally:
            fetch_state["running"] = False

    # Marked running before the thread starts, so a poll straight after this
    # response never sees the previous (finished) state.
    fetch_state.update(running=True, log=[])
    threading.Thread(target=work, name="fetch", daemon=True).start()
    return {"started": True, "species": len(wanted)}


@app.get("/api/library/fetch")
def fetch_status():
    return fetch_state


@app.post("/api/play")
def play(body: Play):
    queued = []
    for i in range(body.repeat):
        queued.append(_enqueue(body.species, body.seconds))
        if body.gap and i < body.repeat - 1:
            engine.silence(body.gap)
    return {"queued": queued}


@app.post("/api/replay")
def replay(seconds: float | None = 20):
    last = engine.last_played
    if last is None or last.scientific is None:
        raise HTTPException(404, "nothing has been played yet")
    name = SOUNDSCAPE_KEY if last.expect and len(last.expect) > 1 else last.scientific
    return {"queued": [_enqueue(name, seconds)]}


@app.post("/api/silence")
def silence(body: Silence):
    return engine.silence(body.seconds).as_json()


@app.post("/api/sequence")
def sequence(body: Sequence):
    return _run(scenarios.sequence(body.species, body.gap), body.seconds)


def _available() -> list[str]:
    return [e.scientific for e in library.entries() if e.key != SOUNDSCAPE_KEY]


@app.post("/api/scenario/day")
def scenario_day(body: Day):
    available = _available()
    if not available:
        raise HTTPException(409, "the library is empty: fetch recordings first")
    return _run(scenarios.day(available, rarity, body.minutes, body.seconds, body.seed), body.seconds)


@app.post("/api/scenario/week")
def scenario_week(body: Week):
    available = _available()
    if not available:
        raise HTTPException(409, "the library is empty: fetch recordings first")
    steps = scenarios.week(available, rarity, body.minutes_per_day, body.seconds, body.seed)
    return _run(steps, body.seconds)


@app.post("/api/stop")
def stop():
    return {"cancelled": engine.stop()}


@app.get("/api/status")
def status():
    return engine.status()
