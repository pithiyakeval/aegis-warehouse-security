"""Investigations kept for resumption after a language-model failure.

When no model can write the final answer (every provider rate limited or down, or no valid
structured answer), the agent keeps the investigation: the messages exchanged, the tool results
(stored evidence) and the trace. ``InvestigationAgent.resume`` then writes the final answer from
that same evidence; no tool runs again and nothing is re-fetched from the database.

Process-local and bounded: at most ``capacity`` investigations, each for ``ttl_seconds``. A
restart (or a sleeping free-tier instance) loses them; the question is then simply asked again.
Nothing here is persisted, so nothing written by a model reaches the database.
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
