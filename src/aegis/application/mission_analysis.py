"""Mission security analysis: the stored frames of a finished mission go through
the existing text reader, rules engine and IncidentManager, and the resulting
evidence chain is persisted (Milestone 3, Stage A).

    video frame -> detections -> rule hits -> incidents -> stored, with derived IDs

Nothing new decides anything. The reader is the ``TextDetector`` port, ``evaluate``
is the rules engine the scripted day uses, and incidents come from
``IncidentManager``. Visit and dwell memory is a fresh, empty, in-memory
``ObservationRepository`` used only for this run and then discarded, so the
legacy ``frames`` / ``detections`` tables are never written.

Readiness. Only finished missions (COMPLETED or FAILED) whose frames all have a
stored, current telemetry correlation result are analysed. A frame whose
correlation is MISSING IS analysed (rule 6 is then recorded as unavailable); a
frame whose correlation was never computed blocks the analysis, because "not
computed" must not look like "no telemetry". So does a stale correlation: every
stored result is re-derived from the mission's telemetry as stored now (same
domain function, same stored tolerance), and if telemetry added after the
correlation ran would change any frame's match, the analysis is refused until
the correlation is run again.

Missing data is never guessed:
  - no battery reading: rule 6 is recorded as unavailable for the frame;
  - no location: the frame is NOT evaluated. No rule runs, and the frame is kept
    out of visit/dwell memory and incident correlation. Its detections are still stored.

Idempotency. An analysis stores two fingerprints:
  - config: rule settings, reader, incident and memory settings, analysis version;
  - evidence: the mission, every frame, its correlation result and ALL of the
    mission's telemetry (not only the matched records), so telemetry added after an
    analysis can never produce a false "unchanged".
Analysing again with both unchanged writes nothing. If either changed, the
analysis is refused (ConflictingRecordError) and the stored records are kept:
incidents may already carry human reviews. Versioned re-analysis comes later.
"""
from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import timedelta
from enum import StrEnum
from typing import Any

from aegis.application.ports import (
    CorrelationRepository,
    MissionAnalysisRepository,
    MissionRepository,
    ObservationRepository,
    TelemetryRepository,
    TextDetector,
    VideoFrameRepository,
)
from aegis.application.video import nearby_telemetry
from aegis.core.exceptions import (
    ConflictingRecordError,
    DataIntegrityError,
    DuplicateRecordError,
    MissionNotFoundError,
    MissionNotReadyError,
)
from aegis.domain.evidence import PerceptionModality, notification_id_for
from aegis.domain.incidents.correlation import IncidentManager
from aegis.domain.incidents.records import (
    AnalysedFrame,
    HitBasisRecord,
    IncidentAutoStatus,
    IncidentNotificationRecord,
    MissionIncidentRecord,
    MissionSecurityAnalysis,
    NotificationKind,
    RuleHitRecord,
    hit_id_for,
    incident_id_for,
    unavailable_rules,
)
from aegis.domain.observations import ParsedObservation
from aegis.domain.security_rules.basis import BasisKind, rule_basis
from aegis.domain.security_rules.engine import evaluate
from aegis.domain.security_rules.entities import RuleConfig, RuleHit
from aegis.domain.sightings import Sighting
from aegis.domain.telemetry import (
    FrameTelemetryLink,
    TelemetryCorrelation,
    TelemetryRecord,
    correlate_telemetry,
)
from aegis.domain.video import MissionStatus, VideoFrame, VideoMission

log = logging.getLogger(__name__)

# Bump when the analysis itself changes meaning (what is evaluated, how IDs are derived).
# 2: also records each hit's basis and every incident notification (Phase 1, schema v5).
ANALYSIS_VERSION = 2

FINISHED = (MissionStatus.COMPLETED, MissionStatus.FAILED)

# visit gap (minutes) -> a NEW, EMPTY, in-memory event memory, discarded after the run.
SightingMemoryFactory = Callable[[int], ObservationRepository]

FrameInput = tuple[VideoFrame, FrameTelemetryLink]


