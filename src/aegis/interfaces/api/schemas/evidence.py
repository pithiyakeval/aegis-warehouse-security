"""Evidence schemas: stored mission analysis, incidents, rule hits, basis, notifications, review,
the derived event timeline and the evidence-ID resolver.

Every response is built from the application read models in ``aegis.application.evidence``
(the same service the dashboard and future agent tools use). Nothing here computes evidence.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from aegis.application.evidence import (
    DetectionEvidence,
    EvidenceItem,
    FrameEvidence,
    FrameRecord,
    IncidentDossier,
    IncidentSummary,
    MissionEvidenceSummary,
    ReviewView,
    TelemetryLinkView,
)
from aegis.application.mission_analysis import AnalysisOutcome
from aegis.domain.evidence import (
    AuditEntry,
    DataSource,
    EventKind,
    EvidenceEntry,
    EvidenceEvent,
    EvidenceKind,
    EvidenceScope,
    FingerprintScope,
    PerceptionModality,
    Provenance,
)
from aegis.domain.incidents.records import (
    AnalysedFrame,
    AnalysisHeader,
    HitBasisRecord,
    IncidentAutoStatus,
    IncidentNotificationRecord,
    MissionIncidentRecord,
    NotificationKind,
    RuleHitRecord,
)
from aegis.domain.incidents.review import AuditAction, ReviewNote, ReviewStatus
from aegis.domain.observations import ObjectType
from aegis.domain.security_rules.basis import BasisKind, FactValue
from aegis.domain.telemetry import CorrelationQuality
from aegis.domain.values import MetadataValue
from aegis.domain.video import FrameStatus
from aegis.interfaces.api.schemas.common import SITE_TIME, SYSTEM_TIME, PageResponse
from aegis.interfaces.api.schemas.missions import MissionResponse
from aegis.interfaces.api.schemas.telemetry import TelemetryResponse

LevelName = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
LEVEL = "Severity assigned by the deterministic security rules: LOW < MEDIUM < HIGH < CRITICAL."

LIMITATIONS = "What this evidence can and cannot show. Read before drawing conclusions."


# ---------------------------------------------------------------- provenance and analysis
class ProvenanceResponse(BaseModel):
    """Where the evidence came from and what produced it."""

    source: DataSource = Field(description="SIMULATED: generated demo data. RECORDED: stored mission data "
                                           "that is not marked as simulated.")
    perception_modality: PerceptionModality | None = Field(
        description="How the scene was perceived. TEXT_DESCRIPTION: detections were read from the frame's "
                    "text description (simulated perception); no image was analysed. Null: no perception "
                    "step was involved.")
    perception_method: str | None = Field(description="The perception method, e.g. `keyword` (the "
                                                      "deterministic keyword reader). Not a language model.")
    simulated_perception: bool = Field(description="True when the perception was text-based, not visual.")
    producer: str = Field(description="`mission-analysis` (stored analysis) or `video-ingestion` (stored "
                                      "frames and telemetry only).")
    analysis_version: int | None
    config_fingerprint: str | None = Field(description="SHA-256 of the analysis settings.")
    evidence_fingerprint: str | None = Field(description="SHA-256 of the analysed frames, correlation "
                                                         "results and telemetry.")

    @classmethod
    def of(cls, p: Provenance) -> ProvenanceResponse:
        return cls(source=p.source, perception_modality=p.perception_modality,
                   perception_method=p.perception_method, simulated_perception=p.simulated_perception,
                   producer=p.producer, analysis_version=p.analysis_version,
                   config_fingerprint=p.config_fingerprint, evidence_fingerprint=p.evidence_fingerprint)


class AnalysisHeaderResponse(BaseModel):
    """The stored security analysis of a mission: version, fingerprints and record counts."""

    analysis_version: int = Field(description="1: notifications and rule basis were not recorded. "
                                              "2: they are recorded.")
    provenance_recorded: bool = Field(description="Notifications and rule basis are stored (version 2+).")
    reader: str = Field(description="Perception method used, e.g. `keyword`.")
    perception_modality: PerceptionModality
    analysed_at: datetime = Field(description=SYSTEM_TIME)
    config_fingerprint: str
    evidence_fingerprint: str
    frame_count: int
    detection_count: int
    hit_count: int
    incident_count: int
    notification_count: int
    basis_count: int

    @classmethod
    def of(cls, h: AnalysisHeader) -> AnalysisHeaderResponse:
        return cls(analysis_version=h.analysis_version, provenance_recorded=h.provenance_recorded,
                   reader=h.reader, perception_modality=h.perception_modality, analysed_at=h.analysed_at,
                   config_fingerprint=h.config_fingerprint, evidence_fingerprint=h.evidence_fingerprint,
                   frame_count=h.frame_count, detection_count=h.detection_count, hit_count=h.hit_count,
                   incident_count=h.incident_count, notification_count=h.notification_count,
                   basis_count=h.basis_count)


class MissionAnalysisResponse(BaseModel):
    """A mission's stored security analysis with its provenance."""

    mission_id: str
    simulated: bool = Field(description="True for generated demo data (not recorded by a real drone).")
    analysis: AnalysisHeaderResponse
    provenance: ProvenanceResponse
    limitations: list[str] = Field(description=LIMITATIONS)

    @classmethod
    def of(cls, s: MissionEvidenceSummary, header: AnalysisHeader) -> MissionAnalysisResponse:
        return cls(mission_id=s.mission.mission_id, simulated=s.mission.simulated,
                   analysis=AnalysisHeaderResponse.of(header), provenance=ProvenanceResponse.of(s.provenance),
                   limitations=list(s.limitations))


