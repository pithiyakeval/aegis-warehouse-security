"""The unified evidence vocabulary (Phase 1): what can be cited, how its ID is
written, where it came from, and how evidence becomes a timeline.

Evidence is any stored or derived record that can be cited by ID. Every persisted
ID is derived from data (never generated), so the same evidence always gets the
same ID:

    mission        <mission_id>                     (IDENTIFIER_PATTERN)
    frame          <mission_id>-F<6+ digits>        stored (v2)
    telemetry      <mission_id>-T<6+ digits>        stored (v2)
    detection      <frame_id>-D<2+ digits>          derived from (frame, ordinal) (v4)
    rule hit       <frame_id>-H<2+ digits>          stored (v4)
    incident       <mission_id>-I<3+ digits>        stored (v4)
    notification   <incident_id>-N<2+ digits>       stored (v5)
    audit entry    AUD-<n>                          derived from the audit row (v3)
    OBS-<n>, INC-<n>                                SESSION-scoped (the scripted-day replay
                                                    held in one browser session); never
                                                    persisted evidence

Parsing never guesses. A mission ID may itself contain text that looks like a
suffix (``AB-F000001`` is a valid mission ID), so ``candidate_refs`` returns EVERY
syntactically valid reading of an ID; whoever resolves it checks which candidates
exist and reports an ambiguity instead of picking one. ``reserved_mission_id_reason``
keeps NEW mission IDs from adding to that ambiguity (existing IDs stay valid).

Timestamps: ``occurred_at`` is the naive SITE-LOCAL event time exactly as stored;
``recorded_at`` is a system time in UTC. They are never converted into each other,
because the site timezone is not recorded. Events without a site-local time
(operator review actions, which only have a UTC system time) are therefore
ordered after the site-local events, by their system time.

Perception provenance: today every detection is read from a TEXT description by a
keyword reader. That is simulated perception and is labelled as such in data; it
is never presented as visual (image) perception.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from aegis.domain.incidents.review import AuditEvent
from aegis.domain.values import IDENTIFIER_PATTERN

_MISSION = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}"


class EvidenceKind(StrEnum):
    MISSION = "MISSION"
    FRAME = "FRAME"
    TELEMETRY = "TELEMETRY"
    DETECTION = "DETECTION"
    RULE_HIT = "RULE_HIT"
    INCIDENT = "INCIDENT"
    NOTIFICATION = "NOTIFICATION"
    AUDIT = "AUDIT"
    SESSION_OBSERVATION = "SESSION_OBSERVATION"
    SESSION_INCIDENT = "SESSION_INCIDENT"


class EvidenceScope(StrEnum):
    PERSISTED = "PERSISTED"      # stored in the database; citable later
    SESSION = "SESSION"          # exists only in one dashboard session; never persisted evidence


# Full-string patterns, one per kind. Named groups give the parent record and the ordinal.
FRAME_ID_PATTERN = rf"^(?P<mission>{_MISSION})-F(?P<n>\d{{6,}})$"
TELEMETRY_ID_PATTERN = rf"^(?P<mission>{_MISSION})-T(?P<n>\d{{6,}})$"
DETECTION_ID_PATTERN = rf"^(?P<frame>{_MISSION}-F\d{{6,}})-D(?P<n>\d{{2,}})$"
RULE_HIT_ID_PATTERN = rf"^(?P<frame>{_MISSION}-F\d{{6,}})-H(?P<n>\d{{2,}})$"
INCIDENT_ID_PATTERN = rf"^(?P<mission>{_MISSION})-I(?P<n>\d{{3,}})$"
NOTIFICATION_ID_PATTERN = rf"^(?P<incident>{_MISSION}-I\d{{3,}})-N(?P<n>\d{{2,}})$"
AUDIT_ID_PATTERN = r"^AUD-(?P<n>[1-9]\d*)$"
SESSION_OBSERVATION_PATTERN = r"^OBS-(?P<n>[1-9]\d*)$"
SESSION_INCIDENT_PATTERN = r"^INC-(?P<n>[1-9]\d*)$"

MAX_EVIDENCE_ID_LENGTH = 120
EvidenceId = Annotated[str, StringConstraints(min_length=1, max_length=MAX_EVIDENCE_ID_LENGTH)]

# A NEW mission ID must not end like a derived ID, and must not look like a session
# or audit reference (D10). Existing missions are never re-validated against this.
_RESERVED_SUFFIX = re.compile(r"-[FTDHIN]\d+$")
_RESERVED_FORM = re.compile(r"^(OBS|INC|AUD)-\d+$")


def reserved_mission_id_reason(mission_id: str) -> str | None:
    """Why `mission_id` cannot be used for a NEW mission, or None if it can."""
    if _RESERVED_SUFFIX.search(mission_id):
        return (f"Mission ID {mission_id} ends like an evidence ID (-F, -T, -D, -H, -I or -N followed by "
                "digits). Those suffixes are reserved so evidence IDs stay unambiguous; choose another ID.")
    if _RESERVED_FORM.match(mission_id):
        return (f"Mission ID {mission_id} has the form of a session or audit reference "
                "(OBS-n, INC-n, AUD-n); choose another ID.")
    return None


def detection_id_for(frame_id: str, ordinal: int) -> str:
    """The detection ID: the frame it was read from and its position in that frame."""
    if ordinal < 1:
        raise ValueError("a detection ordinal starts at 1")
    return f"{frame_id}-D{ordinal:02d}"


def notification_id_for(incident_id: str, ordinal: int) -> str:
    """The notification ID: the incident and the order in which it was notified."""
    if ordinal < 1:
        raise ValueError("a notification ordinal starts at 1")
    return f"{incident_id}-N{ordinal:02d}"


def audit_id_for(row_id: int) -> str:
    if row_id < 1:
        raise ValueError("an audit row ID starts at 1")
    return f"AUD-{row_id}"


@dataclass(frozen=True)
class EvidenceRef:
    """One syntactically valid reading of an evidence ID. Says nothing about existence."""

    kind: EvidenceKind
    evidence_id: str
    scope: EvidenceScope
    mission_id: str | None = None       # the mission the ID belongs to, when it names one
    parent_id: str | None = None        # frame of a detection/hit, incident of a notification
    ordinal: int | None = None          # the number inside the ID (frame number, ordinal, row ID)


_PARSERS: tuple[tuple[EvidenceKind, re.Pattern[str]], ...] = (
    (EvidenceKind.FRAME, re.compile(FRAME_ID_PATTERN)),
    (EvidenceKind.TELEMETRY, re.compile(TELEMETRY_ID_PATTERN)),
    (EvidenceKind.DETECTION, re.compile(DETECTION_ID_PATTERN)),
    (EvidenceKind.RULE_HIT, re.compile(RULE_HIT_ID_PATTERN)),
    (EvidenceKind.INCIDENT, re.compile(INCIDENT_ID_PATTERN)),
    (EvidenceKind.NOTIFICATION, re.compile(NOTIFICATION_ID_PATTERN)),
    (EvidenceKind.AUDIT, re.compile(AUDIT_ID_PATTERN)),
    (EvidenceKind.SESSION_OBSERVATION, re.compile(SESSION_OBSERVATION_PATTERN)),
    (EvidenceKind.SESSION_INCIDENT, re.compile(SESSION_INCIDENT_PATTERN)),
)
_MISSION_ID = re.compile(IDENTIFIER_PATTERN)
_FRAME_MISSION = re.compile(rf"^(?P<mission>{_MISSION})-F\d{{6,}}$")
_INCIDENT_MISSION = re.compile(rf"^(?P<mission>{_MISSION})-I\d{{3,}}$")


def _mission_of(kind: EvidenceKind, groups: dict[str, str]) -> str | None:
    if "mission" in groups:
        return groups["mission"]
    if "frame" in groups:
        m = _FRAME_MISSION.match(groups["frame"])
        return m.group("mission") if m else None
    if "incident" in groups:
        m = _INCIDENT_MISSION.match(groups["incident"])
        return m.group("mission") if m else None
    return None


def candidate_refs(evidence_id: str) -> tuple[EvidenceRef, ...]:
    """Every valid reading of `evidence_id`, in a fixed order. Empty if none is valid.

    More than one reading means the ID is only unambiguous if exactly one of the
    candidates exists; the caller must check, never pick.
    """
    if not evidence_id or len(evidence_id) > MAX_EVIDENCE_ID_LENGTH or evidence_id != evidence_id.strip():
        return ()
    found: list[EvidenceRef] = []
    for kind, pattern in _PARSERS:
        m = pattern.match(evidence_id)
        if m is None:
            continue
        groups = {k: v for k, v in m.groupdict().items() if v is not None}
        session = kind in (EvidenceKind.SESSION_OBSERVATION, EvidenceKind.SESSION_INCIDENT)
        mission = _mission_of(kind, groups)
        if mission is not None and not _MISSION_ID.match(mission):
            continue
        found.append(EvidenceRef(
            kind=kind, evidence_id=evidence_id,
            scope=EvidenceScope.SESSION if session else EvidenceScope.PERSISTED,
            mission_id=mission, parent_id=groups.get("frame") or groups.get("incident"),
            ordinal=int(groups["n"])))
    if _MISSION_ID.match(evidence_id):
        found.append(EvidenceRef(EvidenceKind.MISSION, evidence_id, EvidenceScope.PERSISTED,
                                 mission_id=evidence_id))
    return tuple(found)


# ---------------------------------------------------------------- provenance
class DataSource(StrEnum):
    SIMULATED = "SIMULATED"      # generated data (missions.simulated = 1)
    RECORDED = "RECORDED"        # imported from a real recording


class PerceptionModality(StrEnum):
    """What the perception step looked at. Phase 6 adds IMAGE; until then only text exists."""

    TEXT_DESCRIPTION = "TEXT_DESCRIPTION"


SIMULATED_MODALITIES: frozenset[PerceptionModality] = frozenset({PerceptionModality.TEXT_DESCRIPTION})


class Provenance(BaseModel):
    """Where a piece of derived evidence came from, stated exactly."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    source: DataSource
    perception_modality: PerceptionModality | None = None     # None: no perception step involved
    perception_method: str | None = None                       # e.g. "keyword"
    producer: str                                              # e.g. "mission-analysis"
    analysis_version: int | None = Field(default=None, ge=1)
    config_fingerprint: str | None = None
    evidence_fingerprint: str | None = None

    @model_validator(mode="after")
    def _perception_is_complete(self) -> Provenance:
        if (self.perception_modality is None) != (self.perception_method is None):
            raise ValueError("perception modality and method are given together")
        return self

    @property
    def simulated_perception(self) -> bool:
        """True when detections were read from text, not seen in an image."""
        return self.perception_modality in SIMULATED_MODALITIES


