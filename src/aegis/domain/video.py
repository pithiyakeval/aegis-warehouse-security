"""Video intelligence: drone missions and the frames they produce.

``VideoMission``  one drone flight over a property, with a controlled lifecycle
                  CREATED -> PROCESSING -> COMPLETED | FAILED.
``VideoFrame``    one frame of that mission. Today a frame carries a TEXT
                  description (simulated perception, as the assignment allows);
                  ``image_reference`` is reserved for a path/URI to a real image.
                  Image bytes are never stored in a record.

Frame IDs are derived from the mission and frame number
(``<mission_id>-F000012``), so they are stable: re-ingesting the same frame
yields the same ID, and evidence citations never go stale. That holds only if
the mission ID is stable too: real missions must be created with an explicit,
unique ID from the caller; the demo mission uses a fixed ID.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Annotated, Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    computed_field,
    field_validator,
    model_validator,
)

from aegis.core.exceptions import InvalidFrameError, InvalidStateTransitionError
from aegis.domain.telemetry import TelemetryRecord
from aegis.domain.values import Identifier, Metadata, OptionalLocation, SiteTime, none_if_blank

MAX_DESCRIPTION_CHARS = 2000

Description = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_DESCRIPTION_CHARS)
]
MissionName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class MissionStatus(StrEnum):
    CREATED = "CREATED"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


ALLOWED_MISSION_TRANSITIONS: dict[MissionStatus, frozenset[MissionStatus]] = {
    MissionStatus.CREATED: frozenset({MissionStatus.PROCESSING, MissionStatus.FAILED}),
    MissionStatus.PROCESSING: frozenset({MissionStatus.COMPLETED, MissionStatus.FAILED}),
    MissionStatus.COMPLETED: frozenset(),
    MissionStatus.FAILED: frozenset(),
}


class VideoMission(BaseModel):
    """A drone mission. Immutable: lifecycle methods return an updated copy."""

    model_config = ConfigDict(frozen=True)

    mission_id: Identifier
    mission_name: MissionName
    source_id: Identifier                 # the video source (camera/stream) on the drone
    drone_id: Identifier
    property_id: Identifier
    status: MissionStatus = MissionStatus.CREATED
    started_at: SiteTime | None = None
    ended_at: SiteTime | None = None
    frame_count: int = Field(default=0, ge=0)
    failure_reason: str | None = Field(default=None, max_length=500)
    # True for generated demo data. Only simulated missions may ever be deleted.
    simulated: bool = False
    metadata: Metadata = Field(default_factory=dict)

    @model_validator(mode="after")
    def _consistent_with_status(self) -> VideoMission:
        s = self.status
        if s is MissionStatus.CREATED and (self.started_at or self.ended_at or self.frame_count):
            raise ValueError("a CREATED mission has not started, ended or received frames")
        if s is MissionStatus.PROCESSING and (self.started_at is None or self.ended_at is not None):
            raise ValueError("a PROCESSING mission has a start time and no end time")
        if s is MissionStatus.COMPLETED and (self.started_at is None or self.ended_at is None):
            raise ValueError("a COMPLETED mission has start and end times")
        if s is MissionStatus.FAILED and (self.ended_at is None or not self.failure_reason):
            raise ValueError("a FAILED mission records when and why it failed")
        if self.started_at and self.ended_at and self.ended_at < self.started_at:
            raise ValueError("a mission cannot end before it starts")
        return self

    @property
    def duration(self) -> timedelta | None:
        if self.started_at is None or self.ended_at is None:
            return None
        return self.ended_at - self.started_at

    # ------------------------------------------------------------ lifecycle
    def start(self, at: datetime) -> VideoMission:
        return self._move(MissionStatus.PROCESSING, started_at=at)

    def complete(self, at: datetime) -> VideoMission:
        return self._move(MissionStatus.COMPLETED, ended_at=at)

    def fail(self, at: datetime, reason: str) -> VideoMission:
        return self._move(MissionStatus.FAILED, ended_at=at, failure_reason=reason)

    def _move(self, target: MissionStatus, **changes: Any) -> VideoMission:
        if target not in ALLOWED_MISSION_TRANSITIONS[self.status]:
            raise InvalidStateTransitionError(f"Mission {self.mission_id}", self.status, target)
        # Re-validate, so a transition can never produce an inconsistent mission.
        return VideoMission.model_validate({**self.model_dump(), "status": target, **changes})


class FrameStatus(StrEnum):
    PENDING = "PENDING"          # stored, perception not run yet
    PROCESSED = "PROCESSED"      # perception and rules ran
    FAILED = "FAILED"            # perception failed; the frame is kept as evidence


class VideoFrame(BaseModel):
    """One frame of a mission. Its description is untrusted input."""

    model_config = ConfigDict(frozen=True)

    mission_id: Identifier
    frame_number: int = Field(ge=1)
    timestamp: SiteTime
    description: Description
    source_id: Identifier
    location_id: OptionalLocation = None
    image_reference: str | None = Field(default=None, max_length=1024)
    telemetry_reference: str | None = Field(default=None, max_length=100)
    processing_status: FrameStatus = FrameStatus.PENDING
    metadata: Metadata = Field(default_factory=dict)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def frame_id(self) -> str:
        return frame_id_for(self.mission_id, self.frame_number)

    @field_validator("location_id")
    @classmethod
    def _blank_location_is_unknown(cls, v: str | None) -> str | None:
        return none_if_blank(v)

    @field_validator("image_reference")
    @classmethod
    def _reference_not_payload(cls, v: str | None) -> str | None:
        """A reference to where the image lives, never the image itself."""
        if v is not None and v.strip().lower().startswith("data:"):
            raise ValueError("image_reference must be a path or URI, not embedded image data")
        return none_if_blank(v.strip()) if v is not None else None

    def with_status(self, status: FrameStatus) -> VideoFrame:
        return self.model_copy(update={"processing_status": status})


def frame_id_for(mission_id: str, frame_number: int) -> str:
    return f"{mission_id}-F{frame_number:06d}"


def check_mission_end(mission: VideoMission, ended_at: datetime, last_frame: VideoFrame | None) -> None:
    """A mission cannot end (complete or fail) before the last frame it recorded."""
    if last_frame is not None and ended_at < last_frame.timestamp:
        raise InvalidFrameError(f"Mission {mission.mission_id} cannot end at {ended_at:%d %b %H:%M:%S}: "
                                f"its last frame {last_frame.frame_id} is at "
                                f"{last_frame.timestamp:%d %b %H:%M:%S}.")


@dataclass(frozen=True)
class MissionRecording:
    """A complete recorded mission ready for import: the mission (CREATED), when it
    ran, its frames and its telemetry. Used for the simulated demo and file imports."""

    mission: VideoMission
    started_at: datetime
    ended_at: datetime
    frames: Sequence[VideoFrame]
    telemetry: Sequence[TelemetryRecord]


def accept_frame(mission: VideoMission, previous: VideoFrame | None, frame: VideoFrame) -> VideoMission:
    """Check a frame fits its mission and return the mission with the frame counted.

    Frames must belong to a PROCESSING mission and arrive in order: a higher
    frame number and a timestamp no earlier than the previous frame or the
    mission start. Gaps in frame numbers are allowed (dropped frames happen).
    """
    if frame.mission_id != mission.mission_id:
        raise InvalidFrameError(f"Frame {frame.frame_id} belongs to mission {frame.mission_id}, "
                                f"not {mission.mission_id}.")
    if mission.status is not MissionStatus.PROCESSING:
        raise InvalidFrameError(f"Mission {mission.mission_id} is {mission.status}; frames are only "
                                f"accepted while it is PROCESSING.")
    if mission.started_at is not None and frame.timestamp < mission.started_at:
        raise InvalidFrameError(f"Frame {frame.frame_id} at {frame.timestamp:%d %b %H:%M:%S} is before the "
                                f"mission started ({mission.started_at:%d %b %H:%M:%S}).")
    if previous is not None:
        if previous.mission_id != mission.mission_id:
            raise InvalidFrameError("The previous frame belongs to a different mission.")
        if frame.frame_number <= previous.frame_number:
            raise InvalidFrameError(f"Frame number {frame.frame_number} must be greater than the previous "
                                    f"frame number {previous.frame_number}.")
        if frame.timestamp < previous.timestamp:
            raise InvalidFrameError(f"Frame {frame.frame_id} is earlier than the previous frame "
                                    f"({previous.timestamp:%d %b %H:%M:%S}).")
    return mission.model_copy(update={"frame_count": mission.frame_count + 1})