class AnalysisRunResponse(MissionAnalysisResponse):
    outcome: AnalysisOutcome = Field(description="CREATED: analysed now and stored (HTTP 201). UNCHANGED: "
                                                 "already stored with identical settings and evidence; "
                                                 "nothing was written (HTTP 200).")


# ---------------------------------------------------------------- rule hits, basis, notifications
class RuleHitResponse(BaseModel):
    """A stored security-rule hit: which deterministic rule fired on which frame."""

    hit_id: str = Field(description="`<frame_id>-H<ordinal, 2 digits>`.")
    mission_id: str
    frame_id: str
    ordinal: int
    rule_id: int
    rule_name: str
    level: LevelName = Field(description=LEVEL)
    title: str
    reason: str
    recommendation: str
    timestamp: datetime = Field(description=SITE_TIME)
    location: str
    incident_key: str

    @classmethod
    def of(cls, h: RuleHitRecord) -> RuleHitResponse:
        return cls(hit_id=h.hit_id, mission_id=h.mission_id, frame_id=h.frame_id, ordinal=h.ordinal,
                   rule_id=h.rule_id, rule_name=h.rule_name, level=h.level.name, title=h.title,
                   reason=h.reason, recommendation=h.recommendation, timestamp=h.timestamp,
                   location=h.location, incident_key=h.incident_key)


class HitBasisResponse(BaseModel):
    """One fact a rule hit was based on: a detection, the frame's telemetry, or stored history."""

    hit_id: str
    ordinal: int
    kind: BasisKind = Field(description="DETECTION: a detection in the frame. TELEMETRY: the frame's matched "
                                        "telemetry record. HISTORY: earlier sightings of the detection.")
    evidence_id: str = Field(description="The detection ID or telemetry ID this basis item cites.")
    frame_id: str
    detection_ordinal: int | None
    telemetry_id: str | None
    facts: dict[str, FactValue] = Field(description="The values the rule evaluated, as recorded.")

    @classmethod
    def of(cls, b: HitBasisRecord) -> HitBasisResponse:
        return cls(hit_id=b.hit_id, ordinal=b.ordinal, kind=b.kind, evidence_id=b.evidence_id,
                   frame_id=b.frame_id, detection_ordinal=b.detection_ordinal, telemetry_id=b.telemetry_id,
                   facts=dict(b.facts))


