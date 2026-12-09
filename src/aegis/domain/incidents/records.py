"""Persisted results of analysing a stored mission: the mission evidence chain.

    video frame -> analysed frame (+ detections) -> rule hit -> mission incident
                                                       |            |
                                       basis (detection,     notification (written
                                       telemetry, history)   from one evidence hit)

IDs are derived from data, never generated, so the same mission analysed with the
same settings and evidence always gets the same IDs:

    rule hit          <frame_id>-H<nn>      order in which the engine emitted it on that frame
    mission incident  <mission_id>-I<nnn>   order in which the incident opened
    notification      <incident_id>-N<nn>   order in which the incident manager sent it (v2+)

Analysis version 1 (Stage A) stored no notifications and no rule basis. Such an
analysis stays valid and readable; it reports that provenance as not recorded.

Severity, automatic status and every text field come from the deterministic rules
engine and ``IncidentManager``. Nothing here is written by a person or a model.

Missing data is explicit, never guessed:
  - A frame whose location was not reported (``location_id is None``) is NOT
    evaluated. No rule ran for it, and its detections are recorded but were not
    added to visit or dwell memory.
  - A frame without a battery reading has the battery rule recorded as unavailable.
An unavailable rule is never a "nothing found" result.
"""
from __future__ import annotations

import re
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from aegis.domain.evidence import PerceptionModality, detection_id_for, notification_id_for
from aegis.domain.observations import Detection
from aegis.domain.security_rules.basis import BASIS_KINDS, BasisKind, FactValue
from aegis.domain.security_rules.engine import RULE_CATALOGUE, RULES_NEEDING_BATTERY
from aegis.domain.security_rules.entities import Level
from aegis.domain.telemetry import CorrelationQuality

ALL_RULE_IDS: tuple[int, ...] = tuple(sorted(spec.rule_id for spec in RULE_CATALOGUE))

# The first analysis version that records notifications and the rule basis.
PROVENANCE_SINCE_VERSION = 2

HIT_ID_PATTERN = r"^.+-F\d{6,}-H\d{2,}$"
INCIDENT_ID_PATTERN = r"^.+-I\d{3,}$"
FINGERPRINT_PATTERN = r"^[0-9a-f]{64}$"

Fingerprint = Annotated[str, StringConstraints(pattern=FINGERPRINT_PATTERN)]
HitId = Annotated[str, StringConstraints(pattern=HIT_ID_PATTERN)]
IncidentId = Annotated[str, StringConstraints(pattern=INCIDENT_ID_PATTERN)]
Text = Annotated[str, StringConstraints(min_length=1)]


def hit_id_for(frame_id: str, ordinal: int) -> str:
    """The rule hit ID: the frame it fired on and its position in the engine's output."""
    if ordinal < 1:
        raise ValueError("a rule hit ordinal starts at 1")
    return f"{frame_id}-H{ordinal:02d}"


def incident_id_for(mission_id: str, ordinal: int) -> str:
    """The mission incident ID: the mission and the order in which the incident opened."""
    if ordinal < 1:
        raise ValueError("an incident ordinal starts at 1")
    return f"{mission_id}-I{ordinal:03d}"


def _belongs(record_id: str, mission_id: str, kind: str) -> bool:
    """True if `record_id` is a frame (kind F) or telemetry (kind T) ID of exactly this mission."""
    return re.fullmatch(re.escape(mission_id) + rf"-{kind}\d{{6,}}", record_id) is not None


class FrameEvaluation(StrEnum):
    COMPLETE = "COMPLETE"              # every rule was evaluated
    PARTIAL = "PARTIAL"                # some rules could not be evaluated (see unavailable_rules)
    NOT_EVALUATED = "NOT_EVALUATED"    # no rule could be evaluated


def unavailable_rules(*, location_reported: bool, battery_known: bool) -> tuple[int, ...]:
    """The rules that cannot be evaluated for a frame, given what it reported."""
    if not location_reported:
        return ALL_RULE_IDS
    if not battery_known:
        return tuple(sorted(RULES_NEEDING_BATTERY))
    return ()


