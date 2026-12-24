"""Dashboard session state: defaults, the current pipeline, stores and UI callbacks.

``st.session_state`` is local to one browser session. The observation pipeline is
always in memory (a scripted demo replay). The mission store uses the configured
database (Turso, or the SQLite file ``AEGIS_DATABASE_PATH``).

Reviews (UI-1):
- Reviews of the scripted session incidents (Incident center) go to an in-memory
  store that lives for this browser session only (``review_store``). They never
  reach the configured database.
- Reviews already stored in the configured database are read only, through
  ``stored_reviews`` (no write method) and the evidence reader.

Stored evidence for Incident Intelligence is read through ``evidence_reader``, a
per-session cache that is re-read only when the operator presses Refresh
(``refresh_data``) or a mission is changed from this session.

Navigation: ``ss.nav`` holds the workspace title. Writing a different title to it
(in a callback, or a test) asks ``app.py`` to switch to that workspace; the sidebar
links and the URL change the page directly. ``nav`` is None until the first render.
"""
from __future__ import annotations

import os
import time
from dataclasses import replace
from typing import Any, cast

import streamlit as st
from streamlit.errors import StreamlitSecretNotFoundError

from aegis.application.analyst import InvestigationAgent
from aegis.application.analyst.llm import ChatModel
from aegis.application.copilot import answer_question
from aegis.application.frame_insights import FrameInsights
from aegis.application.incident_review import IncidentReviewService
from aegis.application.ingestion import SecurityPipeline
from aegis.application.video import IngestOutcome
from aegis.bootstrap.container import (
    IncidentReviews,
    StoredReviewActivity,
    VideoIntelligence,
    build_analyst,
    build_chat_model,
    build_demo_pipeline,
    build_evidence_service,
    build_frame_insights,
    build_incident_reviews,
    build_video_intelligence,
    demo_observations,
)
from aegis.core.config import IN_MEMORY_DATABASE, Settings
from aegis.core.exceptions import AegisError, LLMUnavailableError
from aegis.domain.llm import ModelStatus
from aegis.domain.security_rules.entities import DEFAULT, RuleConfig
from aegis.interfaces.dashboard.constants import PAGES, VIEW_TITLE
from aegis.interfaces.dashboard.evidence_reader import EvidenceReader

ss = st.session_state

LLM_STATUS_TTL_SECONDS = 60       # the model status is re-probed at most once a minute per session

# Earlier page names -> current workspace titles (old browser sessions).
_RENAMED = {"Ask the brain": "AI copilot"}


def settings() -> Settings:
    if "settings" not in ss:
        # Streamlit Community Cloud stores credentials in st.secrets rather than
        # process environment variables. Environment values take precedence locally.
        config = dict(os.environ)
        try:
            for key, value in st.secrets.items():
                if isinstance(value, (str, int, float, bool)):
                    config.setdefault(key, str(value))
        except StreamlitSecretNotFoundError as exc:
            # Older Streamlit releases have no error_id for missing files.
            if getattr(exc, "error_id", None) not in (None, "no-secrets-found"):
                raise RuntimeError("Unable to load dashboard secrets.") from None
        except Exception:
            raise RuntimeError("Unable to load dashboard secrets.") from None
        ss.settings = Settings.from_env(config)
    return cast(Settings, ss.settings)


def rule_config_from_session() -> RuleConfig:
    """The rule thresholds chosen in the sidebar (defaults until changed)."""
    return replace(DEFAULT, loiter_minutes=ss.get("cfg_loiter", DEFAULT.loiter_minutes),
                   battery_low_pct=ss.get("cfg_battery", DEFAULT.battery_low_pct),
                   night_start_hour=ss.get("cfg_night_start", DEFAULT.night_start_hour),
                   night_end_hour=ss.get("cfg_night_end", DEFAULT.night_end_hour))


def empty_pipeline() -> SecurityPipeline:
    return build_demo_pipeline(settings(), rule_config_from_session())


def full_day_pipeline() -> SecurityPipeline:
    pipeline = empty_pipeline()
    pipeline.run(demo_observations())
    return pipeline


def init_session_state() -> None:
    """Initialise every key independently (idempotent; restored sessions may lack newer keys)."""
    if "pipeline" not in ss:
        ss.pipeline = full_day_pipeline()
    for key, default in (("answer", None), ("flash", None), ("history", []),
                         ("view", "incidents"), ("status", None), ("level", None),
                         ("loc", None), ("sel_inc", None), ("sel_event", None), ("nav", None),
                         ("operator", "")):
        if key not in ss:
            ss[key] = default
    # Re-assigning a widget key keeps its value when the widget's workspace is not on screen.
    ss.operator = ss.operator
    # ``nav`` stays None until the first render, so a fresh session opened at a
    # workspace URL (deep link, browser refresh) keeps that page instead of being
    # redirected to the default one.
    ss.nav = _RENAMED.get(ss.nav, ss.nav)
    if ss.nav is not None and ss.nav not in PAGES:
        ss.nav = None
    if ss.view not in VIEW_TITLE:
        ss.view = "incidents"


# ---------------------------------------------------------------- navigation
def navigate(page: str, **state: Any) -> None:
    """Callback: set the given session keys (e.g. target-page filters), then open `page`."""
    if page not in PAGES:
        raise ValueError(f"unknown workspace {page!r}")
    for key, value in state.items():
        ss[key] = value
    ss.nav = page


# ---------------------------------------------------------------- callbacks
def reset_filters() -> None:
    ss.view, ss.status, ss.level, ss.loc, ss.sel_inc = "incidents", None, None, None, None


