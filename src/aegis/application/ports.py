"""Ports: the contracts the application needs from the outside world.

Infrastructure implements these. Application code depends only on them, so the
SQLite repository can later be replaced (e.g. PostgreSQL) and the keyword reader
by a vision or LLM reader without touching the use cases.
"""
from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any, Protocol

from aegis.core.pagination import DEFAULT_PAGE_SIZE, Page
from aegis.domain.evidence import (
    AuditEntry,
    EventQuery,
    EvidenceEntry,
    EvidenceEvent,
    EvidenceKind,
    EvidenceQuery,
)
from aegis.domain.incidents.records import (
    AnalysedFrame,
    AnalysisHeader,
    HitBasisRecord,
    IncidentAutoStatus,
    IncidentNotificationRecord,
    MissionIncidentRecord,
    MissionSecurityAnalysis,
    RuleHitRecord,
)
from aegis.domain.incidents.review import AuditEvent, IncidentReview, ReviewNote, ReviewStatus
from aegis.domain.observations import Detection, Observation, ParsedObservation
from aegis.domain.security_rules.entities import Level
from aegis.domain.sightings import Sighting
from aegis.domain.telemetry import CorrelationQuality, FrameTelemetryLink, TelemetryRecord
from aegis.domain.video import MissionStatus, VideoFrame, VideoMission

# A detection or frame row as returned by a repository query (column -> value).
Row = dict[str, Any]


class ObservationReader(Protocol):
    """Turns a raw observation into structured detections (keyword, vision, LLM...)."""

    def __call__(self, observation: Observation, /) -> ParsedObservation: ...


class TextDetector(Protocol):
    """Reads detections from a text description (the keyword reader today).

    Used to describe stored video frames whose content is text. It is NOT
    computer vision, and its output is not stored.
    """

    def __call__(self, text: str, /) -> list[Detection]: ...


class ObservationRepository(Protocol):
    """Event memory: stores every frame and its detections, answers history queries."""

    def save_frame(self, parsed: ParsedObservation) -> tuple[int, list[Sighting]]:
        """Store a frame, track visits/presence; return (frame id, sightings)."""
        ...

    def save(self, parsed: ParsedObservation) -> list[Sighting]: ...

    def search(self, object_type: str | None = None, label: str | None = None,
               location: str | None = None, start: datetime | None = None,
               end: datetime | None = None) -> list[Row]:
        """Detections matching every given filter, oldest first."""
        ...

    def frames(self, start: datetime | None = None, end: datetime | None = None) -> list[Row]:
        """Every stored frame (quiet ones too), oldest first."""
        ...

    def object_summary(self) -> dict[str, int]: ...

    def close(self) -> None: ...


# --------------------------------------------------------------------------
# Video intelligence (missions, frames, telemetry, correlation results).
#
# Every method accepts and returns DOMAIN models. Writes are strict: adding a
# record whose identity already exists raises DuplicateRecordError and writes
# nothing. The replay/idempotency policy lives in application.video, not here.
# --------------------------------------------------------------------------

class MissionRepository(Protocol):
    def add(self, mission: VideoMission) -> None:
        """Insert a new mission. DuplicateRecordError if the mission_id exists."""
        ...

    def get(self, mission_id: str) -> VideoMission | None:
        """The mission, with frame_count derived from its stored frames."""
        ...

    def update(self, mission: VideoMission, expected_status: MissionStatus) -> None:
        """Store a lifecycle change (status, times, failure reason).

        Optimistic: only applied if the stored status is still `expected_status`,
        otherwise ConcurrentUpdateError. Identity fields are never updated.
        """
        ...

    def list_page(self, limit: int, offset: int, *,
                  allowed: frozenset[str] | None = None) -> Page[VideoMission]:
        """Missions, most recently started first."""
        ...

    def delete_simulated(self, mission_id: str) -> bool:
        """Delete a SIMULATED mission and everything recorded for it.

        Returns False (and deletes nothing) if the mission does not exist or is
        not simulated. Real missions cannot be deleted through any port.
        """
        ...


class VideoFrameRepository(Protocol):
    def add(self, frame: VideoFrame) -> None:
        """Insert a frame. DuplicateRecordError if (mission, frame number) exists;
        RecordNotFoundError if the mission does not."""
        ...

    def get(self, frame_id: str) -> VideoFrame | None: ...

    def last_frame(self, mission_id: str) -> VideoFrame | None:
        """The mission's frame with the highest frame number."""
        ...

    def for_mission(self, mission_id: str) -> list[VideoFrame]:
        """Every frame of the mission in frame-number order."""
        ...

    def search(self, *, mission_id: str | None = None, start: datetime | None = None,
               end: datetime | None = None, location_id: str | None = None, text: str | None = None,
               limit: int = DEFAULT_PAGE_SIZE, offset: int = 0) -> Page[VideoFrame]:
        """Frames matching every given filter, in time order. `text` is a
        case-insensitive substring of the description (wildcards are literal)."""
        ...


class TelemetryRepository(Protocol):
    def add_many(self, records: Sequence[TelemetryRecord]) -> None:
        """Insert all records in one transaction, or none of them.
        DuplicateRecordError if any (mission, sequence) exists."""
        ...

    def get_many(self, telemetry_ids: Sequence[str]) -> dict[str, TelemetryRecord]: ...

    def for_mission(self, mission_id: str) -> list[TelemetryRecord]:
        """Every record of the mission, ordered by (timestamp, sequence)."""
        ...

    def page(self, mission_id: str, start: datetime | None = None, end: datetime | None = None,
             limit: int = DEFAULT_PAGE_SIZE, offset: int = 0) -> Page[TelemetryRecord]: ...

    def count(self, mission_id: str) -> int: ...


