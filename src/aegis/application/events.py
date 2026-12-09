"""Event queries: every processed observation as a searchable event with its evidence.

An event is one processed observation (evidence ID ``OBS-<n>``, the memory frame id)
together with what the pipeline made of it: detections, rule hits, notifications and
the incidents that cite it as evidence. Everything is read from the pipeline's
recorded results; nothing is recomputed or inferred.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from aegis.application.analytics import frame_severity
from aegis.application.ingestion import FrameResult, SecurityPipeline
from aegis.domain.incidents.entities import Incident, Notification
from aegis.domain.observations import Detection
from aegis.domain.security_rules.entities import Level, RuleHit


def observation_id(frame_id: int | None) -> str:
    return f"OBS-{frame_id}" if frame_id is not None else "OBS-?"


class EventKind(StrEnum):
    QUIET = "Quiet"                         # nothing detected
    DETECTION = "Detection"                 # something detected, no rule fired
    RULE_HIT = "Rule hit"                   # at least one rule fired
    NOTIFICATION = "Notification"           # the owner was notified


@dataclass(frozen=True)
class EventFilter:
    text: str | None = None                 # substring of the observation text (case-insensitive)
    location: str | None = None
    object_type: str | None = None
    label: str | None = None
    level: Level | None = None              # highest rule level raised by the observation
    kinds: frozenset[EventKind] | None = None
    has_detections: bool = False            # only observations where something was detected
    start: datetime | None = None
    end: datetime | None = None


@dataclass(frozen=True)
class EventRecord:
    frame_id: int
    timestamp: datetime
    location: str
    raw_text: str
    detections: tuple[Detection, ...]
    level: Level | None
    rule_hits: int
    notifications: int
    incident_ids: tuple[int, ...]
    kind: EventKind
    battery_pct: int | float | None     # as ParsedObservation; always set for typed observations
    altitude_m: float | None

    @property
    def observation_id(self) -> str:
        return observation_id(self.frame_id)


@dataclass(frozen=True)
class EventDetail:
    record: EventRecord
    hits: tuple[RuleHit, ...]
    notifications: tuple[Notification, ...]
    incidents: tuple[Incident, ...]


def _kind(f: FrameResult) -> EventKind:
    if f.notifications:
        return EventKind.NOTIFICATION
    if f.hits:
        return EventKind.RULE_HIT
    if f.parsed.detections:
        return EventKind.DETECTION
    return EventKind.QUIET


def _incidents_citing(pipeline: SecurityPipeline, frame_id: int) -> list[Incident]:
    return [i for i in pipeline.incidents.incidents if frame_id in i.evidence_frame_ids]


def _record(pipeline: SecurityPipeline, f: FrameResult) -> EventRecord:
    p, fid = f.parsed, f.frame_id if f.frame_id is not None else -1
    return EventRecord(
        frame_id=fid, timestamp=p.timestamp, location=p.location, raw_text=p.raw_text,
        detections=tuple(p.detections), level=frame_severity(f), rule_hits=len(f.hits),
        notifications=len(f.notifications),
        incident_ids=tuple(i.id for i in _incidents_citing(pipeline, fid)),
        kind=_kind(f), battery_pct=p.battery_pct, altitude_m=p.altitude_m)


def _matches(r: EventRecord, flt: EventFilter) -> bool:
    if flt.start and r.timestamp < flt.start:
        return False
    if flt.end and r.timestamp > flt.end:
        return False
    if flt.location and r.location != flt.location:
        return False
    if flt.level is not None and r.level != flt.level:
        return False
    if flt.kinds is not None and r.kind not in flt.kinds:
        return False
    if flt.has_detections and not r.detections:
        return False
    if flt.object_type and not any(d.object_type == flt.object_type for d in r.detections):
        return False
    if flt.label and not any(flt.label.lower() in d.label for d in r.detections):
        return False
    return not (flt.text and flt.text.strip().lower() not in r.raw_text.lower())


def search_events(pipeline: SecurityPipeline, flt: EventFilter | None = None) -> list[EventRecord]:
    """Processed observations matching every given filter, newest first."""
    if flt is not None and flt.start and flt.end and flt.end < flt.start:
        raise ValueError("the end of the time range is before its start")
    flt = flt or EventFilter()
    records = [_record(pipeline, f) for f in pipeline.frames if f.frame_id is not None]
    return sorted((r for r in records if _matches(r, flt)), key=lambda r: r.timestamp, reverse=True)


def event_detail(pipeline: SecurityPipeline, frame_id: int) -> EventDetail | None:
    f = pipeline.frame(frame_id)
    if f is None:
        return None
    return EventDetail(_record(pipeline, f), tuple(f.hits), tuple(f.notifications),
                       tuple(_incidents_citing(pipeline, frame_id)))