def canonical_json(value: Any) -> str:
    """One deterministic serialisation: sorted keys, no whitespace, no NaN/infinity."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _sha256(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class AnalysisSettings:
    """Everything that can change the outcome of an analysis, apart from the evidence."""

    rule_config: RuleConfig = field(default_factory=RuleConfig)
    reader: str = "keyword"
    close_after_minutes: int = 10
    hazard_close_after_minutes: int = 60
    visit_gap_minutes: int = 30

    def as_dict(self) -> dict[str, Any]:
        """JSON-safe (tuples become lists), exactly as it is stored and fingerprinted."""
        data: dict[str, Any] = json.loads(canonical_json({
            "analysis_version": ANALYSIS_VERSION,
            "reader": self.reader,
            "rule_config": asdict(self.rule_config),
            "incident_close_after_minutes": self.close_after_minutes,
            "hazard_close_after_minutes": self.hazard_close_after_minutes,
            "visit_gap_minutes": self.visit_gap_minutes,
        }))
        return data

    def fingerprint(self) -> str:
        return _sha256(self.as_dict())


def evidence_fingerprint(mission: VideoMission, inputs: Sequence[FrameInput],
                         telemetry: Sequence[TelemetryRecord]) -> str:
    """SHA-256 over the mission, every frame, its stored correlation result and
    ALL of the mission's telemetry (matched or not), in sequence order.

    Excluded on purpose: ``correlated_at`` (re-running an identical correlation is
    not a change of evidence).
    """
    def correlation(link: FrameTelemetryLink) -> dict[str, Any]:
        c = link.correlation
        return {"quality": c.quality.value, "offset_seconds": c.offset_seconds,
                "location_conflict": c.location_conflict, "note": c.note,
                "tolerance_seconds": link.tolerance_seconds,
                "telemetry": c.telemetry.model_dump(mode="json") if c.telemetry else None}

    return _sha256({
        "mission": mission.model_dump(mode="json"),
        "frames": [{"frame": f.model_dump(mode="json"), "correlation": correlation(link)}
                   for f, link in inputs],
        "telemetry": [r.model_dump(mode="json") for r in sorted(telemetry, key=lambda r: r.sequence)],
    })


def _match(c: TelemetryCorrelation) -> tuple[Any, ...]:
    """Everything a correlation result decides (the record content is re-read with it)."""
    return (c.quality, c.telemetry_id, c.offset_seconds, c.location_conflict, c.note)


def stale_correlations(mission_id: str, inputs: Sequence[FrameInput],
                       telemetry: Sequence[TelemetryRecord]) -> list[str]:
    """Frames whose stored correlation differs from what the mission's telemetry gives now.

    Re-derived with the same domain function and the stored tolerance, so a
    difference can only come from telemetry stored after the correlation ran
    (or from a frame changed since).
    """
    ordered = sorted(telemetry, key=lambda r: (r.timestamp, r.sequence))
    times = [r.timestamp for r in ordered]
    stale: list[str] = []
    for frame, link in inputs:
        tolerance = timedelta(seconds=link.tolerance_seconds)
        now = correlate_telemetry(mission_id, frame.timestamp, frame.location_id,
                                  nearby_telemetry(ordered, times, frame.timestamp, tolerance), tolerance)
        if _match(now) != _match(link.correlation):
            stale.append(frame.frame_id)
    return stale


class AnalysisOutcome(StrEnum):
    CREATED = "CREATED"        # analysed now and stored
    UNCHANGED = "UNCHANGED"    # already stored with identical settings and evidence; nothing written


@dataclass(frozen=True)
class AnalysisResult:
    outcome: AnalysisOutcome
    analysis: MissionSecurityAnalysis


class MissionAnalysis:
    def __init__(self, missions: MissionRepository, frames: VideoFrameRepository,
                 telemetry: TelemetryRepository, correlations: CorrelationRepository,
                 analyses: MissionAnalysisRepository, detector: TextDetector,
                 memory_factory: SightingMemoryFactory, settings: AnalysisSettings | None = None) -> None:
        self._missions = missions
        self._frames = frames
        self._telemetry = telemetry
        self._correlations = correlations
        self._analyses = analyses
        self._detector = detector
        self._memory_factory = memory_factory
        self._settings = settings or AnalysisSettings()

    @property
    def settings(self) -> AnalysisSettings:
        return self._settings

    def get(self, mission_id: str) -> MissionSecurityAnalysis | None:
        """The stored analysis of the mission, or None if it was never analysed."""
        return self._analyses.get(mission_id)

    def analyse(self, mission_id: str) -> AnalysisResult:
        """Analyse a finished, correlated mission and store the result. Safe to repeat.

        MissionNotFoundError / MissionNotReadyError: nothing written. Readiness is
        checked first, also when an analysis is already stored, so a stale
        correlation is always reported as such.
        ConflictingRecordError: already analysed with different settings or evidence;
        the stored analysis is kept unchanged.
        """
        mission, inputs, telemetry = self._ready_inputs(mission_id)
        config_fp = self._settings.fingerprint()
        evidence_fp = evidence_fingerprint(mission, inputs, telemetry)
        existing = self._analyses.get(mission_id)
        if existing is not None:
            return self._compare(existing, config_fp, evidence_fp)

        analysis = self._run(mission, inputs, config_fp, evidence_fp)
        try:
            stored = self._analyses.add(analysis)
        except DuplicateRecordError:
            # Another session stored an analysis between our check and our write:
            # re-read it and apply the same comparison.
            existing = self._analyses.get(mission_id)
            if existing is None:
                raise
            return self._compare(existing, config_fp, evidence_fp)
        log.info("mission analysed", extra={
            "mission_id": mission_id, "frames": len(stored.frames), "rule_hits": len(stored.hits),
            "incidents": len(stored.incidents)})
        return AnalysisResult(AnalysisOutcome.CREATED, stored)

    # ------------------------------------------------------------ helpers
    def _ready_inputs(self, mission_id: str) -> tuple[VideoMission, list[FrameInput], list[TelemetryRecord]]:
        mission = self._missions.get(mission_id)
        if mission is None:
            raise MissionNotFoundError(mission_id)
        if mission.status not in FINISHED:
            raise MissionNotReadyError(
                f"Mission {mission_id} is {mission.status.value}. Only finished (COMPLETED or FAILED) "
                "missions are analysed, because a running mission can still receive frames. "
                "Nothing was written.")
        frames = self._frames.for_mission(mission_id)
        links = self._correlations.for_frames([f.frame_id for f in frames])
        uncorrelated = [f.frame_id for f in frames if f.frame_id not in links]
        if uncorrelated:
            raise MissionNotReadyError(
                f"{len(uncorrelated)} frame(s) of mission {mission_id} have no stored telemetry "
                f"correlation (first: {uncorrelated[0]}). Correlate the mission's telemetry first: a frame "
                "that was never correlated is not the same as a frame with MISSING telemetry. "
                "Nothing was written.")
        ordered = sorted(frames, key=lambda f: (f.timestamp, f.frame_number))
        inputs = [(f, links[f.frame_id]) for f in ordered]
        telemetry = self._telemetry.for_mission(mission_id)
        stale = stale_correlations(mission_id, inputs, telemetry)
        if stale:
            raise MissionNotReadyError(
                f"The stored telemetry correlation of mission {mission_id} is out of date: {len(stale)} "
                f"frame(s) would now match differently (first: {stale[0]}), because telemetry was stored "
                "after the correlation ran. Run the correlation again first. Nothing was written.")
        return mission, inputs, telemetry

    def _compare(self, existing: MissionSecurityAnalysis, config_fp: str, evidence_fp: str) -> AnalysisResult:
        changed = [what for what, stored, now in (
            ("analysis version", existing.analysis_version, ANALYSIS_VERSION),
            ("settings", existing.config_fingerprint, config_fp),
            ("evidence (frames, correlation or telemetry)", existing.evidence_fingerprint, evidence_fp))
            if stored != now]
        if changed:
            when = f" on {existing.analysed_at:%Y-%m-%d %H:%M} UTC" if existing.analysed_at else ""
            raise ConflictingRecordError(
                f"Mission {existing.mission_id} was already analysed{when} with different "
                f"{' and '.join(changed)}. The stored analysis was kept unchanged; re-analysis is not "
                "supported yet.")
        return AnalysisResult(AnalysisOutcome.UNCHANGED, existing)

    def _run(self, mission: VideoMission, inputs: Sequence[FrameInput],
             config_fp: str, evidence_fp: str) -> MissionSecurityAnalysis:
        s = self._settings
        memory = self._memory_factory(s.visit_gap_minutes)
        manager = IncidentManager(close_after_minutes=s.close_after_minutes,
                                  hazard_close_after_minutes=s.hazard_close_after_minutes)
        frames: list[AnalysedFrame] = []
        hits: list[RuleHitRecord] = []
        basis: list[HitBasisRecord] = []
        evidence: dict[int, list[str]] = {}       # IncidentManager incident id -> hit IDs, in order
        notified: dict[int, list[IncidentNotificationRecord]] = {}   # incident id -> notifications
        try:
            for frame, link in inputs:
                telemetry = link.correlation.telemetry
                battery = telemetry.battery_pct if telemetry else None
                altitude = telemetry.altitude_m if telemetry else None
                detections = tuple(self._detector(frame.description))
                frames.append(AnalysedFrame(
                    frame_id=frame.frame_id, mission_id=mission.mission_id, timestamp=frame.timestamp,
                    location_id=frame.location_id, telemetry_quality=link.quality,
                    telemetry_id=link.correlation.telemetry_id,
                    telemetry_offset_seconds=link.correlation.offset_seconds,
                    battery_pct=battery, altitude_m=altitude, detections=detections,
                    unavailable_rules=unavailable_rules(location_reported=frame.location_id is not None,
                                                        battery_known=battery is not None)))
                if frame.location_id is None:
                    continue                        # NOT evaluated: see the module docstring
                parsed = ParsedObservation(
                    timestamp=frame.timestamp, location=frame.location_id, altitude_m=altitude,
                    battery_pct=battery, detections=list(detections), raw_text=frame.description,
                    reader=s.reader)
                memory_id, sightings = memory.save_frame(parsed)
                if [x.detection for x in sightings] != list(detections):    # pragma: no cover
                    raise DataIntegrityError(f"Frame {frame.frame_id}: memory returned sightings that do "
                                             "not match the frame's detections; nothing was written.")
                fired = evaluate(parsed, sightings, s.rule_config, frame_id=memory_id)
                notes = manager.process(fired, frame.timestamp)
                open_by_key = {inc.key: inc for inc in manager.open_incidents()}
                for ordinal, hit in enumerate(fired, start=1):
                    hit_id = hit_id_for(frame.frame_id, ordinal)
                    basis.extend(self._basis(hit_id, frame.frame_id, link, hit, parsed, sightings))
                    hits.append(RuleHitRecord(
                        hit_id=hit_id, mission_id=mission.mission_id, frame_id=frame.frame_id,
                        ordinal=ordinal, rule_id=hit.rule_id, rule_name=hit.rule_name, level=hit.level,
                        title=hit.title, reason=hit.reason, recommendation=hit.recommendation,
                        timestamp=hit.timestamp, location=hit.location, incident_key=hit.incident_key))
                    evidence.setdefault(open_by_key[hit.incident_key].id, []).append(hit_id)
                for note in notes:
                    trigger = next(n for n, hit in enumerate(fired, start=1) if hit is note.trigger)
                    sent = notified.setdefault(note.incident_id, [])
                    incident_id = incident_id_for(mission.mission_id, note.incident_id)
                    sent.append(IncidentNotificationRecord(
                        notification_id=notification_id_for(incident_id, len(sent) + 1),
                        incident_id=incident_id, mission_id=mission.mission_id, ordinal=len(sent) + 1,
                        kind=NotificationKind(note.kind), level=note.level, title=note.title,
                        reason=note.reason, recommendation=note.recommendation, timestamp=note.timestamp,
                        hit_id=hit_id_for(frame.frame_id, trigger), frame_id=frame.frame_id))
        finally:
            memory.close()

        incidents = tuple(
            MissionIncidentRecord(
                incident_id=incident_id_for(mission.mission_id, inc.id), mission_id=mission.mission_id,
                ordinal=inc.id, incident_key=inc.key, location=inc.location, level=inc.level,
                title=inc.title, reason=inc.reason, recommendation=inc.recommendation,
                opened_at=inc.opened_at, last_seen=inc.last_seen,
                auto_status=IncidentAutoStatus.CLOSED if inc.status == "closed" else IncidentAutoStatus.OPEN,
                closed_at=inc.closed_at, rule_ids=tuple(sorted(inc.rules)),
                evidence_hit_ids=tuple(evidence.get(inc.id, ())))
            for inc in manager.incidents)
        return MissionSecurityAnalysis(
            mission_id=mission.mission_id, analysis_version=ANALYSIS_VERSION, config_fingerprint=config_fp,
            evidence_fingerprint=evidence_fp, reader=s.reader, settings=s.as_dict(),
            perception_modality=PerceptionModality.TEXT_DESCRIPTION,
            frames=tuple(frames), hits=tuple(hits), incidents=incidents, basis=tuple(basis),
            notifications=tuple(n for inc in manager.incidents for n in notified.get(inc.id, ())))

    def _basis(self, hit_id: str, frame_id: str, link: FrameTelemetryLink, hit: RuleHit,
               parsed: ParsedObservation, sightings: Sequence[Sighting]) -> list[HitBasisRecord]:
        """What `hit` was decided on, citing this frame's detection or matched telemetry."""
        records = []
        items = rule_basis(hit, parsed, sightings, self._settings.rule_config)
        for ordinal, item in enumerate(items, start=1):
            telemetry = item.kind is BasisKind.TELEMETRY
            records.append(HitBasisRecord(
                hit_id=hit_id, ordinal=ordinal, kind=item.kind, frame_id=frame_id,
                detection_ordinal=None if item.detection_index is None else item.detection_index + 1,
                telemetry_id=link.correlation.telemetry_id if telemetry else None,
                facts=item.facts_dict()))
        return records
