"""The controller's own state, in one SQLite file.

Detections are NOT stored here: BirdNET-Go stays the source of truth for real
birds. This holds only what no upstream keeps: the current painting period per
channel, the archive of finished paintings, and the simulation's detections and
clock (which must never reach BirdNET-Go's database).
"""

from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .timeutil import from_db, to_db

SCHEMA = """
CREATE TABLE IF NOT EXISTS periods (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    channel     TEXT NOT NULL,
    mode        TEXT NOT NULL,
    start       TEXT,             -- NULL: unbounded (all time / rolling)
    end         TEXT,             -- NULL: no scheduled end
    started_by  TEXT NOT NULL,    -- init | auto | manual
    closed_at   TEXT              -- NULL while current
);
CREATE INDEX IF NOT EXISTS periods_open ON periods (channel, closed_at);

CREATE TABLE IF NOT EXISTS archives (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    channel       TEXT NOT NULL,
    period_id     INTEGER NOT NULL REFERENCES periods (id),
    mode          TEXT NOT NULL,
    label         TEXT NOT NULL,
    start         TEXT,
    end           TEXT NOT NULL,
    species_json  TEXT NOT NULL,
    image_file    TEXT,
    image_sha256  TEXT,
    image_error   TEXT,
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sim_detections (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    at          TEXT NOT NULL,     -- simulated time, UTC
    scientific  TEXT NOT NULL,
    common      TEXT NOT NULL,
    confidence  REAL NOT NULL,
    created_at  TEXT NOT NULL      -- real time, UTC
);
CREATE INDEX IF NOT EXISTS sim_detections_at ON sim_detections (at);

CREATE TABLE IF NOT EXISTS sim_clock (
    id           INTEGER PRIMARY KEY CHECK (id = 1),
    anchor_real  TEXT NOT NULL,
    anchor_sim   TEXT NOT NULL,
    speed        REAL NOT NULL
);
"""


@dataclass(frozen=True)
class Period:
    id: int
    channel: str
    mode: str
    start: datetime | None
    end: datetime | None
    started_by: str


@dataclass(frozen=True)
class Archive:
    id: int
    channel: str
    period_id: int
    mode: str
    label: str
    start: datetime | None
    end: datetime
    species: list[dict[str, Any]]
    image_file: str | None
    image_sha256: str | None
    image_error: str | None
    created_at: datetime


@dataclass(frozen=True)
class SimDetection:
    id: int
    at: datetime
    scientific: str
    common: str
    confidence: float