class AnalysedFrame(BaseModel):
    """One stored video frame as the analysis saw it: inputs, detections and what could not be evaluated."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    frame_id: str
    mission_id: str
    timestamp: datetime
    location_id: str | None                     # as the frame reported it; None = not reported
    telemetry_quality: CorrelationQuality       # the stored correlation result used
    telemetry_id: str | None = None             # None when the quality is MISSING
    telemetry_offset_seconds: float | None = None
    battery_pct: float | None = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    altitude_m: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    detections: tuple[Detection, ...] = ()
    unavailable_rules: tuple[int, ...] = ()

    @model_validator(mode="after")
    def _consistent(self) -> AnalysedFrame:
        if not _belongs(self.frame_id, self.mission_id, "F"):
            raise ValueError(f"frame {self.frame_id} is not a frame of mission {self.mission_id}")
        missing = self.telemetry_quality is CorrelationQuality.MISSING
        if missing != (self.telemetry_id is None) or missing != (self.telemetry_offset_seconds is None):
            raise ValueError("telemetry ID and offset are present exactly when telemetry was matched")
        if self.telemetry_quality is CorrelationQuality.EXACT and self.telemetry_offset_seconds != 0:
            raise ValueError("an EXACT telemetry match has a zero offset")
        if self.telemetry_id is not None and not _belongs(self.telemetry_id, self.mission_id, "T"):
            raise ValueError(f"telemetry {self.telemetry_id} is not telemetry of mission {self.mission_id}")
        if self.telemetry_id is None and (self.battery_pct is not None or self.altitude_m is not None):
            raise ValueError("battery and altitude can only come from matched telemetry")
        rules = self.unavailable_rules
        if list(rules) != sorted(set(rules)) or not set(rules) <= set(ALL_RULE_IDS):
            raise ValueError("unavailable rules must be known rule IDs, ascending and unique")
        if self.location_id is None and rules != ALL_RULE_IDS:
            raise ValueError("a frame without a location cannot have any rule evaluated")
        if self.battery_pct is None and not set(rules) >= RULES_NEEDING_BATTERY:
            raise ValueError("a frame without a battery reading cannot have the battery rule evaluated")
        return self

    @property
    def evaluation(self) -> FrameEvaluation:
        if not self.unavailable_rules:
            return FrameEvaluation.COMPLETE
        if set(self.unavailable_rules) >= set(ALL_RULE_IDS):
            return FrameEvaluation.NOT_EVALUATED
        return FrameEvaluation.PARTIAL

    @property
    def limitations(self) -> tuple[str, ...]:
        """Plain-language reasons why this frame was evaluated with reduced context."""
        notes: list[str] = []
        if self.location_id is None:
            notes.append("Location not reported: no rule was evaluated, and its detections were not "
                         "added to visit or dwell memory.")
        if self.telemetry_quality is CorrelationQuality.MISSING:
            notes.append("No telemetry within the correlation tolerance: battery and altitude unknown.")
        elif self.telemetry_quality is CorrelationQuality.APPROXIMATE:
            notes.append(f"Battery and altitude come from telemetry recorded "
                         f"{self.telemetry_offset_seconds:+.0f}s from the frame.")
        if self.telemetry_id is not None and self.battery_pct is None:
            notes.append("The matched telemetry has no battery value.")
        if self.location_id is not None and self.battery_pct is None:
            rules = ", ".join(str(r) for r in sorted(RULES_NEEDING_BATTERY))
            notes.append(f"Battery rule ({rules}) not evaluated.")
        return tuple(notes)


class RuleHitRecord(BaseModel):
    """One rule firing on one analysed frame, exactly as the rules engine produced it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    hit_id: HitId
    mission_id: str
    frame_id: str
    ordinal: int = Field(ge=1)
    rule_id: int = Field(ge=1)
    rule_name: Text
    level: Level
    title: Text
    reason: Text
    recommendation: Text
    timestamp: datetime
    location: Text
    incident_key: Text

    @model_validator(mode="after")
    def _consistent(self) -> RuleHitRecord:
        if self.hit_id != hit_id_for(self.frame_id, self.ordinal):
            raise ValueError(f"rule hit ID {self.hit_id} does not match its frame and ordinal")
        if not _belongs(self.frame_id, self.mission_id, "F"):
            raise ValueError(f"frame {self.frame_id} is not a frame of mission {self.mission_id}")
        return self


