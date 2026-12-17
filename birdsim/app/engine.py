"""The simulated microphone: a continuous real-time audio stream with birdsong
played into it on demand, published over RTSP like the future remote mic.

    queue -> [engine thread: 20 ms frames, real-time pace] -> ffmpeg (Opus) -> RTSP
                                                                  -> MediaMTX -> BirdNET-Go

Between recordings it sends a faint noise floor rather than digital silence,
like a real outdoor microphone. After each recording finishes, BirdNET-Go's
detection feed is checked to see whether it heard the species.
"""

from __future__ import annotations

import itertools
import logging
import os
import subprocess
import threading
import time
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from .library import SAMPLE_RATE, decode

log = logging.getLogger(__name__)

FRAME_SECONDS = 0.02
FRAME_SAMPLES = int(SAMPLE_RATE * FRAME_SECONDS)
FRAME_BYTES = FRAME_SAMPLES * 2
TAIL_SECONDS = 2.0  # quiet after each clip so BirdNET's 3 s window can close


def _noise_floor(seconds: float = 1.0, amplitude: int = 6) -> bytes:
    """About -75 dBFS of white noise: a quiet garden, not a dead line."""
    raw = os.urandom(int(SAMPLE_RATE * seconds) * 2)
    out = bytearray()
    for i in range(0, len(raw), 2):
        value = (raw[i] % (2 * amplitude + 1)) - amplitude
        out += value.to_bytes(2, "little", signed=True)
    return bytes(out)


@dataclass
class Item:
    id: int
    kind: str  # play | silence
    label: str
    clip: Path | None = None
    scientific: str | None = None
    expect: tuple[str, ...] = ()
    max_seconds: float | None = None
    seconds: float = 0.0  # silence length
    status: str = "queued"  # queued | decoding | playing | done | failed | cancelled
    error: str | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    verification: dict[str, Any] = field(default_factory=dict)
    _pcm: bytes = b""
    _position: int = 0
    _future: Future | None = None

    def as_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "label": self.label,
            "clip": self.clip.name if self.clip else None,
            "scientific": self.scientific,
            "status": self.status,
            "error": self.error,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "ended_at": self.ended_at.isoformat() if self.ended_at else None,
            "seconds": round(len(self._pcm) / 2 / SAMPLE_RATE, 1) if self._pcm else self.seconds or None,
            "verification": self.verification or None,
        }


