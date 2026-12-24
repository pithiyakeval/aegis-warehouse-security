"""Composition root: the one place that chooses concrete adapters.

Interfaces (dashboard, scripts, a future API) build what they need here instead
of importing infrastructure directly. Everything is constructed explicitly; the one
shared object is the hosted Turso connection (``_SharedTurso``), which every store
of a process uses and which closes when the last store using it is closed.
"""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import cast

from aegis.application.analyst.agent import InvestigationAgent, Pending
from aegis.application.analyst.llm import ChatModel
from aegis.application.analyst.tools import AnalystTools
from aegis.application.evidence import EvidenceService
from aegis.application.frame_insights import FrameInsights
from aegis.application.incident_review import IncidentReviewService
from aegis.application.ingestion import SecurityPipeline
from aegis.application.mission_analysis import AnalysisSettings, MissionAnalysis
from aegis.application.ports import ObservationReader, ObservationRepository
from aegis.application.video import ImportReport, MissionIngestion
from aegis.application.video_queries import MissionQueries
from aegis.core.config import IN_MEMORY_DATABASE, Settings
from aegis.core.exceptions import ConfigurationError, LLMUnavailableError
from aegis.core.investigation_budget import Limits
from aegis.domain.evidence import EvidenceKind
from aegis.domain.incidents.correlation import IncidentManager
from aegis.domain.incidents.review import AuditEvent, ReviewStatus
from aegis.domain.observations import Observation
from aegis.domain.security_rules.entities import DEFAULT, RuleConfig
from aegis.domain.video import MissionRecording
from aegis.infrastructure.database.sqlite.analysis_repository import SQLiteMissionAnalysisRepository
from aegis.infrastructure.database.sqlite.database import SQLiteDatabase
from aegis.infrastructure.database.sqlite.evidence_repository import SQLiteEvidenceRepository
from aegis.infrastructure.database.sqlite.incident_review_repository import SQLiteIncidentReviewRepository
from aegis.infrastructure.database.sqlite.observation_repository import SQLiteObservationRepository
from aegis.infrastructure.database.sqlite.schema import LATEST_VERSION
from aegis.infrastructure.database.sqlite.video_repositories import (
    SQLiteCorrelationRepository,
    SQLiteMissionRepository,
    SQLiteTelemetryRepository,
    SQLiteVideoFrameRepository,
)
from aegis.infrastructure.database.turso.database import TursoDatabase
from aegis.infrastructure.llm.gemini import GeminiChatModel
from aegis.infrastructure.llm.groq import MAX_RATE_LIMIT_WAIT_SECONDS, GroqChatModel
from aegis.infrastructure.llm.ollama import OllamaChatModel
from aegis.infrastructure.llm.router import FallbackChatModel, Provider
from aegis.infrastructure.perception.keyword_reader import read_camera_text, read_observation
from aegis.infrastructure.simulation.demo_mission import DEMO_MISSION_ID, demo_recording
from aegis.infrastructure.simulation.demo_scenario import build_day_story
from aegis.infrastructure.simulation.scripted_mission import SCRIPTED_MISSION_ID, scripted_mission_recording

__all__ = [
    "DEMO_MISSION_ID",
    "LATEST_SCHEMA_VERSION",
    "SCRIPTED_MISSION_ID",
    "IncidentReviews",
    "StoredReviewActivity",
    "VideoIntelligence",
    "build_analyst",
    "build_analyst_tools",
    "build_chat_model",
    "build_demo_pipeline",
    "build_evidence_service",
    "build_frame_insights",
    "build_incident_reviews",
    "build_mission_analysis",
    "build_observation_repository",
    "build_pipeline",
    "build_video_intelligence",
    "demo_mission_recording",
    "demo_observations",
    "schema_version_of",
]

LATEST_SCHEMA_VERSION = LATEST_VERSION


