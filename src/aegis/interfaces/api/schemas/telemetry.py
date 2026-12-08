"""Telemetry and correlation schemas."""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from aegis.application.video import CorrelationReport
from aegis.domain.telemetry import CorrelationQuality, FrameTelemetryLink, TelemetryRecord
from aegis.domain.values import MetadataValue
from aegis.interfaces.api.schemas.common import SITE_TIME, SYSTEM_TIME, PageResponse


class TelemetryResponse(BaseModel):
    """One drone telemetry record. Sensor values are null when the drone did not report them."""

    telemetry_id: str = Field(description="`<mission_id>-T<sequence, 6 digits>`.")
    mission_id: str
    sequence: int = Field(description="Order within the mission's telemetry stream.")
    drone_id: str
    timestamp: datetime = Field(description=SITE_TIME)
    latitude: float | None
    longitude: float | None
    altitude_m: float | None = Field(description="Metres above ground.")
    heading_deg: float | None = Field(description="Degrees, 0 to <360.")
    speed_mps: float | None = Field(description="Metres per second.")
    battery_pct: float | None = Field(description="0-100.")
    location_id: str | None = Field(description="Zone the drone reported being over, if any.")
    missing_fields: list[str] = Field(description="Sensor fields this record did not report.")
    metadata: dict[str, MetadataValue]

    @classmethod
    def from_domain(cls, r: TelemetryRecord) -> TelemetryResponse:
        return cls(telemetry_id=r.telemetry_id, mission_id=r.mission_id, sequence=r.sequence,
                   drone_id=r.drone_id, timestamp=r.timestamp, latitude=r.latitude, longitude=r.longitude,
                   altitude_m=r.altitude_m, heading_deg=r.heading_deg, speed_mps=r.speed_mps,
                   battery_pct=r.battery_pct, location_id=r.location_id,
                   missing_fields=list(r.missing_fields), metadata=dict(r.metadata))


class TelemetryPage(PageResponse[TelemetryResponse]):
    pass


class CorrelationResponse(BaseModel):
    """The stored frame-to-telemetry match. MISSING never carries telemetry or a time difference."""

    quality: CorrelationQuality = Field(description="EXACT: telemetry at the frame's time. APPROXIMATE: "
                                                    "nearest within the tolerance (position is an estimate). "
                                                    "MISSING: none within the tolerance; nothing is assumed.")
    telemetry_id: str | None
    time_difference_seconds: float | None = Field(
        description="Telemetry time minus frame time (negative = telemetry earlier). Null when MISSING.")
    location_conflict: bool = Field(description="Frame and telemetry name different zones. Flagged, "
                                                "not resolved.")
    note: str
    tolerance_seconds: float = Field(description="Tolerance used for this result.")
    correlated_at: datetime | None = Field(description=SYSTEM_TIME)
    telemetry: TelemetryResponse | None

    @classmethod
    def from_domain(cls, link: FrameTelemetryLink) -> CorrelationResponse:
        c = link.correlation
        return cls(quality=c.quality, telemetry_id=c.telemetry_id, time_difference_seconds=c.offset_seconds,
                   location_conflict=c.location_conflict, note=c.note,
                   tolerance_seconds=link.tolerance_seconds,
                   correlated_at=link.correlated_at,
                   telemetry=TelemetryResponse.from_domain(c.telemetry) if c.telemetry else None)


class CorrelationRunResponse(BaseModel):
    mission_id: str
    tolerance_seconds: float
    frames: int = Field(description="Frames correlated in this run.")
    exact: int
    approximate: int
    missing: int
    location_conflicts: int

    @classmethod
    def from_report(cls, r: CorrelationReport) -> CorrelationRunResponse:
        return cls(mission_id=r.mission_id, tolerance_seconds=r.tolerance_seconds, frames=r.frames,
                   exact=r.counts[CorrelationQuality.EXACT],
                   approximate=r.counts[CorrelationQuality.APPROXIMATE],
                   missing=r.counts[CorrelationQuality.MISSING], location_conflicts=r.location_conflicts)
