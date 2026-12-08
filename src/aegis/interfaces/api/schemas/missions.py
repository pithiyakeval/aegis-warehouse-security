"""Mission request/response schemas and the mission timeline."""
from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from aegis.application.video_queries import MissionSummary, MissionTimeline, TimelineKind
from aegis.domain.telemetry import CorrelationQuality
from aegis.domain.values import Identifier, Metadata, MetadataValue, SiteTime
from aegis.domain.video import MissionName, MissionStatus, VideoMission
from aegis.interfaces.api.schemas.common import SITE_TIME, PageResponse, PaginationMeta
from aegis.interfaces.api.schemas.frames import FrameResponse

FailureReason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


# ---------------------------------------------------------------- requests
class MissionCreate(BaseModel):
    """A new mission. Created in status CREATED; it always records a REAL mission
    (simulated demo data is loaded with `scripts/load_demo_mission.py`, not over HTTP)."""

    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{
        "mission_id": "MSN-2026-12-09-01", "mission_name": "Night perimeter patrol",
        "source_id": "drone-01-cam-main", "drone_id": "drone-01", "property_id": "demo-warehouse",
        "metadata": {"shift": "night"}}]})

    mission_id: Identifier = Field(description="Unique, stable ID chosen by the caller. Frame IDs are "
                                               "derived from it, so it must never be reused for another "
                                               "mission.")
    mission_name: MissionName
    source_id: Identifier = Field(description="Video source (camera/stream) on the drone.")
    drone_id: Identifier
    property_id: Identifier
    metadata: Metadata = Field(default_factory=dict, description="Up to 50 JSON scalar values.")

    def to_domain(self) -> VideoMission:
        return VideoMission(mission_id=self.mission_id, mission_name=self.mission_name,
                            source_id=self.source_id, drone_id=self.drone_id, property_id=self.property_id,
                            metadata=self.metadata)


class MissionStart(BaseModel):
    model_config = ConfigDict(extra="forbid",
                              json_schema_extra={"examples": [{"started_at": "2026-12-09T01:00:00"}]})
    started_at: SiteTime = Field(description=SITE_TIME)


class MissionComplete(BaseModel):
    model_config = ConfigDict(extra="forbid",
                              json_schema_extra={"examples": [{"ended_at": "2026-12-09T01:25:00"}]})
    ended_at: SiteTime = Field(description=f"Must not be before the start or the last frame. {SITE_TIME}")


class MissionFail(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [
        {"ended_at": "2026-12-09T01:10:00", "reason": "Video link lost"}]})
    ended_at: SiteTime = Field(description=SITE_TIME)
    reason: FailureReason


# ---------------------------------------------------------------- responses
class MissionResponse(BaseModel):
    mission_id: str
    mission_name: str
    source_id: str
    drone_id: str
    property_id: str
    status: MissionStatus = Field(description="CREATED -> PROCESSING -> COMPLETED | FAILED.")
    started_at: datetime | None = Field(description=SITE_TIME)
    ended_at: datetime | None = Field(description=SITE_TIME)
    duration_seconds: float | None
    failure_reason: str | None
    simulated: bool = Field(description="True for generated demo data (not recorded by a real drone).")
    frame_count: int
    metadata: dict[str, MetadataValue]

    @classmethod
    def from_domain(cls, m: VideoMission) -> MissionResponse:
        return cls(**cls._fields(m))

    @staticmethod
    def _fields(m: VideoMission) -> dict[str, object]:
        return {"mission_id": m.mission_id, "mission_name": m.mission_name, "source_id": m.source_id,
                "drone_id": m.drone_id, "property_id": m.property_id, "status": m.status,
                "started_at": m.started_at, "ended_at": m.ended_at,
                "duration_seconds": m.duration.total_seconds() if m.duration else None,
                "failure_reason": m.failure_reason, "simulated": m.simulated, "frame_count": m.frame_count,
                "metadata": dict(m.metadata)}


class MissionPage(PageResponse[MissionResponse]):
    pass


class CorrelationSummary(BaseModel):
    exact: int
    approximate: int
    missing: int
    correlated_frames: int
    up_to_date: bool = Field(description="Every stored frame has a stored correlation result.")


class MissionDetail(MissionResponse):
    telemetry_count: int
    correlation: CorrelationSummary

    @classmethod
    def from_summary(cls, s: MissionSummary) -> MissionDetail:
        c = s.correlation_counts
        return cls(**cls._fields(s.mission), telemetry_count=s.telemetry_count,
                   correlation=CorrelationSummary(
                       exact=c[CorrelationQuality.EXACT], approximate=c[CorrelationQuality.APPROXIMATE],
                       missing=c[CorrelationQuality.MISSING], correlated_frames=s.correlated_frames,
                       up_to_date=s.correlation_up_to_date))


# ---------------------------------------------------------------- timeline
class TimelineEntryResponse(BaseModel):
    timestamp: datetime = Field(description=SITE_TIME)
    kind: TimelineKind
    summary: str
    frame: FrameResponse | None = Field(description="Present for FRAME entries, with its telemetry match.")


class TimelineResponse(BaseModel):
    """Mission start, its frames (with telemetry) in time order, and how it ended. Frames are paginated;
    the start entry is on the first page and the end entry on the last."""

    mission: MissionDetail
    entries: list[TimelineEntryResponse]
    pagination: PaginationMeta = Field(description="Pagination over the mission's frames.")

    @classmethod
    def from_domain(cls, t: MissionTimeline, pagination: PaginationMeta) -> TimelineResponse:
        return cls(mission=MissionDetail.from_summary(t.summary), pagination=pagination, entries=[
            TimelineEntryResponse(timestamp=e.timestamp, kind=e.kind, summary=e.summary,
                                  frame=FrameResponse.from_view(e.frame) if e.frame else None)
            for e in t.entries])