def build_observation_repository(
    settings: Settings | None = None, database_path: str | None = None
) -> ObservationRepository:
    settings = settings or Settings()
    return SQLiteObservationRepository(
        database_path or settings.database_path, visit_gap_minutes=settings.visit_gap_minutes
    )


def build_pipeline(
    settings: Settings | None = None,
    rule_config: RuleConfig = DEFAULT,
    database_path: str | None = None,
    reader: ObservationReader = read_observation,
) -> SecurityPipeline:
    """A fully wired pipeline. `database_path` overrides the configured path."""
    settings = settings or Settings()
    return SecurityPipeline(
        reader=reader,
        observations=build_observation_repository(settings, database_path),
        incidents=IncidentManager(
            close_after_minutes=settings.incident_close_after_minutes,
            hazard_close_after_minutes=settings.hazard_close_after_minutes,
        ),
        rule_config=rule_config,
    )


def build_demo_pipeline(
    settings: Settings | None = None, rule_config: RuleConfig = DEFAULT
) -> SecurityPipeline:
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
    _closed: bool = field(default=False, repr=False, compare=False)

    @property
    def is_persistent(self) -> bool:
        return self.database_path != IN_MEMORY_DATABASE

    def load_demo_mission(self) -> ImportReport:
        """Import the SIMULATED demo mission. Repeatable: a second load writes nothing new."""
        return self.ingestion.import_recording(demo_mission_recording(), self.settings.telemetry_tolerance)

    def load_scripted_mission(self) -> ImportReport:
        """Import the scripted day as an explicit SIMULATED mission (D5). Repeatable: a
        second load writes nothing new. The session replay in the dashboard is unchanged."""
        return self.ingestion.import_recording(
            scripted_mission_recording(), self.settings.telemetry_tolerance
        )

    def remove_demo_mission(self) -> bool:
        """Delete only the simulated demo mission (real missions are protected)."""
        return self.ingestion.remove_simulated_mission(DEMO_MISSION_ID)

    def check_database(self) -> bool:
        """Readiness: True if the mission store answers a trivial query."""
        return self._database.is_available()

    def close(self) -> None:
        """Release this store's database (a shared Turso connection stays open for its other users)."""
        if not self._closed:
            self._closed = True
            _release_database(self._database)


def build_video_intelligence(
    settings: Settings | None = None, database_path: str | None = None, *, worker: bool = False
) -> VideoIntelligence:
    """Mission, frame and telemetry use cases over the configured database.

    Turso when both TURSO_* settings are present (shared, see ``_SharedTurso``), else SQLite at
    ``settings.database_path``. An explicit `database_path` always means SQLite at that path.
    """
    settings = settings or Settings()
    db: SQLiteDatabase
    if worker:
        if database_path is not None or not settings.is_persistent:
            raise ConfigurationError("Workers require the configured persistent evidence store.")
        if settings.uses_turso:
            remote = TursoDatabase(settings.turso_database_url or "", settings.turso_auth_token or "",
                                   provision=False)
            path, db = remote.path, cast(SQLiteDatabase, remote)
        else:
            path = settings.database_path
            db = SQLiteDatabase(path, read_only=True)
            if db.scalar("PRAGMA user_version") != LATEST_VERSION:
                db.close()
                raise ConfigurationError("Worker requires the current evidence schema.")
    else:
        path, db = _open_configured_database(settings, database_path)
    repos = (
        SQLiteMissionRepository(db),
        SQLiteVideoFrameRepository(db),
        SQLiteTelemetryRepository(db),
        SQLiteCorrelationRepository(db),
    )
    return VideoIntelligence(MissionIngestion(*repos), MissionQueries(*repos), settings, path, db)