class IncidentAutoStatus(StrEnum):
    """Set by IncidentManager after a quiet period. NOT the human review status."""

    OPEN = "OPEN"
    CLOSED = "CLOSED"


class MissionIncidentRecord(BaseModel):
    """One incident of a mission, as IncidentManager left it at the end of the analysis."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    incident_id: IncidentId
    mission_id: str
    ordinal: int = Field(ge=1)
    incident_key: Text
    location: Text
    level: Level
    title: Text
    reason: Text
    recommendation: Text
    opened_at: datetime
    last_seen: datetime
    auto_status: IncidentAutoStatus
    closed_at: datetime | None = None    # time of the first frame processed after the quiet period
    rule_ids: tuple[int, ...] = Field(min_length=1)
    evidence_hit_ids: tuple[HitId, ...] = Field(min_length=1)    # in the order they were added

    @model_validator(mode="after")
    def _consistent(self) -> MissionIncidentRecord:
        if self.incident_id != incident_id_for(self.mission_id, self.ordinal):
            raise ValueError(f"incident ID {self.incident_id} does not match its mission and ordinal")
        if (self.auto_status is IncidentAutoStatus.CLOSED) != (self.closed_at is not None):
            raise ValueError("an incident has a close time exactly when it is CLOSED")
        if self.last_seen < self.opened_at:
            raise ValueError("an incident cannot be last seen before it opened")
        if self.closed_at is not None and self.closed_at < self.last_seen:
            raise ValueError("an incident cannot close before it was last seen")
        if list(self.rule_ids) != sorted(set(self.rule_ids)):
            raise ValueError("incident rule IDs must be ascending and unique")
        if len(set(self.evidence_hit_ids)) != len(self.evidence_hit_ids):
            raise ValueError("an incident lists each evidence hit once")
        return self


class NotificationKind(StrEnum):
    NEW = "NEW"
    ESCALATED = "ESCALATED"
    UPDATED = "UPDATED"


class IncidentNotificationRecord(BaseModel):
    """One notification IncidentManager produced for an incident, and the hit it was written from."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    notification_id: str
    incident_id: IncidentId
    mission_id: str
    ordinal: int = Field(ge=1)
    kind: NotificationKind
    level: Level                          # the incident's level when it was sent
    title: Text
    reason: Text
    recommendation: Text
    timestamp: datetime                   # site-local time of the triggering frame
    hit_id: HitId                         # the evidence hit whose text was sent
    frame_id: str

    @model_validator(mode="after")
    def _consistent(self) -> IncidentNotificationRecord:
        if self.notification_id != notification_id_for(self.incident_id, self.ordinal):
            raise ValueError(f"notification ID {self.notification_id} does not match its incident "
                             "and ordinal")
        if not self.hit_id.startswith(f"{self.frame_id}-H"):
            raise ValueError(f"notification {self.notification_id}: hit {self.hit_id} is not on "
                             f"{self.frame_id}")
        return self


