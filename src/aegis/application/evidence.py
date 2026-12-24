"""The evidence read side (Phase 1): one service that every interface uses.

The API (now), the dashboard (later, with separate approval) and agent tools
(Phase 3) all read evidence through ``EvidenceService``. It is read-only: stored
evidence is written only by ``MissionAnalysis`` (derived records) and
``IncidentReviewService`` (human review state).

Everything returned carries the IDs it was built from:
- ``resolve`` turns any evidence ID into its record. An ID with more than one
  stored reading raises ``AmbiguousEvidenceIdError``; it is never guessed.
- ``incident_dossier`` assembles an incident with its hits, their basis, frames,
  telemetry, detections, notifications and review. Its ``allowed_ids`` are exactly
  the IDs that appear in it, and its ``fingerprint`` changes if and only if its
  content does, so a later explanation can be checked against both.
- ``events`` is the derived mission timeline (never stored).

Missing information is stated in ``limitations``, never filled in.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Iterator
from typing import Any

from pydantic import BaseModel, ConfigDict

from aegis.application.ports import (
    CorrelationRepository,
    EvidenceRepository,
    IncidentReviewRepository,
    MissionRepository,
    TelemetryRepository,
    VideoFrameRepository,
)
from aegis.core.exceptions import (
    AmbiguousEvidenceIdError,
    EvidenceNotFoundError,
    MissionNotFoundError,
    SessionScopedEvidenceError,
)
from aegis.core.pagination import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, Page
from aegis.domain.evidence import (
    AuditEntry,
    DataSource,
    EventQuery,
    EvidenceEntry,
    EvidenceEvent,
    EvidenceKind,
    EvidenceQuery,
    EvidenceRef,
    EvidenceScope,
    PerceptionModality,
    Provenance,
    candidate_refs,
    detection_id_for,
)
from aegis.domain.incidents.records import (
    AnalysedFrame,
    AnalysisHeader,
    HitBasisRecord,
    IncidentAutoStatus,
    IncidentNotificationRecord,
    MissionIncidentRecord,
    RuleHitRecord,
)
from aegis.domain.incidents.review import IncidentReview, ReviewNote, ReviewStatus
from aegis.domain.observations import Detection
from aegis.domain.security_rules.entities import Level
from aegis.domain.telemetry import CorrelationQuality, FrameTelemetryLink, TelemetryRecord
from aegis.domain.video import VideoFrame, VideoMission

ANALYSIS_PRODUCER = "mission-analysis"
INGESTION_PRODUCER = "video-ingestion"
DEFAULT_DOSSIER_FRAMES = 50
MAX_FLEET_MISSIONS = 5000
MAX_DOSSIER_FRAMES = 200

SIMULATED_PERCEPTION_NOTE = ("Detections were read from the frames' TEXT descriptions by the keyword "
                             "reader (simulated perception). No image was analysed.")
SITE_TIME_NOTE = "Event times are site-local as recorded; the site time zone is not stored."
V1_NOTE = ("Analysis version 1: notifications and rule basis were not recorded for this analysis. "
           "It is served unchanged and is not re-analysed.")
NOT_ANALYSED_NOTE = "The mission has not been analysed: no detections, rule hits or incidents exist yet."
SIMULATED_SOURCE_NOTE = "The mission's frames and telemetry are simulated demo data."


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


# ---------------------------------------------------------------- read models
class TelemetryLinkView(_Frozen):
    """The stored frame -> telemetry correlation result (never guessed)."""

    quality: CorrelationQuality
    telemetry_id: str | None
    offset_seconds: float | None
    location_conflict: bool
    note: str
    tolerance_seconds: float

    @classmethod
    def of(cls, link: FrameTelemetryLink) -> TelemetryLinkView:
        c = link.correlation
        return cls(quality=c.quality, telemetry_id=c.telemetry_id, offset_seconds=c.offset_seconds,
                   location_conflict=c.location_conflict, note=c.note,
                   tolerance_seconds=link.tolerance_seconds)


class DetectionEvidence(_Frozen):
    detection_id: str
    frame_id: str
    ordinal: int
    detection: Detection


class FrameRecord(_Frozen):
    """A stored frame with its telemetry link and, if analysed, what the analysis saw."""

    frame: VideoFrame
    telemetry_link: TelemetryLinkView | None       # None: never correlated
    telemetry: tuple[TelemetryRecord, ...]         # the linked (and analysed) telemetry records
    analysed: AnalysedFrame | None                 # None: the mission has no analysis
    detections: tuple[DetectionEvidence, ...]
    limitations: tuple[str, ...]


class FrameEvidence(_Frozen):
    record: FrameRecord
    hits: tuple[RuleHitRecord, ...]
    basis: tuple[HitBasisRecord, ...]
    incident_of_hit: dict[str, str]
    notifications: tuple[IncidentNotificationRecord, ...]
    provenance: Provenance
    refs: tuple[str, ...]                          # every evidence ID shown above


class ReviewView(_Frozen):
    """The human review of an incident. Read-only here; written only by IncidentReviewService."""

    review: IncidentReview
    notes: tuple[ReviewNote, ...]
    audit: tuple[AuditEntry, ...]


class IncidentSummary(_Frozen):
    incident: MissionIncidentRecord
    review_status: ReviewStatus


class MissionEvidenceSummary(_Frozen):
    mission: VideoMission
    analysis: AnalysisHeader | None
    provenance: Provenance
    limitations: tuple[str, ...]


class MissionIncidents(_Frozen):
    """One mission with its analysis header, provenance and every incident with its review status."""

    mission: VideoMission
    analysis: AnalysisHeader | None
    provenance: Provenance
    limitations: tuple[str, ...]
    incidents: tuple[IncidentSummary, ...]


class FleetIncidents(_Frozen):
    """Every stored mission with its incidents, read in a bounded number of statements."""

    missions: tuple[MissionIncidents, ...]
    mission_total: int                    # missions stored; more than len(missions) only if capped
    truncated: bool


class IncidentDossier(_Frozen):
    incident: MissionIncidentRecord
    mission: VideoMission
    analysis: AnalysisHeader
    provenance: Provenance
    hits: tuple[RuleHitRecord, ...]
    basis: tuple[HitBasisRecord, ...]
    frames: tuple[FrameRecord, ...]
    notifications: tuple[IncidentNotificationRecord, ...]
    review: ReviewView
    allowed_ids: tuple[str, ...]          # exactly the evidence IDs that appear in this dossier
    fingerprint: str                      # SHA-256 of the canonical content (everything but this field)
    truncated: bool
    limitations: tuple[str, ...]


class EvidenceItem(_Frozen):
    """One resolved evidence ID: the record and the IDs it is linked to."""

    evidence_id: str
    kind: EvidenceKind
    scope: EvidenceScope
    mission_id: str | None
    record: dict[str, Any]                # the stored record as JSON-ready data
    refs: tuple[str, ...]                 # parent and linked evidence IDs
    provenance: Provenance | None


# ---------------------------------------------------------------- helpers
def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _unique(ids: Iterable[str | None]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(i for i in ids if i))


def _detections(analysed: AnalysedFrame | None) -> tuple[DetectionEvidence, ...]:
    if analysed is None:
        return ()
    frame_id = analysed.frame_id
    return tuple(DetectionEvidence(detection_id=detection_id_for(frame_id, n), frame_id=frame_id,
                                   ordinal=n, detection=d)
                 for n, d in enumerate(analysed.detections, start=1))


def _frame_ids(record: FrameRecord) -> Iterator[str | None]:
    yield record.frame.frame_id
    if record.telemetry_link is not None:
        yield record.telemetry_link.telemetry_id
    yield from (t.telemetry_id for t in record.telemetry)
    if record.analysed is not None:
        yield record.analysed.telemetry_id
    yield from (d.detection_id for d in record.detections)


def _basis_ids(items: Iterable[HitBasisRecord]) -> Iterator[str]:
    return (b.evidence_id for b in items)


class EvidenceService:
    def __init__(self, missions: MissionRepository, frames: VideoFrameRepository,
                 telemetry: TelemetryRepository, correlations: CorrelationRepository,
                 evidence: EvidenceRepository, reviews: IncidentReviewRepository) -> None:
        self._missions = missions
        self._frames = frames
        self._telemetry = telemetry
        self._correlations = correlations
        self._evidence = evidence
        self._reviews = reviews

    # ------------------------------------------------------------------ provenance
    def _mission(self, mission_id: str) -> VideoMission:
        mission = self._missions.get(mission_id)
        if mission is None:
            raise MissionNotFoundError(mission_id)
        return mission

    @staticmethod
    def _provenance(mission: VideoMission, header: AnalysisHeader | None) -> Provenance:
        source = DataSource.SIMULATED if mission.simulated else DataSource.RECORDED
        if header is None:
            return Provenance(source=source, producer=INGESTION_PRODUCER)
        return Provenance(source=source, perception_modality=PerceptionModality(header.perception_modality),
                          perception_method=header.reader, producer=ANALYSIS_PRODUCER,
                          analysis_version=header.analysis_version,
                          config_fingerprint=header.config_fingerprint,
                          evidence_fingerprint=header.evidence_fingerprint)

    @staticmethod
    def _limitations(mission: VideoMission, header: AnalysisHeader | None) -> list[str]:
        notes: list[str] = []
        if mission.simulated:
            notes.append(SIMULATED_SOURCE_NOTE)
        if header is None:
            notes.append(NOT_ANALYSED_NOTE)
            return notes
        if header.perception_modality is PerceptionModality.TEXT_DESCRIPTION:
            notes.append(SIMULATED_PERCEPTION_NOTE)
        if not header.provenance_recorded:
            notes.append(V1_NOTE)
        notes.append(SITE_TIME_NOTE)
        return notes

    # ------------------------------------------------------------------ mission level
    def mission_evidence(self, mission_id: str) -> MissionEvidenceSummary:
        mission = self._mission(mission_id)
        header = self._evidence.analysis_header(mission_id)
        return MissionEvidenceSummary(mission=mission, analysis=header,
                                      provenance=self._provenance(mission, header),
                                      limitations=tuple(self._limitations(mission, header)))

    def list_incidents(self, mission_id: str, *, min_level: Level | None = None,
                       auto_status: IncidentAutoStatus | None = None, limit: int = DEFAULT_PAGE_SIZE,
                       offset: int = 0) -> Page[IncidentSummary]:
        self._mission(mission_id)
        page = self._evidence.incidents(mission_id, min_level=min_level, auto_status=auto_status,
                                        limit=limit, offset=offset)
        items = []
        for incident in page.items:
            review = self._reviews.get(incident.incident_id)
            items.append(IncidentSummary(incident=incident,
                                         review_status=review.status if review else ReviewStatus.NEW))
        return Page(tuple(items), page.total, page.limit, page.offset)

    def fleet_incidents(self, max_missions: int = MAX_FLEET_MISSIONS, *,
                        allowed: frozenset[str] | None = None) -> FleetIncidents:
        """Every stored mission with its analysis header and incidents (each with its review status).

        Batched: the missions (two statements per 1,000), then the incidents, their evidence hit
        IDs, the reviews and the analysis headers of all of them at once (one or two statements
        each per 500 IDs). The per-mission path (``list_incidents``) costs two statements per
        mission plus one per incident, which on a remote database is one request each.
        """
        if max_missions < 1:
            raise ValueError("max_missions must be at least 1")
        missions: list[VideoMission] = []
        total = 0
        while len(missions) < max_missions:
            size = min(MAX_PAGE_SIZE, max_missions - len(missions))
            page = (self._missions.list_page(size, len(missions)) if allowed is None
                    else self._missions.list_page(size, len(missions), allowed=allowed))
            missions.extend(page.items)
            total = page.total
            if not page.has_more or not page.items:
                break
        ids = [m.mission_id for m in missions]
        incidents = self._evidence.incidents_for_missions(ids) if ids else {}
        refs = [i.incident_id for items in incidents.values() for i in items]
        reviews = self._reviews.get_many(refs) if refs else {}
        headers = self._evidence.analysis_headers(ids) if ids else {}
        rows = []
        for mission in missions:
            header = headers.get(mission.mission_id)
            summaries = tuple(
                IncidentSummary(incident=i, review_status=r.status if (r := reviews.get(i.incident_id))
                                else ReviewStatus.NEW)
                for i in incidents.get(mission.mission_id, ()))
            rows.append(MissionIncidents(mission=mission, analysis=header,
                                         provenance=self._provenance(mission, header),
                                         limitations=tuple(self._limitations(mission, header)),
                                         incidents=summaries))
        return FleetIncidents(missions=tuple(rows), mission_total=total, truncated=len(missions) < total)

    def events(self, mission_id: str, query: EventQuery | None = None, *, limit: int = DEFAULT_PAGE_SIZE,
               offset: int = 0) -> Page[EvidenceEvent]:
        self._mission(mission_id)
        return self._evidence.events(mission_id, query or EventQuery(), limit=limit, offset=offset)

    # ------------------------------------------------------------------ the evidence registry
    def list_evidence(self, query: EvidenceQuery | None = None, *, limit: int = DEFAULT_PAGE_SIZE,
                      offset: int = 0) -> Page[EvidenceEntry]:
        """Stored evidence of every persisted kind, filtered and paged by the repository.

        MissionNotFoundError when the query names a mission that is not stored (an empty page
        would hide a wrong ID). Read-only.
        """
        query = query or EvidenceQuery()
        if query.mission_id is not None:
            self._mission(query.mission_id)
        return self._evidence.entries(query, limit=limit, offset=offset)

    # ------------------------------------------------------------------ frames
    def _frame_records(self, frame_ids: list[str]) -> list[FrameRecord]:
        analysed = self._evidence.analysed_frames(frame_ids)
        links = self._correlations.for_frames(frame_ids)
        wanted = _unique([*(link.correlation.telemetry_id for link in links.values()),
                          *(a.telemetry_id for a in analysed.values())])
        telemetry = self._telemetry.get_many(list(wanted)) if wanted else {}
        records = []
        for frame_id in frame_ids:
            frame = self._frames.get(frame_id)
            if frame is None:
                raise EvidenceNotFoundError(f"Frame {frame_id} does not exist.")
            link = links.get(frame_id)
            seen = analysed.get(frame_id)
            limitations = list(seen.limitations if seen else ())
            tel_ids = _unique([link.correlation.telemetry_id if link else None,
                               seen.telemetry_id if seen else None])
            if link is None:
                limitations.append("The frame has not been correlated with telemetry.")
            if seen is not None and link is not None and link.correlation.telemetry_id != seen.telemetry_id:
                limitations.append("The frame's telemetry link changed after the analysis; the analysis used "
                                   f"{seen.telemetry_id or 'no telemetry'}.")
            view = TelemetryLinkView.of(link) if link else None
            records.append(FrameRecord(frame=frame, telemetry_link=view,
                                       telemetry=tuple(telemetry[t] for t in tel_ids if t in telemetry),
                                       analysed=seen, detections=_detections(seen),
                                       limitations=tuple(limitations)))
        return records

    def frame_evidence(self, frame_id: str) -> FrameEvidence:
        frame = self._frames.get(frame_id)
        if frame is None:
            raise EvidenceNotFoundError(f"Frame {frame_id} does not exist.")
        mission = self._mission(frame.mission_id)
        header = self._evidence.analysis_header(mission.mission_id)
        (record,) = self._frame_records([frame_id])
        hits = self._evidence.hits(frame_id=frame_id, limit=MAX_PAGE_SIZE).items
        hit_ids = [h.hit_id for h in hits]
        basis = tuple(b for items in self._evidence.hit_basis(hit_ids).values() for b in items)
        incident_of = {h: i for h in hit_ids if (i := self._evidence.incident_of_hit(h)) is not None}
        notes = tuple(self._evidence.notifications(hit_ids=hit_ids)) if hit_ids else ()
        refs = _unique([mission.mission_id, *_frame_ids(record), *hit_ids, *_basis_ids(basis),
                        *incident_of.values(), *(n.notification_id for n in notes)])
        return FrameEvidence(record=record, hits=hits, basis=basis, incident_of_hit=incident_of,
                             notifications=notes, provenance=self._provenance(mission, header), refs=refs)

    # ------------------------------------------------------------------ incident dossier
    def incident_dossier(self, incident_id: str, max_frames: int = DEFAULT_DOSSIER_FRAMES) -> IncidentDossier:
        if not 1 <= max_frames <= MAX_DOSSIER_FRAMES:
            raise ValueError(f"max_frames must be between 1 and {MAX_DOSSIER_FRAMES}")
        incident = self._evidence.incident(incident_id)
        if incident is None:
            raise EvidenceNotFoundError(f"Incident {incident_id} does not exist.")
        mission = self._mission(incident.mission_id)
        header = self._evidence.analysis_header(mission.mission_id)
        if header is None:                                   # pragma: no cover - FK guarantees it
            raise EvidenceNotFoundError(f"Incident {incident_id} has no stored analysis.")
        all_hits = self._incident_hits(incident_id)
        frame_order = list(dict.fromkeys(h.frame_id for h in all_hits))
        shown_frames = frame_order[:max_frames]
        truncated = len(shown_frames) < len(frame_order)
        shown = set(shown_frames)
        hits = tuple(h for h in all_hits if h.frame_id in shown)
        hit_ids = {h.hit_id for h in hits}
        basis_by_hit = self._evidence.hit_basis([h.hit_id for h in hits])
        basis = tuple(b for h in hits for b in basis_by_hit.get(h.hit_id, ()))
        notifications = tuple(n for n in self._evidence.notifications(incident_id=incident_id)
                              if n.hit_id in hit_ids)
        frames = tuple(self._frame_records(shown_frames))
        review = self._review(incident_id)
        limitations = self._limitations(mission, header)
        if truncated:
            limitations.append(f"Only the first {len(shown_frames)} of {len(frame_order)} evidence frames "
                               f"are included ({len(hits)} of {len(all_hits)} rule hits).")
        # The incident record lists ALL its evidence hits, so those IDs are shown even when a
        # truncated dossier leaves out their records.
        allowed = _unique([mission.mission_id, incident_id, *incident.evidence_hit_ids,
                           *(h.hit_id for h in hits), *_basis_ids(basis),
                           *(i for f in frames for i in _frame_ids(f)),
                           *(n.notification_id for n in notifications), *(a.audit_id for a in review.audit)])
        content: dict[str, Any] = {
            "incident": incident, "mission": mission, "analysis": header,
            "provenance": self._provenance(mission, header), "hits": hits, "basis": basis, "frames": frames,
            "notifications": notifications, "review": review, "allowed_ids": allowed, "truncated": truncated,
            "limitations": tuple(limitations)}
        unsigned = IncidentDossier.model_validate(content | {"fingerprint": "0" * 64})
        payload = unsigned.model_dump(mode="json", exclude={"fingerprint"})
        fingerprint = hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()
        return unsigned.model_copy(update={"fingerprint": fingerprint})

    def incident_mission(self, incident_id: str) -> str | None:
        incident = self._evidence.incident(incident_id)
        return incident.mission_id if incident else None

    def incident_review(self, incident_id: str) -> ReviewView:
        """The human review of a stored incident: status, notes and audit trail (read-only)."""
        if self._evidence.incident(incident_id) is None:
            raise EvidenceNotFoundError(f"Incident {incident_id} does not exist.")
        return self._review(incident_id)

    def _review(self, incident_id: str) -> ReviewView:
        current = self._reviews.get(incident_id) or IncidentReview(incident_reference=incident_id)
        return ReviewView(review=current, notes=tuple(self._reviews.notes(incident_id)),
                          audit=tuple(self._evidence.audit_entries(incident_id)))

    def _incident_hits(self, incident_id: str) -> tuple[RuleHitRecord, ...]:
        hits: list[RuleHitRecord] = []
        offset = 0
        while True:
            page = self._evidence.hits(incident_id=incident_id, limit=MAX_PAGE_SIZE, offset=offset)
            hits.extend(page.items)
            if not page.has_more:
                return tuple(hits)
            offset += len(page.items)

    # ------------------------------------------------------------------ resolver
    def resolve(self, evidence_id: str) -> EvidenceItem:
        """The record an evidence ID names. Never a guess.

        EvidenceNotFoundError: no reading of the ID is stored (or it is not an evidence ID).
        AmbiguousEvidenceIdError: more than one stored reading (or a stored one and a session one).
        SessionScopedEvidenceError: the ID can only be a dashboard-session record.
        """
        refs = candidate_refs(evidence_id)
        persisted = [r for r in refs if r.scope is EvidenceScope.PERSISTED]
        session = [r for r in refs if r.scope is EvidenceScope.SESSION]
        stored = [r for r in persisted if self._evidence.exists(r.kind, evidence_id)]
        if len(stored) + (1 if stored and session else 0) > 1:
            candidates = tuple((r.kind.value, self._evidence.mission_of(r.kind, evidence_id)) for r in stored)
            candidates += tuple((r.kind.value, None) for r in session)
            raise AmbiguousEvidenceIdError(
                f"Evidence ID {evidence_id} names more than one record "
                f"({', '.join(k for k, _ in candidates)}); it is not resolved by guessing.", candidates)
        if stored:
            return self._item(stored[0])
        if session:
            raise SessionScopedEvidenceError(
                f"{evidence_id} is a dashboard-session reference ({session[0].kind.value}). It exists only "
                "in the browser session that produced it and is not persisted evidence.")
        raise EvidenceNotFoundError(f"No stored evidence has the ID {evidence_id}.")

    def _item(self, ref: EvidenceRef) -> EvidenceItem:
        eid, kind = ref.evidence_id, ref.kind
        mission_id = self._evidence.mission_of(kind, eid)
        mission = self._missions.get(mission_id) if mission_id else None
        header = self._evidence.analysis_header(mission_id) if mission_id else None
        provenance = self._provenance(mission, header) if mission else None
        record: BaseModel | None
        links: list[str | None] = [mission_id]
        if kind is EvidenceKind.MISSION:
            record = mission
            links = []
        elif kind is EvidenceKind.FRAME:
            (record,) = self._frame_records([eid])
            links += list(_frame_ids(record))
        elif kind is EvidenceKind.TELEMETRY:
            record = self._telemetry.get_many([eid]).get(eid)
        elif kind is EvidenceKind.DETECTION:
            assert ref.parent_id is not None and ref.ordinal is not None   # guaranteed by the grammar
            analysed = self._evidence.analysed_frames([ref.parent_id]).get(ref.parent_id)
            record = _detections(analysed)[ref.ordinal - 1]
            links.append(ref.parent_id)
        elif kind is EvidenceKind.RULE_HIT:
            hit = self._evidence.hit(eid)
            record = hit
            basis = self._evidence.hit_basis([eid]).get(eid, ())
            links += [hit.frame_id if hit else None, self._evidence.incident_of_hit(eid), *_basis_ids(basis)]
        elif kind is EvidenceKind.INCIDENT:
            incident = self._evidence.incident(eid)
            record = incident
            links += list(incident.evidence_hit_ids) if incident else []
        elif kind is EvidenceKind.NOTIFICATION:
            note = self._evidence.notification(eid)
            record = note
            links += [note.incident_id, note.hit_id, note.frame_id] if note else []
        else:                                                # AUDIT
            entry = self._evidence.audit_entry(eid)
            record = entry
            # a mission incident's audit row links to that incident; a session key is not evidence
            links += [entry.event.incident_reference] if entry and mission_id else []
            provenance = None                                # a person's action, not derived evidence
        if record is None:                                   # pragma: no cover - existence was checked
            raise EvidenceNotFoundError(f"No stored evidence has the ID {eid}.")
        return EvidenceItem(evidence_id=eid, kind=kind, scope=EvidenceScope.PERSISTED, mission_id=mission_id,
                            record=record.model_dump(mode="json"), refs=_unique(i for i in links if i != eid),
                            provenance=provenance)
