"""Process-observation use case: the AEGIS security pipeline.

    observation -> validate -> READER -> MEMORY -> RULES -> INCIDENTS -> notifications

The reader and the repository are ports, so a vision or LLM reader and another
database can be swapped in without changing this module.
"""
from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from aegis.application.ports import ObservationReader, ObservationRepository
from aegis.core.exceptions import InvalidObservationError, ObservationOutOfOrderError
from aegis.domain.incidents.correlation import IncidentManager
from aegis.domain.incidents.entities import Notification
from aegis.domain.observations import Observation, ParsedObservation
from aegis.domain.security_rules.engine import evaluate
from aegis.domain.security_rules.entities import DEFAULT, RuleConfig, RuleHit

log = logging.getLogger(__name__)


@dataclass
class FrameResult:
    """Everything that happened for ONE frame."""
    parsed: ParsedObservation
    hits: list[RuleHit]
    notifications: list[Notification]
    frame_id: int | None = None   # id of the stored frame in memory (evidence reference)


def validate_observation(obs: Observation, last_timestamp: datetime | None) -> None:
    """Reject observations the pipeline cannot process correctly.

    Visit and dwell tracking assume a time-ordered stream, so an observation
    older than the last one processed is refused rather than silently misread.
    """
    if not obs.camera_text.strip():
        raise InvalidObservationError("Describe what the camera sees.")
    if last_timestamp is not None and obs.timestamp < last_timestamp:
        raise ObservationOutOfOrderError(obs.timestamp, last_timestamp)


class SecurityPipeline:
    """Runs observations through reader, memory, rules and incident correlation."""

    def __init__(self, reader: ObservationReader, observations: ObservationRepository,
                 incidents: IncidentManager, rule_config: RuleConfig = DEFAULT) -> None:
        self.reader = reader
        self.observations = observations
        self.incidents = incidents
        self.rule_config = rule_config
        self.frames: list[FrameResult] = []

    @property
    def last_timestamp(self) -> datetime | None:
        return self.frames[-1].parsed.timestamp if self.frames else None

    def process(self, obs: Observation) -> FrameResult:
        validate_observation(obs, self.last_timestamp)
        parsed = self.reader(obs)
        frame_id, sightings = self.observations.save_frame(parsed)
        hits = evaluate(parsed, sightings, self.rule_config, frame_id=frame_id)
        notes = self.incidents.process(hits, parsed.timestamp)
        result = FrameResult(parsed, hits, notes, frame_id)
        self.frames.append(result)
        log.debug("observation processed", extra={
            "frame_id": frame_id, "location": parsed.location,
            "detections": len(parsed.detections), "rule_hits": len(hits)})
        for n in notes:
            log.info("notification", extra={
                "kind": n.kind, "incident_id": n.incident_id, "level": n.level.name,
                "frame_id": n.frame_id})
        return result

    def run(self, observations: Iterable[Observation]) -> list[Notification]:
        notes: list[Notification] = []
        for obs in observations:
            notes.extend(self.process(obs).notifications)
        return notes

    def close(self) -> None:
        """Release the repository connection. The pipeline must not be used afterwards."""
        self.observations.close()

    def frame(self, frame_id: int) -> FrameResult | None:
        """The processed frame with this memory id (None if unknown)."""
        return next((f for f in self.frames if f.frame_id == frame_id), None)

    def stats(self) -> dict[str, int]:
        raw = sum(len(f.hits) for f in self.frames)
        sent = sum(len(f.notifications) for f in self.frames)
        return {
            "frames": len(self.frames),
            "raw_rule_hits": raw,
            "incidents": len(self.incidents.incidents),
            "notifications_sent": sent,
        }
