"""Composition root: the one place that chooses concrete adapters.

Interfaces (dashboard, scripts, a future API) build what they need here instead
of importing infrastructure directly. Everything is constructed explicitly; there
are no hidden global singletons.
"""
from __future__ import annotations

from dataclasses import dataclass

from aegis.application.frame_insights import FrameInsights
from aegis.application.incident_review import IncidentReviewService
from aegis.application.ingestion import SecurityPipeline
from aegis.application.ports import ObservationReader, ObservationRepository
from aegis.application.video import ImportReport, MissionIngestion
from aegis.application.video_queries import MissionQueries
from aegis.core.config import IN_MEMORY_DATABASE, Settings
from aegis.domain.incidents.correlation import IncidentManager
from aegis.domain.observations import Observation
from aegis.domain.security_rules.entities import DEFAULT, RuleConfig
from aegis.domain.video import MissionRecording
from aegis.infrastructure.database.sqlite.database import SQLiteDatabase
from aegis.infrastructure.database.sqlite.incident_review_repository import SQLiteIncidentReviewRepository
from aegis.infrastructure.database.sqlite.observation_repository import SQLiteObservationRepository
from aegis.infrastructure.database.sqlite.schema import LATEST_VERSION
from aegis.infrastructure.database.sqlite.video_repositories import (
    SQLiteCorrelationRepository,
    SQLiteMissionRepository,
    SQLiteTelemetryRepository,
    SQLiteVideoFrameRepository,
)
from aegis.infrastructure.perception.keyword_reader import read_camera_text, read_observation
from aegis.infrastructure.simulation.demo_mission import DEMO_MISSION_ID, demo_recording
from aegis.infrastructure.simulation.demo_scenario import build_day_story

__all__ = ["DEMO_MISSION_ID", "LATEST_SCHEMA_VERSION", "IncidentReviews", "VideoIntelligence",
           "build_demo_pipeline", "build_frame_insights", "build_incident_reviews",
           "build_observation_repository", "build_pipeline", "build_video_intelligence",
           "demo_mission_recording", "demo_observations", "schema_version_of"]

LATEST_SCHEMA_VERSION = LATEST_VERSION


def build_observation_repository(settings: Settings | None = None,
                                 database_path: str | None = None) -> ObservationRepository:
    settings = settings or Settings()
    return SQLiteObservationRepository(database_path or settings.database_path,
                                       visit_gap_minutes=settings.visit_gap_minutes)


def build_pipeline(settings: Settings | None = None, rule_config: RuleConfig = DEFAULT,
                   database_path: str | None = None,
                   reader: ObservationReader = read_observation) -> SecurityPipeline:
    """A fully wired pipeline. `database_path` overrides the configured path."""
    settings = settings or Settings()
    return SecurityPipeline(
        reader=reader,
        observations=build_observation_repository(settings, database_path),
        incidents=IncidentManager(
            close_after_minutes=settings.incident_close_after_minutes,
            hazard_close_after_minutes=settings.hazard_close_after_minutes),
        rule_config=rule_config,
    )


def build_demo_pipeline(settings: Settings | None = None,
                        rule_config: RuleConfig = DEFAULT) -> SecurityPipeline:
    """An EMPTY in-memory pipeline for demo replays.

    Always in memory: replaying the scripted day into a configured database file
    would mix runs together (incidents are not persisted yet, see docs).
    """
    return build_pipeline(settings, rule_config, database_path=IN_MEMORY_DATABASE)


def demo_observations() -> list[Observation]:
    """The scripted demo day (simulated text observations, not live input)."""
    return build_day_story()


# ---------------------------------------------------------------- video intelligence
@dataclass
class VideoIntelligence:
    """Mission store use cases sharing one database connection."""

    ingestion: MissionIngestion
    queries: MissionQueries
    settings: Settings
    database_path: str
    _database: SQLiteDatabase

    @property
    def is_persistent(self) -> bool:
        return self.database_path != IN_MEMORY_DATABASE

    def load_demo_mission(self) -> ImportReport:
        """Import the SIMULATED demo mission. Repeatable: a second load writes nothing new."""
        return self.ingestion.import_recording(demo_mission_recording(), self.settings.telemetry_tolerance)

    def remove_demo_mission(self) -> bool:
        """Delete only the simulated demo mission (real missions are protected)."""
        return self.ingestion.remove_simulated_mission(DEMO_MISSION_ID)

    def check_database(self) -> bool:
        """Readiness: True if the mission store answers a trivial query."""
        return self._database.is_available()

    def close(self) -> None:
        self._database.close()


def build_video_intelligence(settings: Settings | None = None,
                             database_path: str | None = None) -> VideoIntelligence:
    """Mission, frame and telemetry use cases over SQLite. `database_path` overrides the setting."""
    settings = settings or Settings()
    path = database_path or settings.database_path
    db = SQLiteDatabase(path)
    repos = (SQLiteMissionRepository(db), SQLiteVideoFrameRepository(db),
             SQLiteTelemetryRepository(db), SQLiteCorrelationRepository(db))
    return VideoIntelligence(MissionIngestion(*repos), MissionQueries(*repos), settings, path, db)


def demo_mission_recording() -> MissionRecording:
    """The simulated demo mission (generated data, not a live drone)."""
    return demo_recording()


# ---------------------------------------------------------------- dashboard support
def build_frame_insights(video: VideoIntelligence) -> FrameInsights:
    """Frame explorer queries over a mission store; detections come from the keyword reader."""
    return FrameInsights(video.queries, read_camera_text)


def schema_version_of(video: VideoIntelligence) -> int:
    """The schema version of the database behind a mission store."""
    return int(video._database.scalar("PRAGMA user_version"))


@dataclass
class IncidentReviews:
    """Incident review use cases over their own connection to the configured database."""

    service: IncidentReviewService
    database_path: str
    _database: SQLiteDatabase

    @property
    def is_persistent(self) -> bool:
        return self.database_path != IN_MEMORY_DATABASE

    def close(self) -> None:
        self._database.close()


def build_incident_reviews(settings: Settings | None = None,
                           database_path: str | None = None) -> IncidentReviews:
    """Review status, notes and audit trail in SQLite. `database_path` overrides the setting.

    With ``:memory:`` the store lives as long as this object (one dashboard session).
    """
    settings = settings or Settings()
    path = database_path or settings.database_path
    db = SQLiteDatabase(path)
    return IncidentReviews(IncidentReviewService(SQLiteIncidentReviewRepository(db)), path, db)
