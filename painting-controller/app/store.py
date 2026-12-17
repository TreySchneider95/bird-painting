"""The controller's own state, in one SQLite file.

Detections are NOT stored here: BirdNET-Go stays the source of truth for real
birds. This holds only what no upstream keeps: the current painting period per
channel and the archive of finished paintings.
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