class HitBasisRecord(BaseModel):
    """One input a rule hit was decided on (see aegis.domain.security_rules.basis)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    hit_id: HitId
    ordinal: int = Field(ge=1)
    kind: BasisKind
    frame_id: str
    detection_ordinal: int | None = Field(default=None, ge=1)   # DETECTION / HISTORY: which detection
    telemetry_id: str | None = None                              # TELEMETRY: the frame's matched record
    facts: dict[str, FactValue]

    @model_validator(mode="after")
    def _consistent(self) -> HitBasisRecord:
        telemetry = self.kind is BasisKind.TELEMETRY
        if telemetry != (self.detection_ordinal is None) or telemetry != (self.telemetry_id is not None):
            raise ValueError("a TELEMETRY basis names telemetry; a DETECTION or HISTORY basis names "
                             "a detection")
        if not self.hit_id.startswith(f"{self.frame_id}-H"):
            raise ValueError(f"basis of {self.hit_id} names another frame ({self.frame_id})")
        return self

    @property
    def evidence_id(self) -> str:
        """The cited record: a detection ID, or the telemetry ID."""
        if self.detection_ordinal is not None:
            return detection_id_for(self.frame_id, self.detection_ordinal)
        assert self.telemetry_id is not None            # guaranteed by the validator
        return self.telemetry_id


class AnalysisHeader(BaseModel):
    """What a stored analysis is, without its records: version, provenance and counts."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    mission_id: str
    analysis_version: int = Field(ge=1)
    config_fingerprint: Fingerprint
    evidence_fingerprint: Fingerprint
    reader: Text                                   # the perception method, e.g. "keyword"
    perception_modality: PerceptionModality
    analysed_at: datetime                          # system time (UTC)
    frame_count: int = Field(ge=0)
    detection_count: int = Field(ge=0)
    hit_count: int = Field(ge=0)
    incident_count: int = Field(ge=0)
    notification_count: int = Field(ge=0)
    basis_count: int = Field(ge=0)

    @property
    def provenance_recorded(self) -> bool:
        return self.analysis_version >= PROVENANCE_SINCE_VERSION