class CorrelationRepository(Protocol):
    def replace_for_mission(self, mission_id: str, links: Sequence[FrameTelemetryLink]) -> None:
        """Atomically replace the mission's stored correlation results."""
        ...

    def for_frames(self, frame_ids: Sequence[str]) -> dict[str, FrameTelemetryLink]: ...

    def quality_counts(self, mission_id: str) -> dict[CorrelationQuality, int]: ...


# --------------------------------------------------------------------------
# Incident review (human status, notes, audit trail). Keyed by the stable
# incident reference (see aegis.domain.incidents.review.incident_reference).
# --------------------------------------------------------------------------

class IncidentReviewRepository(Protocol):
    def get(self, incident_reference: str) -> IncidentReview | None: ...

    def get_many(self, incident_references: Sequence[str]) -> dict[str, IncidentReview]:
        """Reviews of many incidents in one read; never-reviewed incidents are absent."""
        ...

    def save(self, review: IncidentReview, expected_version: int, audit: AuditEvent) -> IncidentReview:
        """Store the review and its audit event in ONE transaction.

        Optimistic: applied only if the stored version is still `expected_version`
        (0 = not stored yet), otherwise ConcurrentUpdateError and nothing is written.
        Returns the review as stored (version bumped).
        """
        ...

    def add_note(self, note: ReviewNote, audit: AuditEvent) -> None:
        """Store a note and its audit event in one transaction."""
        ...

    def notes(self, incident_reference: str) -> list[ReviewNote]:
        """Oldest first."""
        ...

    def audit_trail(self, incident_reference: str) -> list[AuditEvent]:
        """Oldest first."""
        ...

    def recent_audit(self, limit: int) -> list[AuditEvent]:
        """Newest first, across every incident."""
        ...

    def status_counts(self) -> dict[ReviewStatus, int]:
        """Stored reviews per status (incidents never reviewed are not stored)."""
        ...

    def now(self) -> datetime:
        """The system time (UTC) the repository stamps on records."""
        ...


# --------------------------------------------------------------------------
# Mission security analysis (the persisted evidence chain of a mission).
# --------------------------------------------------------------------------

class MissionAnalysisRepository(Protocol):
    def add(self, analysis: MissionSecurityAnalysis) -> MissionSecurityAnalysis:
        """Store the analysis and every record in it in ONE transaction.

        DuplicateRecordError if the mission already has an analysis; nothing is
        written then. Returns the analysis as stored (with ``analysed_at``).
        """
        ...

    def get(self, mission_id: str) -> MissionSecurityAnalysis | None: ...


# --------------------------------------------------------------------------
# Evidence read side (Phase 1): bounded, paged reads of stored evidence and the
# derived mission timeline. Read-only: nothing here writes.
# --------------------------------------------------------------------------

class EvidenceRepository(Protocol):
    def exists(self, kind: EvidenceKind, evidence_id: str) -> bool:
        """True if a PERSISTED record of this kind is stored under this ID."""
        ...

    def mission_of(self, kind: EvidenceKind, evidence_id: str) -> str | None:
        """The mission a stored record belongs to (None if it is not stored or has none)."""
        ...

    def analysis_header(self, mission_id: str) -> AnalysisHeader | None: ...

    def analysis_headers(self, mission_ids: Sequence[str]) -> dict[str, AnalysisHeader]:
        """Headers of many missions in one read; missions without an analysis are absent."""
        ...

    def incidents(self, mission_id: str, *, min_level: Level | None = None,
                  auto_status: IncidentAutoStatus | None = None,
                  limit: int = DEFAULT_PAGE_SIZE, offset: int = 0) -> Page[MissionIncidentRecord]:
        """Incidents of a mission in opening order."""
        ...

    def incidents_for_missions(
        self, mission_ids: Sequence[str]
    ) -> dict[str, tuple[MissionIncidentRecord, ...]]:
        """Every incident of each mission, in opening order (a bounded number of reads in total)."""
        ...

    def incident(self, incident_id: str) -> MissionIncidentRecord | None: ...

    def hits(self, *, mission_id: str | None = None, incident_id: str | None = None,
             frame_id: str | None = None, limit: int = DEFAULT_PAGE_SIZE,
             offset: int = 0) -> Page[RuleHitRecord]:
        """Hits filtered by exactly one of mission, incident (evidence order) or frame."""
        ...

    def hit(self, hit_id: str) -> RuleHitRecord | None: ...

    def analysed_frames(self, frame_ids: Sequence[str]) -> dict[str, AnalysedFrame]: ...

    def hit_basis(self, hit_ids: Sequence[str]) -> dict[str, tuple[HitBasisRecord, ...]]: ...

    def notifications(self, *, incident_id: str | None = None,
                      hit_ids: Sequence[str] | None = None) -> list[IncidentNotificationRecord]:
        """Notifications of one incident, or caused by any of the given hits (exactly one filter)."""
        ...

    def notification(self, notification_id: str) -> IncidentNotificationRecord | None: ...

    def incident_of_hit(self, hit_id: str) -> str | None: ...

    def audit_entries(self, incident_reference: str) -> list[AuditEntry]: ...

    def audit_entry(self, audit_id: str) -> AuditEntry | None: ...

    def events(self, mission_id: str, query: EventQuery, limit: int = DEFAULT_PAGE_SIZE,
               offset: int = 0) -> Page[EvidenceEvent]:
        """The derived mission timeline in `event_sort_key` order (computed, never stored)."""
        ...

    def entries(self, query: EvidenceQuery, limit: int = DEFAULT_PAGE_SIZE,
                offset: int = 0) -> Page[EvidenceEntry]:
        """The evidence registry: stored records of every persisted kind matching `query`, most
        recent site-local time first (records without one last), ties cause before effect."""
        ...
