"""Component status for the dashboard, composed from the application's status probes.

Probed components are checked on every render (so Refresh shows the current state);
declared ones are facts about this build and are labelled as such by the UI.
"""
from __future__ import annotations

from aegis.application.system_status import ComponentState, ComponentStatus, declared, probe
from aegis.domain.llm import ModelStatus
from aegis.interfaces.dashboard.context import DashboardContext
from aegis.interfaces.dashboard.formatting import ts_short
from aegis.interfaces.dashboard.state import llm_status, review_store, reviews, stored_reviews, video_store


def storage_label(path: str, persistent: bool) -> str:
    return f"SQLite file {path}" if persistent else "in-memory SQLite (this browser session only)"


def pipeline_status(ctx: DashboardContext) -> ComponentStatus:
    def check() -> tuple[ComponentState, str]:
        n = len(ctx.pipeline.frames)
        if n == 0:
            return ComponentState.SIMULATED, ("No observations in this session. Load the scripted day or send "
                                              "an observation from the sidebar.")
        return ComponentState.SIMULATED, (f"{n} scripted observation(s) processed in this session; "
                                          f"last at {ts_short(ctx.last.timestamp) if ctx.last else '—'}.")
    return probe("Observation pipeline", check)


def mission_store_status() -> ComponentStatus:
    def check() -> tuple[ComponentState, str]:
        store = video_store()
        if not store.check_database():
            return ComponentState.ERROR, "The mission database did not answer a test query."
        total = store.queries.list_missions(limit=1).total
        return ComponentState.CONNECTED, (f"{total} mission(s) stored · "
                                          f"{storage_label(store.database_path, store.is_persistent)}.")
    return probe("Mission store", check)


def review_store_status() -> ComponentStatus:
    """Reviews stored in the configured database: read only in this build."""
    def check() -> tuple[ComponentState, str]:
        store = stored_reviews()
        reviewed = sum(store.status_counts().values())
        return ComponentState.CONNECTED, (f"{reviewed} stored incident review(s), read only in this build · "
                                          f"{storage_label(store.database_path, store.is_persistent)}.")
    return probe("Stored reviews (read only)", check)


def simulation_review_status() -> ComponentStatus:
    """Reviews of the scripted session incidents: in memory, this browser session only."""
    def check() -> tuple[ComponentState, str]:
        review_store()
        reviewed = sum(reviews().status_counts().values())
        return ComponentState.SIMULATED, (f"{reviewed} scripted incident(s) reviewed in this session · held in "
                                          "memory, never written to the database.")
    return probe("Simulation reviews (this session)", check)


DRONE_LINK = declared("Drone link", ComponentState.OFFLINE,
                      "No drone telemetry or control connection exists in this build.")
VISION = declared("Video / computer vision", ComponentState.OFFLINE,
                  "Frames are stored text descriptions. No video decoder or vision model is connected.")


PROVIDER_LABEL = {"ollama": "Ollama", "groq": "Groq", "gemini": "Gemini", "none": "none"}
KEY_ENV = {"groq": "GROQ_API_KEY", "gemini": "GEMINI_API_KEY"}


def provider_label(provider: str) -> str:
    return PROVIDER_LABEL.get(provider, provider)


def fallback_summary(s: ModelStatus) -> str | None:
    """One line on the automatic fallback provider: availability, key set or not (never the key),
    native function calling. None when there is no fallback."""
    f = s.fallback
    if f is None:
        return None
    head = f"Fallback: {provider_label(f.provider)} · {f.model}"
    if not f.configured:
        return f"{head} — not configured ({KEY_ENV.get(f.provider, 'API key')} is not set)."
    tools = {True: "native function calling", False: "no function calling", None: "function calling unverified"}
    state = "ready" if f.ready else ("unreachable" if not f.reachable else "not available")
    return f"{head} — {state}; key set (hidden); {tools[f.supports_tools]}."


def llm_component() -> ComponentStatus:
    """The AI analyst's language model, probed (cached for a minute): never assumed connected."""
    def check() -> tuple[ComponentState, str]:
        s = llm_status()
        extra = " ".join(x for x in (s.notice, fallback_summary(s)) if x)
        extra = f" {extra}" if extra else ""
        if not s.configured:
            return ComponentState.NOT_CONFIGURED, f"{s.detail} The copilot is deterministic and unaffected.{extra}"
        if s.ready:
            tools = "declares tool calling" if s.supports_tools else "tool calling unverified"
            return ComponentState.CONNECTED, (f"{provider_label(s.provider)} · {s.model} at {s.endpoint}: reachable, "
                                              f"installed, {tools}. Used only by the AI analyst.{extra}")
        if not s.reachable:
            return ComponentState.OFFLINE, f"{s.detail}{extra}"
        return ComponentState.ERROR, f"{s.detail}{extra}"
    return probe("LLM provider · AI analyst", check)


def llm_chip() -> tuple[str, str]:
    """Header chip text and tooltip for the language model status."""
    s = llm_status()
    if not s.configured:
        return "LLM · NOT CONFIGURED", s.detail
    if s.ready:
        extra = " ".join(x for x in (s.notice, fallback_summary(s)) if x)
        return f"LLM · {s.model}", (f"{provider_label(s.provider)}: connected to {s.endpoint}; used only by the "
                                    f"AI analyst. {extra}").strip()
    return "LLM · UNAVAILABLE", s.detail
ALERT_DELIVERY = declared("External alert delivery", ComponentState.OFFLINE,
                          "Notifications are recorded in the dashboard only; no SMS, e-mail or pager is sent.")


def platform_status(ctx: DashboardContext) -> list[ComponentStatus]:
    return [pipeline_status(ctx), mission_store_status(), review_store_status(), simulation_review_status(),
            DRONE_LINK, VISION, llm_component(), ALERT_DELIVERY]