def swap_pipeline(pipeline: SecurityPipeline) -> None:
    previous = ss.get("pipeline")
    ss.pipeline, ss.answer, ss.sel_event = pipeline, None, None
    if previous is not None and previous is not pipeline:
        previous.close()
    reset_filters()


def pick_view(view: str, status: str | None = None) -> None:
    ss.view, ss.status, ss.level = view, status, None


def pick_level(level: str) -> None:
    ss.level = None if ss.level == level else level
    if ss.view not in ("incidents", "notifications", "hits"):
        ss.view, ss.status = "incidents", None


def pick_loc(loc: str) -> None:
    ss.loc = None if ss.loc == loc else loc


def pick_incident(inc_id: int, go: bool = False) -> None:
    if go:
        ss.sel_inc, ss.nav = inc_id, "Incident center"
    else:
        ss.sel_inc = None if ss.sel_inc == inc_id else inc_id


def inspect_zone(place: str) -> None:
    """Warehouse map -> Command Center filtered to (or released from) one zone."""
    ss.loc = None if ss.loc == place else place
    ss.view = "incidents"
    ss.nav = "Command center"


def run_question(q: str) -> None:
    store = video_store()
    ss.answer = answer_question(ss.pipeline, q, missions=store.queries, frames=frame_insights())
    q = q.strip()
    if q:
        ss.history = [*[h for h in ss.history if h != q][-5:], q]


# ---------------------------------------------------------------- stores
def video_store() -> VideoIntelligence:
    """The mission store for this session (Turso when configured, else SQLite)."""
    if "video" not in ss:
        ss.video = build_video_intelligence(settings())
    return cast(VideoIntelligence, ss.video)


def frame_insights() -> FrameInsights:
    store = video_store()
    if ss.get("_insights_for") is not store:
        ss.insights, ss._insights_for = build_frame_insights(store), store
    return cast(FrameInsights, ss.insights)


def review_store() -> IncidentReviews:
    """The SIMULATION review store: reviews of the scripted session incidents, held in memory
    for this browser session only. It never opens the configured database, so nothing done
    in the Incident center can change a stored review."""
    if "reviews" not in ss:
        ss.reviews = build_incident_reviews(settings(), database_path=IN_MEMORY_DATABASE)
    return cast(IncidentReviews, ss.reviews)


def stored_reviews() -> StoredReviewActivity:
    """Reviews stored in the configured database: read only (recent activity and status counts)."""
    store = video_store()
    if ss.get("_stored_reviews_for") is not store:
        ss.stored_reviews, ss._stored_reviews_for = StoredReviewActivity(store), store
    return cast(StoredReviewActivity, ss.stored_reviews)


def evidence_reader() -> EvidenceReader:
    """The per-session cached reader of stored evidence (Incident Intelligence, status strip)."""
    store = video_store()
    if ss.get("_reader_for") is not store:
        ss.evidence_reader, ss._reader_for = EvidenceReader(build_evidence_service(store)), store
    return cast(EvidenceReader, ss.evidence_reader)


def invalidate_evidence() -> None:
    """Forget cached stored evidence (after Refresh, or after this session changed a mission)."""
    reader = ss.get("evidence_reader")
    if reader is not None:
        cast(EvidenceReader, reader).invalidate()


def refresh_data() -> None:
    """Refresh callback: re-read stored evidence and re-probe the analyst on this run."""
    invalidate_evidence()
    ss.pop("_llm_status", None)


def reviews() -> IncidentReviewService:
    return review_store().service


# ---------------------------------------------------------------- AI analyst (language model)
def chat_model() -> ChatModel:
    """The configured language model (a test may put a scripted fake in ``ss.chat_model``).

    Raises ``LLMUnavailableError`` when the analyst is disabled (``AEGIS_LLM_PROVIDER=none``).
    """
    override = ss.get("chat_model")
    if override is not None:
        return cast(ChatModel, override)
    return build_chat_model(settings())


def llm_status(refresh: bool = False) -> ModelStatus:
    """What is known about the model now: probed, cached for ``LLM_STATUS_TTL_SECONDS``."""
    cached = ss.get("_llm_status")
    if not refresh and cached is not None and time.monotonic() - cached[0] < LLM_STATUS_TTL_SECONDS:
        return cast(ModelStatus, cached[1])
    s = settings()
    try:
        status = chat_model().status()
    except LLMUnavailableError as exc:
        status = ModelStatus(provider=s.llm_provider, model=s.llm_model, endpoint="", configured=False,
                             reachable=False, model_available=False, supports_tools=False, detail=str(exc))
    ss._llm_status = (time.monotonic(), status)
    return status


def analyst() -> InvestigationAgent:
    return build_analyst(video_store(), chat_model())


def load_demo_mission() -> None:
    try:
        report = video_store().load_demo_mission()
    except AegisError as exc:
        ss.vi_error = str(exc)
        return
    invalidate_evidence()
    ss.vi_mission = report.mission.mission_id
    ss.flash = (f"Simulated demo mission loaded · {report.frames[IngestOutcome.INSERTED]} new frame(s), "
                f"{report.telemetry.inserted} new telemetry record(s)")


def remove_demo_mission() -> None:
    try:
        removed = video_store().remove_demo_mission()
    except AegisError as exc:
        ss.vi_error = str(exc)
        return
    invalidate_evidence()
    ss.pop("vi_mission", None)
    ss.flash = "Simulated demo mission removed" if removed else "No demo mission to remove"


def correlate_mission(mission_id: str) -> None:
    try:
        report = video_store().ingestion.correlate_mission(mission_id, settings().telemetry_tolerance)
    except AegisError as exc:
        ss.vi_error = str(exc)
        return
    invalidate_evidence()
    ss.flash = f"Telemetry correlation re-run for {report.frames} frame(s)"
