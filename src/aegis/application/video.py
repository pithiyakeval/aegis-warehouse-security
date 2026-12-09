"""Mission ingestion use cases: create and run missions, ingest frames and telemetry,
correlate them, and import a complete recording (e.g. the simulated demo mission).

Lifecycle and sequencing rules live in the domain (``VideoMission``,
``accept_frame``, ``check_mission_end``, ``check_telemetry_belongs``); this module
applies them against the repositories and adds the REPLAY POLICY:

  Replaying is safe. Re-sending a record that is already stored is a no-op
  (outcome DUPLICATE) if its content is identical, and a ``ConflictingRecordError``
  if it differs. A stored record is never overwritten.

  - Mission: identical identity fields (name, source, drone, property, simulated,
    metadata). Status and times are lifecycle state, changed only by transitions.
  - Frame: identical content. ``processing_status`` is AEGIS's own processing
    state, not frame content, so it is ignored in the comparison.
  - Telemetry: identical record. A batch is written all-or-nothing.
  - Lifecycle: starting/completing/failing again with the SAME time is a no-op.

Frames of one mission are expected from ONE writer at a time (ordering is checked
against the last stored frame). Duplicate inserts from concurrent writers are still
caught by the database's unique constraints and resolved by the policy above.
"""
from __future__ import annotations

import logging
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum

from aegis.application.ports import (
    CorrelationRepository,
    MissionRepository,
    TelemetryRepository,
    VideoFrameRepository,
)
from aegis.core.exceptions import (
    ConflictingRecordError,
    DuplicateRecordError,
    InvalidInputError,
    InvalidStateTransitionError,
    MissionNotFoundError,
    ProtectedRecordError,
)
from aegis.domain.evidence import reserved_mission_id_reason
from aegis.domain.telemetry import (
    CorrelationQuality,
    FrameTelemetryLink,
    TelemetryRecord,
    check_telemetry_belongs,
    correlate_telemetry,
)
from aegis.domain.video import (
    MissionRecording,
    MissionStatus,
    VideoFrame,
    VideoMission,
    accept_frame,
    check_mission_end,
)

log = logging.getLogger(__name__)

MISSION_IDENTITY_FIELDS = frozenset({"mission_id", "mission_name", "source_id", "drone_id", "property_id",
                                     "simulated", "metadata"})
FRAME_STATE_FIELDS = frozenset({"processing_status"})


class IngestOutcome(StrEnum):
    INSERTED = "INSERTED"
    DUPLICATE = "DUPLICATE"      # identical record already stored; nothing written


@dataclass(frozen=True)
class IngestResult:
    record_id: str
    outcome: IngestOutcome


@dataclass(frozen=True)
class TelemetryIngestReport:
    inserted: int
    duplicates: int


@dataclass(frozen=True)
class CorrelationReport:
    mission_id: str
    tolerance_seconds: float
    counts: dict[CorrelationQuality, int]
    location_conflicts: int

    @property
    def frames(self) -> int:
        return sum(self.counts.values())


@dataclass(frozen=True)
class ImportReport:
    mission: VideoMission
    mission_outcome: IngestOutcome
    frames: Counter[IngestOutcome] = field(default_factory=Counter)
    telemetry: TelemetryIngestReport = TelemetryIngestReport(0, 0)
    correlation: CorrelationReport | None = None


def _mission_identity(m: VideoMission) -> dict[str, object]:
    return m.model_dump(include=set(MISSION_IDENTITY_FIELDS))


def _frame_content(f: VideoFrame) -> dict[str, object]:
    return f.model_dump(exclude=set(FRAME_STATE_FIELDS))


def nearby_telemetry(records: Sequence[TelemetryRecord], times: Sequence[datetime], at: datetime,
                     tolerance: timedelta) -> Sequence[TelemetryRecord]:
    """The records ``correlate_telemetry`` needs for one frame, found by binary search.

    `records` must be sorted by (timestamp, sequence) and `times` be their
    timestamps. Returns every record within the tolerance window or, if there is
    none, the nearest record on each side (so the MISSING note can say how far
    away telemetry was). The domain result is identical to passing all records.
    """
    lo, hi = bisect_left(times, at - tolerance), bisect_right(times, at + tolerance)
    if lo < hi:
        return records[lo:hi]
    return [records[i] for i in (lo - 1, lo) if 0 <= i < len(records)]