class NotificationResponse(BaseModel):
    """A notification the analysis produced for an incident (stored; nothing was sent anywhere)."""

    notification_id: str = Field(description="`<incident_id>-N<ordinal, 2 digits>`.")
    incident_id: str
    mission_id: str
    ordinal: int
    kind: NotificationKind
    level: LevelName = Field(description=f"The incident's level when the notification was produced. {LEVEL}")
    title: str
    reason: str
    recommendation: str
    timestamp: datetime = Field(description=f"Time of the triggering frame. {SITE_TIME}")
    hit_id: str = Field(description="The rule hit that triggered the notification.")
    frame_id: str

    @classmethod
    def of(cls, n: IncidentNotificationRecord) -> NotificationResponse:
        return cls(notification_id=n.notification_id, incident_id=n.incident_id, mission_id=n.mission_id,
                   ordinal=n.ordinal, kind=n.kind, level=n.level.name, title=n.title, reason=n.reason,
                   recommendation=n.recommendation, timestamp=n.timestamp, hit_id=n.hit_id,
                   frame_id=n.frame_id)


# ---------------------------------------------------------------- incidents
class IncidentResponse(BaseModel):
    """A stored mission incident: rule hits grouped by the deterministic correlation engine."""

    incident_id: str = Field(description="`<mission_id>-I<ordinal, 3 digits>`.")
    mission_id: str
    ordinal: int
    incident_key: str
    location: str
    level: LevelName = Field(description=LEVEL)
    title: str
    reason: str
    recommendation: str
    opened_at: datetime = Field(description=SITE_TIME)
    last_seen: datetime = Field(description=SITE_TIME)
    auto_status: IncidentAutoStatus = Field(description="Set by the analysis, not by a person.")
    closed_at: datetime | None = Field(description=f"Time of the first frame after the quiet period. "
                                                   f"{SITE_TIME}")
    rule_ids: list[int]
    evidence_hit_ids: list[str] = Field(description="Every rule hit of the incident, in the order added.")

    @classmethod
    def of(cls, i: MissionIncidentRecord) -> IncidentResponse:
        return cls(incident_id=i.incident_id, mission_id=i.mission_id, ordinal=i.ordinal,
                   incident_key=i.incident_key, location=i.location, level=i.level.name, title=i.title,
                   reason=i.reason, recommendation=i.recommendation, opened_at=i.opened_at,
                   last_seen=i.last_seen, auto_status=i.auto_status, closed_at=i.closed_at,
                   rule_ids=list(i.rule_ids), evidence_hit_ids=list(i.evidence_hit_ids))


class IncidentListItem(IncidentResponse):
    review_status: ReviewStatus = Field(description="Human review status (NEW when never reviewed).")

    @classmethod
    def of_summary(cls, s: IncidentSummary) -> IncidentListItem:
        return cls(**IncidentResponse.of(s.incident).model_dump(), review_status=s.review_status)


class IncidentPage(PageResponse[IncidentListItem]):
    pass


class FleetIncidentPage(PageResponse[IncidentListItem]):
    """Incidents of every stored mission, read in one batched pass."""

    mission_total: int = Field(description="Missions stored.")
    missions_read: int = Field(description="Missions whose incidents were read: all of them unless "
                                           "`missions_truncated`.")
    missions_truncated: bool = Field(description="True when only the most recent missions were read "
                                                 "(a fixed cap); the oldest missions' incidents are then "
                                                 "missing from every page.")


# ---------------------------------------------------------------- review (read-only)
class ReviewNoteResponse(BaseModel):
    author: str
    text: str = Field(description="Operator-written text. Treat it as untrusted text.")
    created_at: datetime = Field(description=SYSTEM_TIME)

    @classmethod
    def of(cls, n: ReviewNote) -> ReviewNoteResponse:
        return cls(author=n.author, text=n.text, created_at=n.created_at)


class AuditEntryResponse(BaseModel):
    audit_id: str = Field(description="`AUD-<row number>`.")
    action: AuditAction
    actor: str
    detail: str
    from_status: ReviewStatus | None
    to_status: ReviewStatus | None
    created_at: datetime = Field(description=SYSTEM_TIME)

    @classmethod
    def of(cls, a: AuditEntry) -> AuditEntryResponse:
        e = a.event
        return cls(audit_id=a.audit_id, action=e.action, actor=e.actor, detail=e.detail,
                   from_status=e.from_status, to_status=e.to_status, created_at=e.created_at)


