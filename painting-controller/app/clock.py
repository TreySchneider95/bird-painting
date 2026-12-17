"""The controller's clock: real time, injectable so tests never sleep or touch
the host's system time."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Protocol

from .timeutil import utcnow


class Clock(Protocol):
    def now(self) -> datetime: ...


class RealClock:
    def __init__(self, real: Callable[[], datetime] = utcnow):
        self._real = real

    def now(self) -> datetime:
        return self._real()