class _SharedTurso:
    """One Turso adapter per database and token for the whole process, reference counted.

    The mission store and the review store (and every dashboard session) use the same
    adapter, so they see the same data over one connection. A store releases it instead of
    closing it; the connection closes only when the last store using it is released, so
    closing one store can never close a connection another store is still using.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._open: dict[str, tuple[TursoDatabase, int]] = {}

    @staticmethod
    def _key(url: str, token: str) -> str:
        return hashlib.sha256(f"{url}\n{token}".encode()).hexdigest()  # the token is not kept as a key

    def acquire(self, url: str, token: str) -> TursoDatabase:
        key = self._key(url, token)
        with self._lock:
            db, users = self._open.get(key) or (TursoDatabase(url, token), 0)
            self._open[key] = (db, users + 1)
            return db

    def release(self, db: object) -> bool:
        """True if `db` is a shared adapter (released, and closed by its last user)."""
        with self._lock:
            for key, (shared, users) in self._open.items():
                if shared is db:
                    if users > 1:
                        self._open[key] = (shared, users - 1)
                    else:
                        del self._open[key]
                        shared.close()
                    return True
        return False

    def users(self, db: object) -> int:
        with self._lock:
            return next((users for shared, users in self._open.values() if shared is db), 0)


_SHARED_TURSO = _SharedTurso()


def _open_configured_database(
    settings: Settings, database_path: str | None = None
) -> tuple[str, SQLiteDatabase]:
    """An explicit path (tests, local overrides) is SQLite; otherwise the configured backend
    (``AEGIS_DATABASE_BACKEND``; unset: Turso when its credentials are present, else SQLite).
    A Turso failure is raised, never answered with SQLite: data must not go to the wrong store.

    The repositories are typed against ``SQLiteDatabase``. ``TursoDatabase`` provides the same
    surface (write/query/scalar/now_iso/is_available/close, a sqlite3-like transaction handle and
    sqlite3 error types); tests/integration/database/test_turso_adapter.py runs the repositories
    over it to check that, so the cast below states a tested contract.
    """
    if database_path is None and settings.uses_turso:
        url, token = settings.turso_database_url, settings.turso_auth_token
        if not url or not token:  # Settings validates this; never reached
            raise ConfigurationError("Turso storage needs TURSO_DATABASE_URL and TURSO_AUTH_TOKEN")
        turso = _SHARED_TURSO.acquire(url, token)
        return turso.path, cast(SQLiteDatabase, turso)
    path = database_path or settings.database_path
    return path, SQLiteDatabase(path)


def _release_database(db: SQLiteDatabase) -> None:
    if not _SHARED_TURSO.release(db):
        db.close()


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
    """Incident review use cases over the configured database (Turso: shared with the mission store)."""

    service: IncidentReviewService
    database_path: str
    _database: SQLiteDatabase
    _closed: bool = field(default=False, repr=False, compare=False)

    @property
    def is_persistent(self) -> bool:
        return self.database_path != IN_MEMORY_DATABASE

    def close(self) -> None:
        """Release this store's database (a shared Turso connection stays open for its other users)."""
        if not self._closed:
            self._closed = True
            _release_database(self._database)


def build_incident_reviews(
    settings: Settings | None = None, database_path: str | None = None
) -> IncidentReviews:
    """Review status, notes and audit trail in the configured database (as ``build_video_intelligence``).

    With Turso this is the SAME adapter the mission store uses. With ``:memory:`` the store
    lives as long as this object (one dashboard session). `database_path` overrides the setting.
    """
    settings = settings or Settings()
    path, db = _open_configured_database(settings, database_path)
    return IncidentReviews(
        IncidentReviewService(SQLiteIncidentReviewRepository(db), incident_exists=_stored_incident_check(db)),
        path,
        db,
    )


def _stored_incident_check(db: SQLiteDatabase) -> Callable[[str], bool]:
    """Review writes by mission-incident ID need a stored incident (session keys are unaffected)."""
    evidence = SQLiteEvidenceRepository(db)
    return lambda reference: evidence.exists(EvidenceKind.INCIDENT, reference)