class ReviewResponse(BaseModel):
    """The human review of an incident: status, assignee, notes and audit trail. Read-only in the API."""

    incident_id: str
    status: ReviewStatus
    assignee: str | None
    version: int = Field(description="Bumped on every review change (0 = never reviewed).")
    updated_at: datetime | None = Field(description=f"{SYSTEM_TIME} Null when never reviewed.")
    notes: list[ReviewNoteResponse]
    audit: list[AuditEntryResponse]

    @classmethod
    def of(cls, v: ReviewView) -> ReviewResponse:
        r = v.review
        return cls(incident_id=r.incident_reference, status=r.status, assignee=r.assignee, version=r.version,
                   updated_at=r.updated_at, notes=[ReviewNoteResponse.of(n) for n in v.notes],
                   audit=[AuditEntryResponse.of(a) for a in v.audit])


# ---------------------------------------------------------------- frames
class TelemetryLinkResponse(BaseModel):
    """The stored frame-to-telemetry correlation result (never guessed)."""

    quality: CorrelationQuality
    telemetry_id: str | None
    time_difference_seconds: float | None = Field(description="Telemetry time minus frame time. Null when "
                                                              "MISSING.")
    location_conflict: bool
    note: str
    tolerance_seconds: float

    @classmethod
    def of(cls, v: TelemetryLinkView) -> TelemetryLinkResponse:
        return cls(quality=v.quality, telemetry_id=v.telemetry_id, time_difference_seconds=v.offset_seconds,
                   location_conflict=v.location_conflict, note=v.note, tolerance_seconds=v.tolerance_seconds)


class DetectionResponse(BaseModel):
    """An object read from the frame's TEXT description by the keyword reader (simulated perception)."""

    detection_id: str = Field(description="`<frame_id>-D<ordinal, 2 digits>`.")
    frame_id: str
    ordinal: int
    object_type: ObjectType
    label: str
    colour: str | None
    activity: str | None
    unidentified: bool

    @classmethod
    def of(cls, d: DetectionEvidence) -> DetectionResponse:
        x = d.detection
        return cls(detection_id=d.detection_id, frame_id=d.frame_id, ordinal=d.ordinal,
                   object_type=x.object_type, label=x.label, colour=x.colour, activity=x.activity,
                   unidentified=x.unidentified)


class AnalysedFrameResponse(BaseModel):
    """What the stored analysis used for this frame."""

    telemetry_quality: CorrelationQuality
    telemetry_id: str | None
    telemetry_offset_seconds: float | None
    location_id: str | None
    battery_pct: float | None
    altitude_m: float | None
    unavailable_rules: list[int] = Field(description="Rules that could not be evaluated for this frame "
                                                     "(their inputs were missing).")

    @classmethod
    def of(cls, a: AnalysedFrame) -> AnalysedFrameResponse:
        return cls(telemetry_quality=a.telemetry_quality, telemetry_id=a.telemetry_id,
                   telemetry_offset_seconds=a.telemetry_offset_seconds, location_id=a.location_id,
                   battery_pct=a.battery_pct, altitude_m=a.altitude_m,
                   unavailable_rules=list(a.unavailable_rules))


class FrameRecordResponse(BaseModel):
    """A stored frame with its telemetry link and, if analysed, what the analysis saw."""

    frame_id: str
    mission_id: str
    frame_number: int
    timestamp: datetime = Field(description=SITE_TIME)
    description: str = Field(description="Text supplied with the frame (simulated perception). Untrusted.")
    source_id: str
    location_id: str | None
    image_reference: str | None
    processing_status: FrameStatus
    metadata: dict[str, MetadataValue]
    telemetry_link: TelemetryLinkResponse | None = Field(description="Null when never correlated.")
    telemetry: list[TelemetryResponse] = Field(description="The linked and analysed telemetry records.")
    analysis: AnalysedFrameResponse | None = Field(description="Null when the mission has no analysis.")
    detections: list[DetectionResponse]
    limitations: list[str] = Field(description=LIMITATIONS)

    @classmethod
    def of(cls, r: FrameRecord) -> FrameRecordResponse:
        f = r.frame
        return cls(frame_id=f.frame_id, mission_id=f.mission_id, frame_number=f.frame_number,
                   timestamp=f.timestamp, description=f.description, source_id=f.source_id,
                   location_id=f.location_id, image_reference=f.image_reference,
                   processing_status=f.processing_status, metadata=dict(f.metadata),
                   telemetry_link=TelemetryLinkResponse.of(r.telemetry_link) if r.telemetry_link else None,
                   telemetry=[TelemetryResponse.from_domain(t) for t in r.telemetry],
                   analysis=AnalysedFrameResponse.of(r.analysed) if r.analysed else None,
                   detections=[DetectionResponse.of(d) for d in r.detections],
                   limitations=list(r.limitations))


