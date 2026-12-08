"""Drone telemetry and how it is matched to video frames.

Telemetry and frames are separate records from separate streams. They are
correlated by mission and time, and the match is always labelled:

  EXACT        telemetry recorded at the frame's timestamp
  APPROXIMATE  nearest telemetry within the tolerance; the drone's position and
               state at the frame are estimates, not measurements
  MISSING      no telemetry within the tolerance; nothing is assumed

Every sensor field is optional (real feeds drop values), but a value that is
present must be physically valid; NaN and infinity are rejected.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator, model_validator

from aegis.core.exceptions import InvalidTelemetryError
from aegis.domain.values import Identifier, Metadata, OptionalLocation, SiteTime, none_if_blank

SENSOR_FIELDS = ("latitude", "longitude", "altitude_m", "heading_deg", "speed_mps", "battery_pct")


class TelemetryRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    mission_id: Identifier
    sequence: int = Field(ge=1)                       # order within the mission's telemetry stream
    drone_id: Identifier
    timestamp: SiteTime
    latitude: float | None = Field(default=None, ge=-90, le=90, allow_inf_nan=False)
    longitude: float | None = Field(default=None, ge=-180, le=180, allow_inf_nan=False)
    altitude_m: float | None = Field(default=None, ge=0, allow_inf_nan=False)   # above ground
    heading_deg: float | None = Field(default=None, ge=0, lt=360, allow_inf_nan=False)
    speed_mps: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    battery_pct: float | None = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    location_id: OptionalLocation = None              # zone the drone reports being over, if any
    metadata: Metadata = Field(default_factory=dict)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def telemetry_id(self) -> str:
        return f"{self.mission_id}-T{self.sequence:06d}"

    @field_validator("location_id")
    @classmethod
    def _blank_location_is_unknown(cls, v: str | None) -> str | None:
        return none_if_blank(v)

    @model_validator(mode="after")
    def _position_is_complete_or_absent(self) -> TelemetryRecord:
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must be supplied together")
        return self

    @property
    def has_position(self) -> bool:
        return self.latitude is not None and self.longitude is not None

    @property
    def missing_fields(self) -> tuple[str, ...]:
        """Sensor fields this record did not report."""
        return tuple(name for name in SENSOR_FIELDS if getattr(self, name) is None)


class CorrelationQuality(StrEnum):
    EXACT = "EXACT"
    APPROXIMATE = "APPROXIMATE"
    MISSING = "MISSING"


@dataclass(frozen=True)
class TelemetryCorrelation:
    quality: CorrelationQuality
    telemetry: TelemetryRecord | None
    offset_seconds: float | None      # telemetry time minus frame time (negative = earlier)
    location_conflict: bool           # frame and telemetry name different zones
    note: str

    @property
    def telemetry_id(self) -> str | None:
        return self.telemetry.telemetry_id if self.telemetry else None


def check_telemetry_belongs(record: TelemetryRecord, mission_id: str, drone_id: str) -> None:
    """Telemetry is only accepted for its own mission and the drone that flew it."""
    if record.mission_id != mission_id:
        raise InvalidTelemetryError(f"Telemetry {record.telemetry_id} belongs to mission "
                                    f"{record.mission_id}, not {mission_id}.")
    if record.drone_id != drone_id:
        raise InvalidTelemetryError(f"Telemetry {record.telemetry_id} is from drone {record.drone_id}, but "
                                    f"mission {mission_id} was flown by {drone_id}.")


@dataclass(frozen=True)
class FrameTelemetryLink:
    """A stored correlation result for one frame, with the tolerance that produced it."""

    frame_id: str
    mission_id: str
    correlation: TelemetryCorrelation
    tolerance_seconds: float
    correlated_at: datetime | None = None     # system time (UTC) of the correlation run

    @property
    def quality(self) -> CorrelationQuality:
        return self.correlation.quality


def correlate_telemetry(mission_id: str, timestamp: datetime, location_id: str | None,
                        records: Iterable[TelemetryRecord], tolerance: timedelta) -> TelemetryCorrelation:
    """Match a frame (mission, time, location) to the nearest telemetry within `tolerance`.

    Only records from the same mission are considered. Ties go to the earlier
    record, so the result is deterministic.
    """
    if tolerance < timedelta(0):
        raise ValueError("tolerance must not be negative")
    candidates = [r for r in records if r.mission_id == mission_id]
    if not candidates:
        return TelemetryCorrelation(CorrelationQuality.MISSING, None, None, False,
                                    "No telemetry recorded for this mission.")

    nearest = min(candidates, key=lambda r: (abs(r.timestamp - timestamp), r.timestamp))
    offset = nearest.timestamp - timestamp
    gap = abs(offset)
    if gap > tolerance:
        return TelemetryCorrelation(
            CorrelationQuality.MISSING, None, None, False,
            f"Nearest telemetry is {gap.total_seconds():.0f}s away, beyond the "
            f"{tolerance.total_seconds():.0f}s tolerance; drone state at this frame is unknown.")

    conflict = bool(location_id and nearest.location_id and location_id != nearest.location_id)
    if gap == timedelta(0):
        quality, note = CorrelationQuality.EXACT, "Telemetry recorded at the frame's timestamp."
    else:
        quality = CorrelationQuality.APPROXIMATE
        note = (f"Telemetry recorded {offset.total_seconds():+.0f}s from the frame; "
                "position and state are approximate.")
    if conflict:
        note += f" Frame says {location_id}, telemetry says {nearest.location_id}."
    return TelemetryCorrelation(quality, nearest, offset.total_seconds(), conflict, note)
