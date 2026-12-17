"""Settings from the environment (see docker-compose.yml and .env.example)."""

from __future__ import annotations

import os
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import BaseModel, field_validator

from .periods import WEEKDAYS, Mode


def _flag(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}


class Settings(BaseModel):
    tz: str = "America/Chicago"
    data_dir: Path = Path("/data")
    catalog_path: Path = Path("/catalog/species.json")

    birdnet_go_url: str = "http://birdnet-go:8080"
    live_channel_enabled: bool = False
    live_frame_url: str | None = "http://fugleramme:8080"
    sim_frame_url: str | None = "http://fugleramme-sim:8080"
    public_host: str = "barpi"
    live_frame_public_port: int = 8091
    sim_frame_public_port: int = 8093

    period_mode: Mode = Mode.WEEKLY
    sim_period_mode: Mode = Mode.WEEKLY
    week_start: str = "monday"
    rolling_hours: float = 168
    painting_min_confidence: float = 0.0

    live_tick_seconds: float = 30
    sim_tick_seconds: float = 1
    archive_settle_seconds: float = 8

    @field_validator("week_start")
    @classmethod
    def _weekday(cls, value: str) -> str:
        value = value.strip().lower()
        if value not in WEEKDAYS:
            raise ValueError(f"WEEK_START must be one of {', '.join(WEEKDAYS)}")
        return value

    @field_validator("tz")
    @classmethod
    def _zone(cls, value: str) -> str:
        ZoneInfo(value)  # raises for an unknown zone
        return value

    @property
    def zone(self) -> ZoneInfo:
        return ZoneInfo(self.tz)

    @property
    def week_start_index(self) -> int:
        return WEEKDAYS[self.week_start]

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Settings:
        env = dict(os.environ if env is None else env)
        values: dict[str, object] = {}
        for name, field in cls.model_fields.items():
            raw = env.get(name.upper())
            if raw is None or raw == "":
                continue
            values[name] = _flag(raw) if field.annotation is bool else raw
        return cls(**values)