class FrameEvidenceResponse(BaseModel):
    """Everything stored about one frame: detections, telemetry link, rule hits, their basis,
    the incidents they belong to and the notifications they triggered."""

    frame: FrameRecordResponse
    hits: list[RuleHitResponse]
    basis: list[HitBasisResponse]
    incident_of_hit: dict[str, str] = Field(description="Rule hit ID -> incident ID.")
    notifications: list[NotificationResponse]
    provenance: ProvenanceResponse
    refs: list[str] = Field(description="Every evidence ID shown in this response.")

    @classmethod
    def of(cls, e: FrameEvidence) -> FrameEvidenceResponse:
        return cls(frame=FrameRecordResponse.of(e.record), hits=[RuleHitResponse.of(h) for h in e.hits],
                   basis=[HitBasisResponse.of(b) for b in e.basis], incident_of_hit=dict(e.incident_of_hit),
                   notifications=[NotificationResponse.of(n) for n in e.notifications],
                   provenance=ProvenanceResponse.of(e.provenance), refs=list(e.refs))


# ---------------------------------------------------------------- incident dossier
class IncidentDossierResponse(BaseModel):
    """An incident with all its stored evidence, review and provenance."""

    incident: IncidentResponse
    mission: MissionResponse
    analysis: AnalysisHeaderResponse
    provenance: ProvenanceResponse
    hits: list[RuleHitResponse]
    basis: list[HitBasisResponse]
    frames: list[FrameRecordResponse]
    notifications: list[NotificationResponse]
    review: ReviewResponse
    allowed_ids: list[str] = Field(description="Exactly the evidence IDs that appear in this dossier. A "
                                               "claim about the incident may cite only these IDs.")
    fingerprint: str = Field(description="SHA-256 of the dossier content as built by the evidence service. "
                                         "Identical stored evidence gives an identical fingerprint.")
    truncated: bool = Field(description="True when only the first `max_frames` evidence frames are included.")
    limitations: list[str] = Field(description=LIMITATIONS)

    @classmethod
    def of(cls, d: IncidentDossier) -> IncidentDossierResponse:
        return cls(incident=IncidentResponse.of(d.incident), mission=MissionResponse.from_domain(d.mission),
                   analysis=AnalysisHeaderResponse.of(d.analysis),
                   provenance=ProvenanceResponse.of(d.provenance),
                   hits=[RuleHitResponse.of(h) for h in d.hits],
                   basis=[HitBasisResponse.of(b) for b in d.basis],
                   frames=[FrameRecordResponse.of(f) for f in d.frames],
                   notifications=[NotificationResponse.of(n) for n in d.notifications],
                   review=ReviewResponse.of(d.review), allowed_ids=list(d.allowed_ids),
                   fingerprint=d.fingerprint, truncated=d.truncated, limitations=list(d.limitations))


# ---------------------------------------------------------------- events
class EventResponse(BaseModel):
    """One entry of the derived mission timeline. Built from stored records on every request;
    the timeline itself is never stored."""

    event_id: str
    kind: EventKind
    occurred_at: datetime | None = Field(description=f"{SITE_TIME} Null only for REVIEW_ACTION, which has "
                                                     "only a system time.")
    recorded_at: datetime | None = Field(description=f"{SYSTEM_TIME} Null when the record has none.")
    sequence: int
    mission_id: str
    subject_id: str = Field(description="The evidence ID the event is about.")
    refs: list[str] = Field(description="Evidence IDs the event is derived from (includes `subject_id`).")
    summary: str
    provenance: ProvenanceResponse | None

    @classmethod
    def of(cls, e: EvidenceEvent) -> EventResponse:
        return cls(event_id=e.event_id, kind=e.kind, occurred_at=e.occurred_at, recorded_at=e.recorded_at,
                   sequence=e.sequence, mission_id=e.mission_id, subject_id=e.subject_id, refs=list(e.refs),
                   summary=e.summary,
                   provenance=ProvenanceResponse.of(e.provenance) if e.provenance else None)