class Publisher:
    """ffmpeg reading raw PCM on stdin and publishing Opus over RTSP."""

    def __init__(self, url: str):
        self.url = url
        self.proc: subprocess.Popen | None = None
        self.restarts = 0
        self.last_error: str | None = None
        self._retry_at = 0.0

    @property
    def state(self) -> str:
        return "publishing" if self.proc and self.proc.poll() is None else "down"

    def _start(self) -> None:
        self.proc = subprocess.Popen(
            [
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostats",
                "-f", "s16le", "-ar", str(SAMPLE_RATE), "-ac", "1", "-i", "pipe:0",
                "-c:a", "libopus", "-b:a", "64k", "-application", "audio",
                "-f", "rtsp", "-rtsp_transport", "tcp", self.url,
            ],  # fmt: skip
            stdin=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.restarts += 1

    def write(self, frame: bytes) -> None:
        if self.state != "publishing":
            if self.proc is not None:
                err = self.proc.stderr.read().decode(errors="replace")[-300:] if self.proc.stderr else ""
                self.last_error = err.strip() or f"ffmpeg exited with {self.proc.returncode}"
                log.warning("RTSP publisher stopped: %s", self.last_error)
                self.proc = None
                self._retry_at = time.monotonic() + 3
            if time.monotonic() < self._retry_at:
                return  # frames are dropped while the RTSP server is unreachable
            self._start()
        try:
            self.proc.stdin.write(frame)  # type: ignore[union-attr]
        except (BrokenPipeError, OSError):
            pass  # noticed and restarted on the next frame

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()


class Engine:
    def __init__(self, rtsp_url: str, birdnet_url: str, verify_seconds: float = 90):
        self.publisher = Publisher(rtsp_url)
        self.birdnet_url = birdnet_url.rstrip("/")
        self.verify_seconds = verify_seconds
        self.queue: deque[Item] = deque()
        self.history: deque[Item] = deque(maxlen=200)
        self.current: Item | None = None
        self._ids = itertools.count(1)
        self._lock = threading.Lock()
        self._decoder = ThreadPoolExecutor(max_workers=1, thread_name_prefix="decode")
        self._noise = _noise_floor()
        self._noise_at = 0
        self._running = False
        self._silence_left = 0
        self.last_played: Item | None = None

    # -- queueing --------------------------------------------------------------

    def play(self, label: str, clip: Path, scientific: str | None, expect: tuple[str, ...],
             max_seconds: float | None) -> Item:
        item = Item(next(self._ids), "play", label, clip=clip, scientific=scientific,
                    expect=expect, max_seconds=max_seconds)
        with self._lock:
            self.queue.append(item)
        return item

    def silence(self, seconds: float) -> Item:
        item = Item(next(self._ids), "silence", f"silence {seconds:g}s", seconds=seconds)
        with self._lock:
            self.queue.append(item)
        return item

    def stop(self) -> int:
        """Empty the queue and cut the current recording short."""
        with self._lock:
            dropped = len(self.queue)
            for item in self.queue:
                item.status = "cancelled"
                self.history.appendleft(item)
            self.queue.clear()
            self._silence_left = 0
            if self.current is not None:
                self.current.status = "cancelled"
                self._finish(self.current)
        return dropped

    # -- the real-time loop ------------------------------------------------------

    def start(self) -> None:
        self._running = True
        threading.Thread(target=self._loop, name="audio", daemon=True).start()
        threading.Thread(target=self._verify_loop, name="verify", daemon=True).start()

    def shutdown(self) -> None:
        self._running = False
        self.publisher.stop()

    def _loop(self) -> None:
        deadline = time.monotonic()
        while self._running:
            self.publisher.write(self._next_frame())
            deadline += FRAME_SECONDS
            delay = deadline - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            elif delay < -1.0:  # stalled (e.g. ffmpeg restarting): resync, don't burst
                deadline = time.monotonic()

    def _noise_frame(self) -> bytes:
        start = self._noise_at
        self._noise_at = (start + FRAME_BYTES) % (len(self._noise) - FRAME_BYTES)
        return self._noise[start : start + FRAME_BYTES]

    def _decode(self, item: Item) -> bytes:
        assert item.clip is not None
        return decode(item.clip, item.max_seconds)

    def _prefetch(self) -> None:
        nxt = self.queue[0] if self.queue else None
        if nxt is not None and nxt.kind == "play" and nxt._future is None:
            nxt._future = self._decoder.submit(self._decode, nxt)

    def _next_frame(self) -> bytes:
        with self._lock:
            if self._silence_left > 0:
                self._silence_left -= 1
                return self._noise_frame()
            item = self.current
            if item is None:
                if not self.queue:
                    return self._noise_frame()
                item = self.current = self.queue.popleft()
                if item.kind == "silence":
                    item.status, item.started_at = "done", datetime.now(UTC)
                    self._silence_left = int(item.seconds / FRAME_SECONDS)
                    self._finish(item)
                    item.ended_at = item.started_at + timedelta(seconds=item.seconds)
                    return self._noise_frame()
                if item._future is None:
                    item._future = self._decoder.submit(self._decode, item)
                item.status = "decoding"
            if item.status == "decoding":
                if not item._future.done():  # type: ignore[union-attr]
                    return self._noise_frame()
                try:
                    item._pcm = item._future.result()  # type: ignore[union-attr]
                except Exception as error:  # noqa: BLE001
                    item.status, item.error = "failed", str(error)
                    self._finish(item)
                    return self._noise_frame()
                item.status, item.started_at = "playing", datetime.now(UTC)
                self._prefetch()
            frame = item._pcm[item._position : item._position + FRAME_BYTES]
            item._position += FRAME_BYTES
            if len(frame) < FRAME_BYTES:
                frame += self._noise_frame()[len(frame) :]
                item.status = "done"
                self._finish(item)
                self._silence_left = int(TAIL_SECONDS / FRAME_SECONDS)
            return frame

    def _finish(self, item: Item) -> None:
        """Caller holds the lock."""
        item.ended_at = datetime.now(UTC)
        if item.kind == "play":
            item._pcm, item._future = b"", None  # free the audio, keep the record
            if item.status == "done":
                item.verification = {"status": "pending", "expect": list(item.expect)}
                self.last_played = item
        self.history.appendleft(item)
        if self.current is item:
            self.current = None

    # -- did BirdNET-Go hear it? ----------------------------------------------------

    def _verify_loop(self) -> None:
        client = httpx.Client(timeout=10)
        while self._running:
            time.sleep(5)
            with self._lock:
                pending = [i for i in self.history if i.verification.get("status") == "pending"]
            if not pending:
                continue
            try:
                feed = client.get(f"{self.birdnet_url}/api/v2/detections/recent", params={"limit": 100}).json()
            except (httpx.HTTPError, ValueError) as error:
                for item in pending:
                    item.verification["last_error"] = f"BirdNET-Go unreachable: {error}"
                continue
            for item in pending:
                self._judge(item, feed)

    def _judge(self, item: Item, feed: list[dict]) -> None:
        assert item.started_at and item.ended_at
        lo = item.started_at - timedelta(seconds=3)
        hi = item.ended_at + timedelta(seconds=self.verify_seconds)
        heard = []
        for row in feed:
            try:
                at = datetime.fromisoformat(row["timestamp"]).astimezone(UTC)
            except (KeyError, ValueError):
                continue
            if lo <= at <= hi:
                heard.append({
                    "scientific": row.get("scientificName"),
                    "common": row.get("commonName"),
                    "confidence": row.get("confidence"),
                    "at": row["timestamp"],
                })  # fmt: skip
        expected = {name.lower() for name in item.expect}
        hits = [h for h in heard if (h["scientific"] or "").lower() in expected]
        item.verification["heard"] = heard
        if hits:
            item.verification["status"] = "detected"
            item.verification["confidence"] = max(h["confidence"] or 0 for h in hits)
        elif datetime.now(UTC) > hi:
            item.verification["status"] = "missed"

    # -- status ---------------------------------------------------------------------

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "publisher": {
                    "state": self.publisher.state,
                    "url": self.publisher.url,
                    "starts": self.publisher.restarts,
                    "last_error": self.publisher.last_error,
                },
                "now_playing": self.current.as_json() if self.current else None,
                "queue": [i.as_json() for i in self.queue],
                # Estimate: a recording plays for its cap, or ~2 min when uncapped.
                "queued_seconds": round(sum(
                    i.seconds if i.kind == "silence" else (i.max_seconds or 120) for i in self.queue
                )),
                "history": [i.as_json() for i in list(self.history)[:50]],
            }
