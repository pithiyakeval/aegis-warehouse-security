"""Bounded process-local agent handoff for interrupted investigations.

The authenticated API uses this within a request only. The private journal stores
checkpoints across requests and processes. Standalone callers supplying this map
without a journal retain only in-process recovery.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Generic, TypeVar

DEFAULT_TTL_SECONDS = 30 * 60
DEFAULT_CAPACITY = 32

State = TypeVar("State")


class PendingInvestigations(Generic[State]):
    """A thread-safe, size- and time-bounded map ``(investigation_id, mission_id) -> state``."""

    def __init__(
        self,
        *,
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
        capacity: int = DEFAULT_CAPACITY,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if ttl_seconds <= 0 or capacity <= 0:
            raise ValueError("ttl_seconds and capacity must be positive")
        self._ttl = ttl_seconds
        self._capacity = capacity
        self._clock = clock
        self._items: OrderedDict[str, tuple[str, float, State]] = OrderedDict()
        self._lock = threading.Lock()

    def save(self, investigation_id: str, mission_id: str, state: State) -> None:
        with self._lock:
            self._expire()
            self._items.pop(investigation_id, None)
            self._items[investigation_id] = (mission_id, self._clock() + self._ttl, state)
            while len(self._items) > self._capacity:
                self._items.popitem(last=False)  # the oldest goes first

    def take(self, investigation_id: str, mission_id: str) -> State | None:
        """Remove and return the state, only if it was saved for this mission and has not expired."""
        with self._lock:
            self._expire()
            entry = self._items.get(investigation_id)
            if entry is None or entry[0] != mission_id:
                return None  # another mission's investigation is never handed out
            del self._items[investigation_id]
            return entry[2]

    def __len__(self) -> int:
        with self._lock:
            self._expire()
            return len(self._items)

    def _expire(self) -> None:
        now = self._clock()
        for key in [k for k, (_, until, _) in self._items.items() if until <= now]:
            del self._items[key]