class EventPage(PageResponse[EventResponse]):
    pass


# ---------------------------------------------------------------- resolver
class EvidenceItemResponse(BaseModel):
    """The stored record one evidence ID names, with the IDs it links to."""

    evidence_id: str
    kind: EvidenceKind
    scope: EvidenceScope = Field(description="Always PERSISTED: session IDs (OBS-n, INC-n) are not resolved.")
    mission_id: str | None
    record: dict[str, Any] = Field(description="The stored record as JSON. Its shape depends on `kind`.")
    refs: list[str] = Field(description="Parent and linked evidence IDs.")
    provenance: ProvenanceResponse | None = Field(description="Null for audit entries: a person's review "
                                                              "action is not derived evidence.")

    @classmethod
    def of(cls, i: EvidenceItem) -> EvidenceItemResponse:
        return cls(evidence_id=i.evidence_id, kind=i.kind, scope=i.scope, mission_id=i.mission_id,
                   record=dict(i.record), refs=list(i.refs),
                   provenance=ProvenanceResponse.of(i.provenance) if i.provenance else None)


# ---------------------------------------------------------------- registry
PersistedKindName = Literal["MISSION", "FRAME", "TELEMETRY", "DETECTION", "RULE_HIT", "INCIDENT",
                            "NOTIFICATION", "AUDIT"]


class EvidenceEntryResponse(BaseModel):
    """One stored record in the evidence registry. Resolve `evidence_id` for the full record."""

    evidence_id: str
    kind: EvidenceKind
    scope: EvidenceScope = Field(description="Always PERSISTED: session IDs (OBS-n, INC-n) are never listed.")
    mission_id: str | None
    frame_id: str | None = Field(description="The frame the record is (FRAME) or belongs to (DETECTION, "
                                             "RULE_HIT, NOTIFICATION). Null otherwise.")
    incident_id: str | None = Field(
        description="The incident the record is (INCIDENT), belongs to (RULE_HIT, NOTIFICATION) or reviews "
                    "(AUDIT). Null otherwise; a rule hit merged into no incident has none.")
    occurred_at: datetime | None = Field(description=f"{SITE_TIME} Null only for AUDIT (system time only).")
    recorded_at: datetime | None = Field(
        description=f"{SYSTEM_TIME} When the record was stored: creation for missions, frames and telemetry; "
                    "the analysis time for detections, rule hits, incidents and notifications; the action "
                    "time for review actions. Not a chain-of-custody event: AEGIS stores none.")
    location: str | None
    level: LevelName | None = Field(description=f"Rule hits, incidents and notifications only. {LEVEL}")
    summary: str = Field(description="The record's own stored text (description, title, name, label or "
                                     "review action), or a plain description of a telemetry record.")
    source: DataSource | None
    analysis_version: int | None = Field(description="The mission's stored analysis; null if never analysed.")
    analysed_at: datetime | None = Field(description=f"{SYSTEM_TIME} When that analysis was stored.")
    fingerprint_scope: FingerprintScope = Field(
        description="Which stored fingerprint covers the record. ANALYSIS_INPUT: the mission analysis's "
                    "evidence fingerprint covers records of this kind (mission, frames with correlation, all "
                    "telemetry). ANALYSIS_OUTPUT: produced by that analysis; its inputs and settings are "
                    "fingerprinted, the record itself is not. NOT_COVERED: no stored fingerprint covers it. "
                    "A recorded fingerprint is NOT a verification: no endpoint re-computes or compares it.")

    @classmethod
    def of(cls, e: EvidenceEntry) -> EvidenceEntryResponse:
        return cls(evidence_id=e.evidence_id, kind=e.kind, scope=EvidenceScope.PERSISTED,
                   mission_id=e.mission_id, frame_id=e.frame_id, incident_id=e.incident_id,
                   occurred_at=e.occurred_at,
                   recorded_at=e.recorded_at, location=e.location,
                   level=e.level,
                   summary=e.summary, source=e.source, analysis_version=e.analysis_version,
                   analysed_at=e.analysed_at, fingerprint_scope=e.fingerprint_scope)


class EvidencePage(PageResponse[EvidenceEntryResponse]):
    pass