class MissionSecurityAnalysis(BaseModel):
    """The complete, self-consistent result of analysing one mission.

    The validator checks the whole evidence chain, so an inconsistent analysis can
    be neither stored nor read back.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    mission_id: str
    analysis_version: int = Field(ge=1)
    config_fingerprint: Fingerprint        # rule settings, reader, incident and memory settings, version
    evidence_fingerprint: Fingerprint      # mission, frames, correlation results and matched telemetry
    reader: Text
    settings: dict[str, Any]               # the settings the config fingerprint was computed from
    analysed_at: datetime | None = None    # system time (UTC) it was stored; None before storing
    perception_modality: PerceptionModality = PerceptionModality.TEXT_DESCRIPTION
    frames: tuple[AnalysedFrame, ...]
    hits: tuple[RuleHitRecord, ...]
    incidents: tuple[MissionIncidentRecord, ...]
    notifications: tuple[IncidentNotificationRecord, ...] = ()   # incident, then ordinal order (v2+)
    basis: tuple[HitBasisRecord, ...] = ()                        # hit, then ordinal order (v2+)

    @property
    def provenance_recorded(self) -> bool:
        """False for a version-1 analysis: it stored no notifications and no rule basis."""
        return self.analysis_version >= PROVENANCE_SINCE_VERSION

    def notifications_of(self, incident_id: str) -> tuple[IncidentNotificationRecord, ...]:
        return tuple(n for n in self.notifications if n.incident_id == incident_id)

    def basis_of(self, hit_id: str) -> tuple[HitBasisRecord, ...]:
        return tuple(b for b in self.basis if b.hit_id == hit_id)

    @property
    def detection_count(self) -> int:
        return sum(len(f.detections) for f in self.frames)

    def frames_with(self, evaluation: FrameEvaluation) -> tuple[AnalysedFrame, ...]:
        return tuple(f for f in self.frames if f.evaluation is evaluation)

    def evidence_of(self, incident_id: str) -> tuple[RuleHitRecord, ...]:
        """The incident's evidence hits, in the order they were added."""
        incident = next((i for i in self.incidents if i.incident_id == incident_id), None)
        if incident is None:
            return ()
        hits = {h.hit_id: h for h in self.hits}
        return tuple(hits[h] for h in incident.evidence_hit_ids)

    @model_validator(mode="after")
    def _evidence_chain_is_consistent(self) -> MissionSecurityAnalysis:
        self._check_frames()
        position = self._check_hits()
        self._check_incidents(position)
        if not self.provenance_recorded:
            if self.notifications or self.basis:
                raise ValueError(f"analysis version {self.analysis_version} records no notifications "
                                 "or basis")
            return self
        self._check_basis()
        self._check_notifications(position)
        return self

    def _check_frames(self) -> None:
        if any(f.mission_id != self.mission_id for f in self.frames):
            raise ValueError("every analysed frame belongs to the analysed mission")
        if len({f.frame_id for f in self.frames}) != len(self.frames):
            raise ValueError("each frame is analysed once")
        if any(b.timestamp < a.timestamp for a, b in zip(self.frames, self.frames[1:], strict=False)):
            raise ValueError("analysed frames are in time order")

    def _check_hits(self) -> dict[str, tuple[int, int]]:
        """Check every hit against its frame; return each hit's (frame position, ordinal)."""
        frames = {f.frame_id: (n, f) for n, f in enumerate(self.frames)}
        position: dict[str, tuple[int, int]] = {}
        for hit in self.hits:
            if hit.mission_id != self.mission_id or hit.frame_id not in frames:
                raise ValueError(f"rule hit {hit.hit_id} does not belong to an analysed frame "
                                 "of this mission")
            n, frame = frames[hit.frame_id]
            if hit.rule_id in frame.unavailable_rules:
                raise ValueError(f"rule hit {hit.hit_id}: rule {hit.rule_id} was unavailable for its frame")
            if hit.timestamp != frame.timestamp or hit.location != frame.location_id:
                raise ValueError(f"rule hit {hit.hit_id} does not match its frame's time and location")
            position[hit.hit_id] = (n, hit.ordinal)
        if len(position) != len(self.hits):
            raise ValueError("rule hit IDs are unique")
        order = [position[h.hit_id] for h in self.hits]
        if order != sorted(order):
            raise ValueError("rule hits are in frame order, then engine order")
        per_frame: dict[int, list[int]] = {}
        for n, ordinal in order:
            per_frame.setdefault(n, []).append(ordinal)
        if any(ordinals != list(range(1, len(ordinals) + 1)) for ordinals in per_frame.values()):
            raise ValueError("rule hit ordinals on a frame are 1, 2, 3, ...")
        return position

    def _check_incidents(self, position: dict[str, tuple[int, int]]) -> None:
        if [i.ordinal for i in self.incidents] != list(range(1, len(self.incidents) + 1)):
            raise ValueError("incident ordinals are 1, 2, 3, ... in opening order")
        hits = {h.hit_id: h for h in self.hits}
        claimed: set[str] = set()
        for inc in self.incidents:
            if inc.mission_id != self.mission_id:
                raise ValueError(f"incident {inc.incident_id} belongs to another mission")
            evidence = []
            for hit_id in inc.evidence_hit_ids:
                if hit_id not in hits or hit_id in claimed:
                    raise ValueError(f"incident {inc.incident_id}: evidence {hit_id} is unknown or already "
                                     "evidence of another incident")
                claimed.add(hit_id)
                evidence.append(hits[hit_id])
            if any(h.incident_key != inc.incident_key for h in evidence):
                raise ValueError(f"incident {inc.incident_id}: evidence with a different incident key")
            if [position[h.hit_id] for h in evidence] != sorted(position[h.hit_id] for h in evidence):
                raise ValueError(f"incident {inc.incident_id}: evidence is not in time order")
            if inc.rule_ids != tuple(sorted({h.rule_id for h in evidence})):
                raise ValueError(f"incident {inc.incident_id}: rule IDs differ from its evidence")
            if inc.level != max(h.level for h in evidence):
                raise ValueError(f"incident {inc.incident_id}: level differs from its most serious evidence")
            if inc.opened_at != evidence[0].timestamp or inc.last_seen != evidence[-1].timestamp:
                raise ValueError(f"incident {inc.incident_id}: open/last-seen times differ from its evidence")
        if claimed != set(hits):
            raise ValueError("every rule hit is evidence of exactly one incident")

    def _check_basis(self) -> None:
        hits = {h.hit_id: h for h in self.hits}
        frames = {f.frame_id: f for f in self.frames}
        grouped: dict[str, list[HitBasisRecord]] = {}
        for item in self.basis:
            hit = hits.get(item.hit_id)
            if hit is None or item.frame_id != hit.frame_id:
                raise ValueError(f"basis of {item.hit_id} does not belong to a hit of this analysis")
            frame = frames[item.frame_id]
            if item.detection_ordinal is not None and item.detection_ordinal > len(frame.detections):
                raise ValueError(f"basis of {item.hit_id} names a detection its frame does not have")
            if item.telemetry_id is not None and item.telemetry_id != frame.telemetry_id:
                raise ValueError(f"basis of {item.hit_id} names telemetry not matched to its frame")
            grouped.setdefault(item.hit_id, []).append(item)
        if list(grouped) != [h for h in hits if h in grouped]:
            raise ValueError("basis items are in rule hit order")
        for hit in self.hits:
            items = grouped.get(hit.hit_id, [])
            if [i.ordinal for i in items] != list(range(1, len(items) + 1)):
                raise ValueError(f"basis of {hit.hit_id}: ordinals are 1, 2, 3, ...")
            if tuple(i.kind for i in items) != BASIS_KINDS.get(hit.rule_id):
                raise ValueError(f"basis of {hit.hit_id} does not match what rule {hit.rule_id} decides on")
            if len({i.detection_ordinal for i in items}) != 1:
                raise ValueError(f"basis of {hit.hit_id} names more than one detection")

    def _check_notifications(self, position: dict[str, tuple[int, int]]) -> None:
        incidents = {i.incident_id: i for i in self.incidents}
        hits = {h.hit_id: h for h in self.hits}
        grouped: dict[str, list[IncidentNotificationRecord]] = {}
        for note in self.notifications:
            incident = incidents.get(note.incident_id)
            if incident is None or note.mission_id != self.mission_id:
                raise ValueError(f"notification {note.notification_id} belongs to no incident of "
                                 "this analysis")
            if note.hit_id not in incident.evidence_hit_ids:
                raise ValueError(f"notification {note.notification_id} cites a hit that is not its "
                                 "incident's evidence")
            hit = hits[note.hit_id]
            if (note.frame_id, note.timestamp) != (hit.frame_id, hit.timestamp):
                raise ValueError(f"notification {note.notification_id} differs from its hit's frame and time")
            if (note.title, note.reason, note.recommendation) != (hit.title, hit.reason, hit.recommendation):
                raise ValueError(f"notification {note.notification_id} was not written from its hit")
            if note.level < hit.level or note.level > incident.level:
                raise ValueError(f"notification {note.notification_id}: level outside its hit and incident")
            grouped.setdefault(note.incident_id, []).append(note)
        if list(grouped) != [i for i in incidents if i in grouped]:
            raise ValueError("notifications are in incident order")
        for incident in self.incidents:
            notes = grouped.get(incident.incident_id, [])
            if [n.ordinal for n in notes] != list(range(1, len(notes) + 1)):
                raise ValueError(f"incident {incident.incident_id}: notification ordinals are 1, 2, 3, ...")
            kinds = [n.kind for n in notes]
            if not kinds or kinds[0] is not NotificationKind.NEW or NotificationKind.NEW in kinds[1:]:
                raise ValueError(f"incident {incident.incident_id}: exactly one NEW notification, sent first")
            if notes[0].timestamp != incident.opened_at:
                raise ValueError(f"incident {incident.incident_id}: NEW notification not sent when it opened")
            order = [position[n.hit_id] for n in notes]
            if order != sorted(order) or len({p[0] for p in order}) != len(order):
                raise ValueError(f"incident {incident.incident_id}: at most one notification per frame, "
                                 "in time order")