class MissionIngestion:
    def __init__(self, missions: MissionRepository, frames: VideoFrameRepository,
                 telemetry: TelemetryRepository, correlations: CorrelationRepository) -> None:
        self._missions = missions
        self._frames = frames
        self._telemetry = telemetry
        self._correlations = correlations

    # ------------------------------------------------------------ missions
    def create_mission(self, mission: VideoMission) -> IngestResult:
        """Register a new mission (status CREATED). The caller supplies a unique, stable ID."""
        if mission.status is not MissionStatus.CREATED:
            raise InvalidStateTransitionError(f"New mission {mission.mission_id}", "NEW", mission.status)
        existing = self._missions.get(mission.mission_id)
        if existing is None:
            # D10: only NEW IDs are checked, so every stored mission stays valid and replayable.
            reason = reserved_mission_id_reason(mission.mission_id)
            if reason is not None:
                raise InvalidInputError(reason)
            try:
                self._missions.add(mission)
            except DuplicateRecordError:          # created concurrently: apply the replay policy
                existing = self._require(mission.mission_id)
            else:
                log.info("mission created", extra={"mission_id": mission.mission_id,
                                                   "simulated": mission.simulated})
                return IngestResult(mission.mission_id, IngestOutcome.INSERTED)
        if _mission_identity(existing) != _mission_identity(mission):
            raise ConflictingRecordError(
                f"Mission {mission.mission_id} already exists with different details. "
                "Use a new mission ID; the stored mission was not changed.")
        return IngestResult(mission.mission_id, IngestOutcome.DUPLICATE)

    def start_mission(self, mission_id: str, at: datetime) -> VideoMission:
        mission = self._require(mission_id)
        if mission.status is not MissionStatus.CREATED and mission.started_at == at:
            return mission                                   # replay of the same start
        return self._save(mission, mission.start(at))

    def complete_mission(self, mission_id: str, at: datetime) -> VideoMission:
        mission = self._require(mission_id)
        if mission.status is MissionStatus.COMPLETED and mission.ended_at == at:
            return mission
        updated = mission.complete(at)
        check_mission_end(mission, at, self._frames.last_frame(mission_id))
        return self._save(mission, updated)

    def fail_mission(self, mission_id: str, at: datetime, reason: str) -> VideoMission:
        mission = self._require(mission_id)
        if mission.status is MissionStatus.FAILED and mission.ended_at == at \
                and mission.failure_reason == reason:
            return mission
        updated = mission.fail(at, reason)
        check_mission_end(mission, at, self._frames.last_frame(mission_id))
        return self._save(mission, updated)

    def remove_simulated_mission(self, mission_id: str) -> bool:
        """Delete a SIMULATED mission and its frames, telemetry and correlations.

        Refuses real missions (ProtectedRecordError). Returns False if not found.
        """
        mission = self._missions.get(mission_id)
        if mission is None:
            return False
        if not mission.simulated:
            raise ProtectedRecordError(f"Mission {mission_id} is not simulated data and cannot be removed.")
        removed = self._missions.delete_simulated(mission_id)
        if removed:
            log.info("simulated mission removed", extra={"mission_id": mission_id})
        return removed

    # ------------------------------------------------------------ frames
    def ingest_frame(self, frame: VideoFrame) -> IngestResult:
        """Store one frame. Replays of a stored frame are checked, never re-written."""
        existing = self._frames.get(frame.frame_id)
        if existing is None:
            mission = self._require(frame.mission_id)
            accept_frame(mission, self._frames.last_frame(frame.mission_id), frame)
            try:
                self._frames.add(frame)
            except DuplicateRecordError:          # inserted concurrently
                existing = self._frames.get(frame.frame_id)
                if existing is None:
                    raise
            else:
                return IngestResult(frame.frame_id, IngestOutcome.INSERTED)
        if _frame_content(existing) != _frame_content(frame):
            raise ConflictingRecordError(
                f"Frame {frame.frame_id} is already stored with different content. "
                "The stored frame was kept; check the source before re-sending.")
        return IngestResult(frame.frame_id, IngestOutcome.DUPLICATE)

    # ------------------------------------------------------------ telemetry
    def ingest_telemetry(self, mission_id: str, records: Sequence[TelemetryRecord]) -> TelemetryIngestReport:
        """Store a batch of telemetry for one mission, all-or-nothing.

        Every record must belong to the mission and its drone. Identical replays
        are skipped; a record that conflicts with a stored one rejects the batch.
        """
        mission = self._require(mission_id)
        batch: dict[str, TelemetryRecord] = {}
        for record in records:
            check_telemetry_belongs(record, mission.mission_id, mission.drone_id)
            seen = batch.setdefault(record.telemetry_id, record)
            if seen != record:
                raise ConflictingRecordError(
                    f"Telemetry {record.telemetry_id} appears twice in the batch with different values.")
        for attempt in (1, 2):
            stored = self._telemetry.get_many(list(batch))
            for tid, record in batch.items():
                if tid in stored and stored[tid] != record:
                    raise ConflictingRecordError(
                        f"Telemetry {tid} is already stored with different values; batch rejected.")
            new = [r for tid, r in batch.items() if tid not in stored]
            try:
                self._telemetry.add_many(new)
            except DuplicateRecordError:          # a concurrent writer got there first: re-check once
                if attempt == 2:
                    raise
                continue
            return TelemetryIngestReport(inserted=len(new), duplicates=len(records) - len(new))
        raise AssertionError("unreachable")       # pragma: no cover

    # ------------------------------------------------------------ correlation
    def correlate_mission(self, mission_id: str, tolerance: timedelta) -> CorrelationReport:
        """Match every frame of the mission to its telemetry and store the results.

        Deterministic: the same frames, telemetry and tolerance always give the
        same results, and re-running replaces the previous results atomically.
        """
        self._require(mission_id)
        telemetry = sorted(self._telemetry.for_mission(mission_id), key=lambda r: (r.timestamp, r.sequence))
        times = [r.timestamp for r in telemetry]
        links = [
            FrameTelemetryLink(
                frame_id=f.frame_id, mission_id=mission_id, tolerance_seconds=tolerance.total_seconds(),
                correlation=correlate_telemetry(mission_id, f.timestamp, f.location_id,
                                                nearby_telemetry(telemetry, times, f.timestamp, tolerance),
                                                tolerance))
            for f in self._frames.for_mission(mission_id)
        ]
        self._correlations.replace_for_mission(mission_id, links)
        counts = dict.fromkeys(CorrelationQuality, 0)
        counts.update(Counter(link.quality for link in links))
        report = CorrelationReport(mission_id, tolerance.total_seconds(), counts,
                                   sum(link.correlation.location_conflict for link in links))
        log.info("mission telemetry correlated", extra={
            "mission_id": mission_id, "frames": report.frames,
            **{f"quality_{q.value.lower()}": n for q, n in counts.items()},
            "location_conflicts": report.location_conflicts})
        return report

    # ------------------------------------------------------------ import
    def import_recording(self, recording: MissionRecording, tolerance: timedelta) -> ImportReport:
        """Create, run, fill, complete and correlate a recorded mission. Safe to repeat.

        Not one transaction: if it stops part-way, running it again resumes
        (every step is idempotent) instead of duplicating anything.
        """
        mission_id = recording.mission.mission_id
        created = self.create_mission(recording.mission)
        self.start_mission(mission_id, recording.started_at)
        frames: Counter[IngestOutcome] = Counter(
            self.ingest_frame(f).outcome for f in sorted(recording.frames, key=lambda f: f.frame_number))
        telemetry = self.ingest_telemetry(mission_id, recording.telemetry)
        mission = self.complete_mission(mission_id, recording.ended_at)
        correlation = self.correlate_mission(mission_id, tolerance)
        return ImportReport(mission, created.outcome, frames, telemetry, correlation)

    # ------------------------------------------------------------ helpers
    def _require(self, mission_id: str) -> VideoMission:
        mission = self._missions.get(mission_id)
        if mission is None:
            raise MissionNotFoundError(mission_id)
        return mission

    def _save(self, before: VideoMission, after: VideoMission) -> VideoMission:
        self._missions.update(after, expected_status=before.status)
        log.info("mission status changed", extra={"mission_id": after.mission_id,
                                                  "from": before.status.value, "to": after.status.value})
        return after
