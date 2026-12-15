"""The dashboard's cached, read-only access to stored evidence (Incident Intelligence).

One reader per browser session wraps the read-only ``EvidenceService``:
- ``fleet()``: every stored mission with its incidents and review status, read once
  (batched: a handful of statements however many missions there are);
- ``dossier(id)``: one incident's full evidence, least-recently-used cache of 16;
- ``frame(id)``: one frame's evidence, least-recently-used cache of 32.

Nothing is re-read on a rerun. ``invalidate()`` (the Refresh button, or a change this
session made to a mission) drops every cached read; ``read_at`` says when the fleet
was last read, so the page can state the age of what it shows. Errors are never
cached. The reader has no write method and is given no writable service.

Why not ``st.cache_data``: it is shared by every session in the process and expires
on a timer, so a page could show review states of unknown age without saying so.
"""
from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Protocol, TypeVar

from aegis.application.evidence import (
    DEFAULT_DOSSIER_FRAMES,
    FleetIncidents,
    FrameEvidence,
    IncidentDossier,
)

DOSSIER_CACHE = 16
FRAME_CACHE = 32

T = TypeVar("T")


class EvidenceSource(Protocol):
    """The read methods the reader uses (``EvidenceService`` provides them)."""

    def fleet_incidents(self) -> FleetIncidents: ...
    def incident_dossier(self, incident_id: str, max_frames: int = ...) -> IncidentDossier: ...
    def frame_evidence(self, frame_id: str) -> FrameEvidence: ...


class _Lru(OrderedDict[str, T]):
    def __init__(self, size: int) -> None:
        super().__init__()
        self.size = size

    def fetch(self, key: str, load: Callable[[], T]) -> T:
        if key in self:
            self.move_to_end(key)
            return self[key]
        value = load()                     # an error propagates and nothing is cached
        self[key] = value
        while len(self) > self.size:
            self.popitem(last=False)
        return value


class EvidenceReader:
    def __init__(self, source: EvidenceSource, clock: Callable[[], datetime] | None = None) -> None:
        self._source = source
        self._clock = clock or (lambda: datetime.now(UTC))
        self._fleet: FleetIncidents | None = None
        self._read_at: datetime | None = None
        self._dossiers: _Lru[IncidentDossier] = _Lru(DOSSIER_CACHE)
        self._frames: _Lru[FrameEvidence] = _Lru(FRAME_CACHE)

    @property
    def read_at(self) -> datetime | None:
        """System time (UTC) the fleet was last read; None before the first read."""
        return self._read_at

    @property
    def has_fleet(self) -> bool:
        return self._fleet is not None

    def fleet(self) -> FleetIncidents:
        if self._fleet is None:
            self._fleet = self._source.fleet_incidents()
            self._read_at = self._clock()
        return self._fleet

    def dossier(self, incident_id: str, max_frames: int = DEFAULT_DOSSIER_FRAMES) -> IncidentDossier:
        return self._dossiers.fetch(f"{incident_id}#{max_frames}",
                                    lambda: self._source.incident_dossier(incident_id, max_frames=max_frames))

    def frame(self, frame_id: str) -> FrameEvidence:
        return self._frames.fetch(frame_id, lambda: self._source.frame_evidence(frame_id))

    def invalidate(self) -> None:
        self._fleet = None
        self._read_at = None
        self._dossiers.clear()
        self._frames.clear()
