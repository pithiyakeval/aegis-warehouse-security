"""Video frame schemas."""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from aegis.application.video_queries import FrameView
from aegis.domain.values import MetadataValue
from aegis.domain.video import FrameStatus
from aegis.interfaces.api.schemas.common import SITE_TIME, PageResponse
from aegis.interfaces.api.schemas.telemetry import CorrelationResponse


class FrameResponse(BaseModel):
    """A stored video frame. `description` is text supplied with the frame (simulated perception),
    not the output of computer vision. Treat it as untrusted text."""

    frame_id: str = Field(description="`<mission_id>-F<frame number, 6 digits>`; stable across re-ingestion.")
    mission_id: str
    frame_number: int
    timestamp: datetime = Field(description=SITE_TIME)
    description: str
    source_id: str
    location_id: str | None = Field(description="Location named by the frame source, if any.")
    image_reference: str | None = Field(description="Path or URI of the image, if any. Image bytes are "
                                                    "never stored or served by AEGIS.")
    telemetry_reference: str | None
    processing_status: FrameStatus
    metadata: dict[str, MetadataValue]
    correlation: CorrelationResponse | None = Field(
        description="Stored telemetry match, or null if correlation has not been run for this frame.")

    @classmethod
    def from_view(cls, v: FrameView) -> FrameResponse:
        f = v.frame
        return cls(frame_id=f.frame_id, mission_id=f.mission_id, frame_number=f.frame_number,
                   timestamp=f.timestamp, description=f.description, source_id=f.source_id,
                   location_id=f.location_id, image_reference=f.image_reference,
                   telemetry_reference=f.telemetry_reference, processing_status=f.processing_status,
                   metadata=dict(f.metadata),
                   correlation=CorrelationResponse.from_domain(v.link) if v.link else None)


class FramePage(PageResponse[FrameResponse]):
    pass


class FrameCorrelation(BaseModel):
    """One frame of a mission and its stored telemetry match."""

    frame_id: str
    frame_number: int
    timestamp: datetime = Field(description=SITE_TIME)
    location_id: str | None
    correlation: CorrelationResponse | None = Field(description="Null if correlation has not been run "
                                                                "for this frame.")

    @classmethod
    def from_view(cls, v: FrameView) -> FrameCorrelation:
        return cls(frame_id=v.frame.frame_id, frame_number=v.frame.frame_number, timestamp=v.frame.timestamp,
                   location_id=v.frame.location_id,
                   correlation=CorrelationResponse.from_domain(v.link) if v.link else None)


class FrameCorrelationPage(PageResponse[FrameCorrelation]):
    pass