# ---------------------------------------------------------------- events (derived)
class EventKind(StrEnum):
    MISSION_STARTED = "MISSION_STARTED"
    FRAME = "FRAME"
    DETECTION = "DETECTION"
    RULE_HIT = "RULE_HIT"
    INCIDENT_OPENED = "INCIDENT_OPENED"
    NOTIFICATION = "NOTIFICATION"
    INCIDENT_CLOSED = "INCIDENT_CLOSED"
    MISSION_COMPLETED = "MISSION_COMPLETED"
    MISSION_FAILED = "MISSION_FAILED"
    REVIEW_ACTION = "REVIEW_ACTION"


# Order of events that share the same site-local instant (cause before effect).
EVENT_RANK: dict[EventKind, int] = {
    EventKind.MISSION_STARTED: 0, EventKind.INCIDENT_CLOSED: 10, EventKind.FRAME: 20,
    EventKind.DETECTION: 30, EventKind.RULE_HIT: 40, EventKind.INCIDENT_OPENED: 50,
    EventKind.NOTIFICATION: 60, EventKind.MISSION_COMPLETED: 90, EventKind.MISSION_FAILED: 90,
    EventKind.REVIEW_ACTION: 100,
}


class EvidenceEvent(BaseModel):
    """One entry of a mission timeline. DERIVED from stored evidence, never stored itself.

    ``refs`` lists every source ID the event was built from; ``subject_id`` is the
    record the event is about.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    event_id: str
    kind: EventKind
    occurred_at: datetime | None          # site-local; None only for REVIEW_ACTION (UTC system time only)
    recorded_at: datetime | None = None   # system time, UTC, when the record has one
    sequence: int = Field(default=0, ge=0)   # tie-breaker inside the same instant and kind
    mission_id: str
    subject_id: str
    refs: tuple[str, ...] = Field(min_length=1)
    summary: str
    provenance: Provenance | None = None

    @model_validator(mode="after")
    def _times_are_consistent(self) -> EvidenceEvent:
        if self.occurred_at is not None and self.occurred_at.tzinfo is not None:
            raise ValueError("occurred_at is a naive site-local time")
        if self.recorded_at is not None and self.recorded_at.tzinfo is None:
            raise ValueError("recorded_at is a UTC system time with an offset")
        review = self.kind is EventKind.REVIEW_ACTION
        if self.occurred_at is None and (not review or self.recorded_at is None):
            raise ValueError("only review actions may lack a site-local time, and they need a system time")
        if self.subject_id not in self.refs:
            raise ValueError("an event's subject is one of its references")
        return self


class EventQuery(BaseModel):
    """Filter for a mission timeline. Times are site-local and bound ``occurred_at``;
    review actions have no site-local time, so a time bound excludes them."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kinds: frozenset[EventKind] | None = None     # None = every kind
    start: datetime | None = None                 # inclusive
    end: datetime | None = None                   # exclusive

    @model_validator(mode="after")
    def _valid(self) -> EventQuery:
        for t in (self.start, self.end):
            if t is not None and t.tzinfo is not None:
                raise ValueError("event time bounds are naive site-local times")
        if self.start is not None and self.end is not None and self.end <= self.start:
            raise ValueError("the end of the time range must be after its start")
        if self.kinds is not None and not self.kinds:
            raise ValueError("give at least one event kind, or none to include every kind")
        return self

    @property
    def time_bounded(self) -> bool:
        return self.start is not None or self.end is not None


class AuditEntry(BaseModel):
    """A stored review audit row together with its citable ID (``AUD-<row id>``)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    audit_id: str = Field(pattern=AUDIT_ID_PATTERN)
    event: AuditEvent


def event_id_for(kind: EventKind, subject_id: str) -> str:
    return f"{kind.value}:{subject_id}"


def event_sort_key(event: EvidenceEvent) -> tuple[int, str, int, int, str]:
    """Site-local events first, in time order; then review actions by system time.

    Returns (group, time text, rank, sequence, event_id): text times compare in time
    order because both kinds of time are fixed-width ISO strings within their group.
    """
    if event.occurred_at is not None:
        return (0, event.occurred_at.isoformat(timespec="microseconds"), EVENT_RANK[event.kind],
                event.sequence, event.event_id)
    assert event.recorded_at is not None              # guaranteed by the validator
    return (1, event.recorded_at.isoformat(timespec="microseconds"), EVENT_RANK[event.kind],
            event.sequence, event.event_id)
