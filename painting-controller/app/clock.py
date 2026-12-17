"""Clocks. The live channel runs on real time; the simulation on a persisted,
adjustable clock that never touches the host's system time."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Protocol

from .store import Store
from .timeutil import utcnow


class Clock(Protocol):
    def now(self) -> datetime: ...

    def offset(self) -> timedelta:
        """How far this clock runs ahead of real time."""
        ...


class RealClock:
    def __init__(self, real: Callable[[], datetime] = utcnow):
        self._real = real

    def now(self) -> datetime:
        return self._real()

    def offset(self) -> timedelta:
        return timedelta(0)


class SimClock:
    """sim_now = anchor_sim + (real_now - anchor_real) * speed.

    Persisted in the store, so a container restart resumes the simulated time
    where the formula puts it. Changing the speed re-anchors at the current
    simulated instant, so time never jumps when it speeds up or slows down.
    """

    MAX_SPEED = 1_000_000.0

    def __init__(self, store: Store, real: Callable[[], datetime] = utcnow):
        self._store = store
        self._real = real

    def _state(self) -> tuple[datetime, datetime, float]:
        state = self._store.sim_clock()
        if state is None:
            now = self._real()
            state = (now, now, 1.0)
            self._store.set_sim_clock(*state)
        return state

    def now(self) -> datetime:
        anchor_real, anchor_sim, speed = self._state()
        return anchor_sim + (self._real() - anchor_real) * speed

    @property
    def speed(self) -> float:
        return self._state()[2]

    def offset(self) -> timedelta:
        """How far simulated time runs ahead of real time right now."""
        return self.now() - self._real()

    def set(self, instant: datetime, speed: float | None = None) -> None:
        if speed is not None and not 0 <= speed <= self.MAX_SPEED:
            raise ValueError(f"speed must be between 0 and {self.MAX_SPEED:g}")
        self._store.set_sim_clock(self._real(), instant, self.speed if speed is None else speed)

    def set_speed(self, speed: float) -> None:
        self.set(self.now(), speed)

    def advance(self, delta: timedelta) -> None:
        if delta < timedelta(0):
            raise ValueError("the simulated clock only moves forward")
        self.set(self.now() + delta)

    def reset(self) -> None:
        now = self._real()
        self._store.set_sim_clock(now, now, 1.0)