# ---------------------------------------------------------------- evidence read side
def build_evidence_service(video: VideoIntelligence) -> EvidenceService:
    """The read-only evidence service over the same connection as a mission store.

    The API uses it now; the dashboard (after separate approval) and agent tools
    (Phase 3) use the same service, so every reader sees the same evidence.
    """
    db = video._database
    return EvidenceService(
        SQLiteMissionRepository(db),
        SQLiteVideoFrameRepository(db),
        SQLiteTelemetryRepository(db),
        SQLiteCorrelationRepository(db),
        SQLiteEvidenceRepository(db),
        SQLiteIncidentReviewRepository(db),
    )


class StoredReviewActivity:
    """Read-only view of the stored incident reviews: recent audit events and status counts.

    It wraps the review repository over a mission store's connection and exposes no write
    method, so a caller holding it cannot change a stored review.
    """

    def __init__(self, video: VideoIntelligence) -> None:
        self._repository = SQLiteIncidentReviewRepository(video._database)
        self.database_path = video.database_path
        self.is_persistent = video.is_persistent

    def recent_activity(self, limit: int = 20) -> list[AuditEvent]:
        return self._repository.recent_audit(limit)

    def status_counts(self) -> dict[ReviewStatus, int]:
        return self._repository.status_counts()


# ---------------------------------------------------------------- mission security analysis
def _scratch_sighting_memory(visit_gap_minutes: int) -> ObservationRepository:
    """A new, empty, in-memory event memory for one analysis run (never the configured file)."""
    return SQLiteObservationRepository(IN_MEMORY_DATABASE, visit_gap_minutes=visit_gap_minutes)


def build_mission_analysis(video: VideoIntelligence, rule_config: RuleConfig = DEFAULT) -> MissionAnalysis:
    """Mission security analysis over the same connection as a mission store.

    Detections come from the keyword reader; incident and memory settings from the
    store's settings. All of them are part of the stored configuration fingerprint.
    """
    s = video.settings
    db = video._database
    return MissionAnalysis(
        SQLiteMissionRepository(db),
        SQLiteVideoFrameRepository(db),
        SQLiteTelemetryRepository(db),
        SQLiteCorrelationRepository(db),
        SQLiteMissionAnalysisRepository(db),
        read_camera_text,
        _scratch_sighting_memory,
        AnalysisSettings(
            rule_config=rule_config,
            reader="keyword",
            close_after_minutes=s.incident_close_after_minutes,
            hazard_close_after_minutes=s.hazard_close_after_minutes,
            visit_gap_minutes=s.visit_gap_minutes,
        ),
    )


# ---------------------------------------------------------------- LLM security analyst
def build_chat_model(settings: Settings | None = None) -> ChatModel:
    """The configured chat model. LLMUnavailableError when the analyst is disabled.

    ``AEGIS_LLM_PROVIDER``: ``ollama`` (default) = Ollama's native chat API, a local Ollama for
    development or any remotely reachable Ollama-compatible endpoint (AEGIS_OLLAMA_BASE_URL,
    optional AEGIS_OLLAMA_API_KEY); ``groq`` = Groq's hosted chat completions API (GROQ_API_KEY,
    AEGIS_GROQ_MODEL, AEGIS_GROQ_BASE_URL); ``gemini`` = Google's Gemini API (GEMINI_API_KEY,
    AEGIS_GEMINI_MODEL); ``none`` = disabled. For ``groq`` and ``gemini`` the other cloud provider
    named by AEGIS_LLM_FALLBACK (default ``gemini``) takes over automatically on a rate limit,
    quota or outage (``FallbackChatModel``); AEGIS_LLM_FALLBACK=none gives the single adapter.
    A missing key is reported by ``status()`` and by each ``chat()`` call, not here.
    """
    s = settings or Settings.from_env()
    if s.llm_provider == "none":
        raise LLMUnavailableError("The AI analyst is disabled (AEGIS_LLM_PROVIDER=none).")
    if s.llm_provider in CLOUD_PROVIDERS:
        fallback = s.llm_fallback if s.llm_fallback not in ("none", s.llm_provider) else None
        if fallback is None:
            return _cloud_provider(s, s.llm_provider, in_chain=False).model
        chain = [_cloud_provider(s, name, in_chain=True) for name in (s.llm_provider, fallback)]
        return FallbackChatModel(chain)
    return OllamaChatModel(
        s.ollama_base_url,
        s.ollama_model,
        timeout_seconds=s.llm_timeout_seconds,
        max_tokens=s.llm_max_tokens,
        temperature=s.llm_temperature,
        context_tokens=s.llm_context_tokens,
        api_key=s.ollama_api_key,
    )