class Store:
    def __init__(self, path: Path | str):
        self.path = str(path)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA foreign_keys=ON")
        self._db.executescript(SCHEMA)

    def close(self) -> None:
        self._db.close()

    def _all(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    def _one(self, sql: str, args: tuple = ()) -> sqlite3.Row | None:
        rows = self._all(sql, args)
        return rows[0] if rows else None

    # -- periods -------------------------------------------------------------

    @staticmethod
    def _period(row: sqlite3.Row) -> Period:
        return Period(
            id=row["id"],
            channel=row["channel"],
            mode=row["mode"],
            start=from_db(row["start"]),
            end=from_db(row["end"]),
            started_by=row["started_by"],
        )

    def current_period(self, channel: str) -> Period | None:
        row = self._one(
            "SELECT * FROM periods WHERE channel = ? AND closed_at IS NULL ORDER BY id DESC LIMIT 1",
            (channel,),
        )
        return self._period(row) if row else None

    def open_period(
        self,
        channel: str,
        mode: str,
        start: datetime | None,
        end: datetime | None,
        started_by: str,
        closed_at: datetime | None = None,
    ) -> Period:
        """Open a new current period, closing any open one at `closed_at` in the
        same transaction so a crash can never leave a channel with two or none."""
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                if closed_at is not None:
                    self._db.execute(
                        "UPDATE periods SET closed_at = ? WHERE channel = ? AND closed_at IS NULL",
                        (to_db(closed_at), channel),
                    )
                cursor = self._db.execute(
                    "INSERT INTO periods (channel, mode, start, end, started_by) VALUES (?, ?, ?, ?, ?)",
                    (
                        channel,
                        mode,
                        to_db(start) if start else None,
                        to_db(end) if end else None,
                        started_by,
                    ),
                )
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
        return Period(cursor.lastrowid, channel, mode, start, end, started_by)

    # -- archives ------------------------------------------------------------

    @staticmethod
    def _archive(row: sqlite3.Row) -> Archive:
        return Archive(
            id=row["id"],
            channel=row["channel"],
            period_id=row["period_id"],
            mode=row["mode"],
            label=row["label"],
            start=from_db(row["start"]),
            end=from_db(row["end"]),
            species=json.loads(row["species_json"]),
            image_file=row["image_file"],
            image_sha256=row["image_sha256"],
            image_error=row["image_error"],
            created_at=from_db(row["created_at"]),
        )

    def add_archive(
        self,
        channel: str,
        period: Period,
        label: str,
        end: datetime,
        species: list[dict[str, Any]],
        image_file: str | None,
        image_sha256: str | None,
        image_error: str | None,
        created_at: datetime,
    ) -> Archive:
        with self._lock:
            cursor = self._db.execute(
                """INSERT INTO archives (channel, period_id, mode, label, start, end, species_json,
                                         image_file, image_sha256, image_error, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    channel,
                    period.id,
                    period.mode,
                    label,
                    to_db(period.start) if period.start else None,
                    to_db(end),
                    json.dumps(species),
                    image_file,
                    image_sha256,
                    image_error,
                    to_db(created_at),
                ),
            )
            archive_id = cursor.lastrowid
        return self.archive(channel, archive_id)  # type: ignore[return-value]

    def archives(self, channel: str) -> list[Archive]:
        rows = self._all("SELECT * FROM archives WHERE channel = ? ORDER BY id DESC", (channel,))
        return [self._archive(row) for row in rows]

    def archive_for_period(self, period_id: int) -> Archive | None:
        row = self._one("SELECT * FROM archives WHERE period_id = ?", (period_id,))
        return self._archive(row) if row else None

    def archive(self, channel: str, archive_id: int) -> Archive | None:
        row = self._one(
            "SELECT * FROM archives WHERE channel = ? AND id = ?", (channel, archive_id)
        )
        return self._archive(row) if row else None

    # -- simulation ----------------------------------------------------------

    def add_sim_detection(
        self, at: datetime, scientific: str, common: str, confidence: float, created_at: datetime
    ) -> SimDetection:
        with self._lock:
            cursor = self._db.execute(
                "INSERT INTO sim_detections (at, scientific, common, confidence, created_at) VALUES (?, ?, ?, ?, ?)",
                (to_db(at), scientific, common, confidence, to_db(created_at)),
            )
        return SimDetection(cursor.lastrowid, at, scientific, common, confidence)

    def sim_detections(
        self, lo: datetime | None, hi: datetime | None, limit: int | None = None
    ) -> list[SimDetection]:
        """Newest first, lo <= at < hi."""
        sql = "SELECT * FROM sim_detections WHERE 1 = 1"
        args: list[Any] = []
        if lo is not None:
            sql += " AND at >= ?"
            args.append(to_db(lo))
        if hi is not None:
            sql += " AND at < ?"
            args.append(to_db(hi))
        sql += " ORDER BY at DESC, id DESC"
        if limit is not None:
            sql += " LIMIT ?"
            args.append(limit)
        return [
            SimDetection(r["id"], from_db(r["at"]), r["scientific"], r["common"], r["confidence"])  # type: ignore[arg-type]
            for r in self._all(sql, tuple(args))
        ]

    def sim_clock(self) -> tuple[datetime, datetime, float] | None:
        row = self._one("SELECT * FROM sim_clock WHERE id = 1")
        if row is None:
            return None
        return from_db(row["anchor_real"]), from_db(row["anchor_sim"]), row["speed"]  # type: ignore[return-value]

    def set_sim_clock(self, anchor_real: datetime, anchor_sim: datetime, speed: float) -> None:
        with self._lock:
            self._db.execute(
                """INSERT INTO sim_clock (id, anchor_real, anchor_sim, speed) VALUES (1, ?, ?, ?)
                   ON CONFLICT (id) DO UPDATE SET anchor_real = excluded.anchor_real,
                       anchor_sim = excluded.anchor_sim, speed = excluded.speed""",
                (to_db(anchor_real), to_db(anchor_sim), speed),
            )

    def wipe_channel(self, channel: str) -> list[str]:
        """Forget a channel's periods and archives; returns the image files to delete."""
        with self._lock:
            files = [
                row["image_file"]
                for row in self._db.execute(
                    "SELECT image_file FROM archives WHERE channel = ? AND image_file IS NOT NULL",
                    (channel,),
                )
            ]
            self._db.execute("DELETE FROM archives WHERE channel = ?", (channel,))
            self._db.execute("DELETE FROM periods WHERE channel = ?", (channel,))
        return files

    def wipe_simulation(self) -> None:
        with self._lock:
            self._db.execute("DELETE FROM sim_detections")
            self._db.execute("DELETE FROM sim_clock")
