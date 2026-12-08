"""Component status for the dashboard, composed from the application's status probes.

Probed components are checked on every render (so Refresh shows the current state);
declared ones are facts about this build and are labelled as such by the UI.
"""
from __future__ import annotations

from aegis.application.system_status import ComponentState, ComponentStatus, declared, probe
from aegis.interfaces.dashboard.context import DashboardContext
from aegis.interfaces.dashboard.formatting import ts_short
from aegis.interfaces.dashboard.state import review_store, reviews, video_store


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
    def check() -> tuple[ComponentState, str]:
        store = review_store()
        reviewed = sum(reviews().status_counts().values())
        return ComponentState.CONNECTED, (f"{reviewed} incident(s) with a human review · "
                                          f"{storage_label(store.database_path, store.is_persistent)}.")
    return probe("Incident review store", check)


DRONE_LINK = declared("Drone link", ComponentState.OFFLINE,
                      "No drone telemetry or control connection exists in this build.")
VISION = declared("Video / computer vision", ComponentState.OFFLINE,
                  "Frames are stored text descriptions. No video decoder or vision model is connected.")
LLM = declared("LLM provider", ComponentState.NOT_CONFIGURED,
               "The copilot is deterministic keyword retrieval. No LLM provider settings exist in this build.")
ALERT_DELIVERY = declared("External alert delivery", ComponentState.OFFLINE,
                          "Notifications are recorded in the dashboard only; no SMS, e-mail or pager is sent.")


def platform_status(ctx: DashboardContext) -> list[ComponentStatus]:
    return [pipeline_status(ctx), mission_store_status(), review_store_status(),
            DRONE_LINK, VISION, LLM, ALERT_DELIVERY]