CLOUD_PROVIDERS = ("groq", "gemini")


def _cloud_provider(s: Settings, name: str, *, in_chain: bool) -> Provider:
    if name == "groq":
        # In a chain with a usable fallback, a rate limit switches provider at once instead of waiting.
        wait = 0.0 if in_chain and s.gemini_api_key else MAX_RATE_LIMIT_WAIT_SECONDS
        if s.analyst_profile == "compact-v1":
            wait = -1.0  # each retry must obtain a new shared reservation
        groq = GroqChatModel(
            s.groq_api_key,
            s.groq_model,
            base_url=s.groq_base_url,
            timeout_seconds=s.llm_timeout_seconds,
            max_tokens=s.llm_max_tokens,
            temperature=s.llm_temperature,
            rate_limit_wait_seconds=wait,
        )
        return Provider("groq", "Groq", groq, groq.configured, "GROQ_API_KEY")
    gemini = GeminiChatModel(
        s.gemini_api_key,
        s.gemini_model,
        timeout_seconds=s.llm_timeout_seconds,
        max_tokens=s.llm_max_tokens,
        temperature=s.llm_temperature,
    )
    return Provider("gemini", "Gemini", gemini, gemini.configured, "GEMINI_API_KEY")


def build_analyst_tools(video: VideoIntelligence) -> AnalystTools:
    """The nine read-only evidence tools over the store's application services."""
    return AnalystTools(video.queries, build_evidence_service(video))


def build_analyst(
    video: VideoIntelligence, model: ChatModel | None = None, *, pending: Pending | None = None
) -> InvestigationAgent:
    """The bounded investigation agent over a mission store and the configured (or given) model.

    With a provider chain (e.g. Groq then Gemini), the fallback provider is also the agent's
    finalizer: it may write the final answer from the already retrieved evidence when the
    primary cannot generate the structured answer even on a simpler retry. It never runs tools.
    ``pending``: the process's store of interrupted investigations (the API keeps one), so an
    investigation no model could finish can be resumed without re-running its tools.
    """
    chat = model or build_chat_model(video.settings)
    if video.settings.analyst_profile == "compact-v1" and video.settings.llm_provider in CLOUD_PROVIDERS:
        from aegis.bootstrap.history import Journal
        from aegis.bootstrap.inference_quota import SharedAdmission

        if video.settings.llm_provider != "groq" or video.settings.groq_model != "openai/gpt-oss-120b":
            raise ConfigurationError("Compact cloud gate requires Groq GPT-OSS 120B.")
        if video.settings.groq_base_url != "https://api.groq.com/openai/v1":
            raise ConfigurationError("Compact cloud gate requires the official Groq endpoint.")
        chat = SharedAdmission(Journal.configured(video.settings), chat)
    finalizer = chat.fallback_model if isinstance(chat, FallbackChatModel) else None
    settings = video.settings
    limits = Limits(
        timeout=settings.llm_timeout_seconds,
        final_output=settings.llm_max_tokens,
        output_tokens=4 * (256 + 512) + 4 * (settings.llm_max_tokens + 512),
        final_input=settings.llm_context_tokens,
        input_tokens=8 * settings.llm_context_tokens,
    )
    agent_type = InvestigationAgent
    if settings.analyst_profile == "compact-v1":
        from aegis.application.analyst.compact import CompactAgent

        agent_type = CompactAgent
    return agent_type(
        chat, build_analyst_tools(video), finalizer=finalizer, pending=pending, limits=limits
    )
