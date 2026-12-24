"""Shared scenario construction, session analysis and local mission import."""

import hashlib
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from aegis.bootstrap.container import VideoIntelligence, build_mission_analysis, build_video_intelligence
from aegis.core.config import IN_MEMORY_DATABASE
from aegis.core.exceptions import ConflictingRecordError
from aegis.domain.telemetry import TelemetryRecord
from aegis.domain.video import MissionRecording, VideoFrame, VideoMission
from aegis.infrastructure.simulation.scripted_mission import scripted_mission_recording


class Event(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    time: datetime
    location: str = Field(min_length=1, max_length=80)
    text: str = Field(min_length=1, max_length=500)
    battery: int = Field(ge=0, le=100)
    altitude: float = Field(ge=0, le=1000)


class Scenario(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=80)
    drone: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,39}$")
    events: list[Event] = Field(min_length=1, max_length=24)


def template() -> Scenario:
    rec = scripted_mission_recording()
    return Scenario(
        name=rec.mission.mission_name,
        drone=rec.mission.drone_id,
        events=[
            Event(
                time=f.timestamp,
                location=f.location_id,
                text=f.description,
                battery=t.battery_pct,
                altitude=t.altitude_m,
            )
            for f, t in zip(rec.frames, rec.telemetry, strict=True)
        ],
    )


def labelled(item: BaseModel) -> dict[str, Any]:
    return dict(item.model_dump(mode="json"), origin="SIMULATED")


def recordings(config: Scenario) -> tuple[str, list[MissionRecording]]:
    digest = hashlib.sha256(config.model_dump_json().encode()).hexdigest()
    mid = "LAB-" + digest[:24]
    meta = {"data_origin": "simulated", "scenario": digest}
    mission = VideoMission(
        mission_id=mid,
        mission_name=config.name,
        drone_id=config.drone,
        source_id="lab-text",
        property_id="demo-warehouse",
        simulated=True,
        metadata=meta,
    )
    frames: list[VideoFrame] = []
    telemetry: list[TelemetryRecord] = []
    prefixes: list[MissionRecording] = []
    for n, event in enumerate(config.events, 1):
        if event.time.tzinfo or (frames and frames[-1].timestamp >= event.time):
            raise ValueError("invalid timeline")
        common = dict(mission_id=mid, timestamp=event.time, location_id=event.location, metadata=meta)
        frames.append(VideoFrame(**common, frame_number=n, description=event.text, source_id="lab-text"))
        telemetry.append(
            TelemetryRecord(
                **common,
                sequence=n,
                drone_id=config.drone,
                battery_pct=event.battery,
                altitude_m=event.altitude,
            )
        )
        recording = MissionRecording(
            mission=mission,
            started_at=frames[0].timestamp,
            ended_at=event.time,
            frames=frames.copy(),
            telemetry=telemetry.copy(),
        )
        prefixes.append(recording)
    return digest, prefixes


def simulate(config: Scenario) -> dict[str, Any]:
    steps = []
    digest, prefixes = recordings(config)
    for recording in prefixes:
        mid = recording.mission.mission_id
        frames, telemetry = recording.frames, recording.telemetry
        store = build_video_intelligence(database_path=IN_MEMORY_DATABASE)
        try:
            store.ingestion.import_recording(recording, store.settings.telemetry_tolerance)
            a = build_mission_analysis(store).analyse(mid).analysis
            steps.append(
                dict(
                    origin="SIMULATED",
                    frame=labelled(frames[-1]),
                    telemetry=labelled(telemetry[-1]),
                    hits=[labelled(h) for h in a.hits if h.frame_id == frames[-1].frame_id],
                    incidents=[labelled(i) for i in a.incidents],
                )
            )
        finally:
            store.close()
    return dict(
        origin="SIMULATED",
        digest=digest,
        mission=mid,
        version=a.analysis_version,
        config_hash=a.config_fingerprint,
        evidence_hash=a.evidence_fingerprint,
        config=config.model_dump(mode="json"),
        steps=steps,
    )


Hash = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class SaveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    config: Scenario
    digest: Hash
    version: int
    config_hash: Hash
    evidence_hash: Hash
    confirmed: Literal[True]


class Receipt(BaseModel):
    mission: str
    origin: Literal["SIMULATED"] = "SIMULATED"
    digest: Hash
    version: int
    config_hash: Hash
    evidence_hash: Hash
    created: bool


def save_simulation(store: VideoIntelligence, request: SaveRequest) -> Receipt:
    """Reconstruct from inputs only. Commit the entire recording and analysis or neither."""
    if (
        store.settings.environment != "development"
        or store.settings.uses_turso
        or not store.settings.api_auth_enabled
        or not store.is_persistent
    ):
        raise PermissionError("Only authenticated local development SQLite is supported")
    digest, prefixes = recordings(request.config)
    recording = prefixes[-1]
    mid = recording.mission.mission_id
    if digest != request.digest:
        raise ConflictingRecordError("Scenario changed. Run the scenario again.")
    with store._database.write():
        prior = store.queries.get_mission(mid)
        analysis = build_mission_analysis(store)
        if prior is not None:
            m = prior.mission
            if (
                not m.simulated
                or m.metadata != recording.mission.metadata
                or m.source_id != "lab-text"
                or not analysis.get(mid)
            ):
                raise ConflictingRecordError("Mission ID is occupied by a different or incomplete record.")
        else:
            store.ingestion.import_recording(recording, store.settings.telemetry_tolerance)
        result = analysis.analyse(mid).analysis
        if (
            result.analysis_version != request.version
            or result.config_fingerprint != request.config_hash
            or result.evidence_fingerprint != request.evidence_hash
        ):
            raise ConflictingRecordError("Analysis or evidence changed. Run the scenario again.")
        return Receipt(
            mission=mid,
            digest=digest,
            created=prior is None,
            version=result.analysis_version,
            config_hash=result.config_fingerprint,
            evidence_hash=result.evidence_fingerprint,
        )
