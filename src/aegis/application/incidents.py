"""Incident queries: look up incidents and the evidence recorded for them.

Evidence comes from the frame ids each incident recorded while it was being
correlated, never from a time-window guess.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from aegis.application.ingestion import SecurityPipeline
from aegis.domain.incidents.entities import Incident
from aegis.domain.security_rules.entities import Level, RuleHit


@dataclass(frozen=True)
class EvidenceItem:
    """One stored frame that contributed to an incident, with the hits it raised for it."""
    frame_id: int
    timestamp: datetime
    location: str
    raw_text: str
    hits: tuple[RuleHit, ...]

    @property
    def level(self) -> Level:
        return max(h.level for h in self.hits)


def get_incident(pipeline: SecurityPipeline, incident_id: int) -> Incident | None:
    return next((i for i in pipeline.incidents.incidents if i.id == incident_id), None)


def incident_evidence(pipeline: SecurityPipeline, incident: Incident) -> list[EvidenceItem]:
    """The recorded evidence frames of an incident, in the order they arrived."""
    items: list[EvidenceItem] = []
    for frame_id in incident.evidence_frame_ids:
        frame = pipeline.frame(frame_id)
        if frame is None:
            continue
        hits = tuple(h for h in frame.hits if h.incident_key == incident.key)
        if hits:
            p = frame.parsed
            items.append(EvidenceItem(frame_id, p.timestamp, p.location, p.raw_text, hits))
    return items


def rules_fired(evidence: list[EvidenceItem]) -> dict[int, str]:
    """Rule id -> rule name for every rule that contributed to the evidence."""
    return {h.rule_id: h.rule_name for item in evidence for h in item.hits}


def priority_queue(incidents: list[Incident], limit: int = 5) -> list[Incident]:
    """Most severe first, newest first within a level."""
    ranked = sorted(incidents, key=lambda i: (-int(i.level), -i.opened_at.timestamp()))
    return ranked[:limit]
