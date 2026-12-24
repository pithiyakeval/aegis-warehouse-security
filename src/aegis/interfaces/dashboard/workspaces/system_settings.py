"""System settings: real configuration values, database status, versions and simulation controls.

Only AEGIS settings (the ``Settings`` object) are displayed. No other environment
variable is read or shown, so secrets, tokens and credentials never reach the page.
"""
from __future__ import annotations

import platform
from dataclasses import fields
from importlib.metadata import PackageNotFoundError, version

import pandas as pd
import streamlit as st

from aegis.application.system_status import ComponentState, probe
from aegis.bootstrap.container import LATEST_SCHEMA_VERSION, schema_version_of
from aegis.core.config import Settings
from aegis.domain.security_rules.entities import DEFAULT
from aegis.interfaces.dashboard.components.cards import metric, notice, section, status_tile
from aegis.interfaces.dashboard.components.tables import show_table
from aegis.interfaces.dashboard.context import DashboardContext
from aegis.interfaces.dashboard.health import (
    ALERT_DELIVERY,
    DRONE_LINK,
    VISION,
    llm_component,
    mission_store_status,
    review_store_status,
    simulation_review_status,
    storage_label,
)
from aegis.interfaces.dashboard.state import (
    empty_pipeline,
    full_day_pipeline,
    settings,
    ss,
    swap_pipeline,
    video_store,
)

ENV_NAME = {"environment": "AEGIS_ENV", "log_level": "AEGIS_LOG_LEVEL", "database_path": "AEGIS_DATABASE_PATH",
            "database_backend": "AEGIS_DATABASE_BACKEND",
            "turso_database_url": "TURSO_DATABASE_URL", "turso_auth_token": "TURSO_AUTH_TOKEN",
            "visit_gap_minutes": "AEGIS_VISIT_GAP_MINUTES",
            "incident_close_after_minutes": "AEGIS_INCIDENT_CLOSE_AFTER_MINUTES",
            "hazard_close_after_minutes": "AEGIS_HAZARD_CLOSE_AFTER_MINUTES",
            "telemetry_tolerance_seconds": "AEGIS_TELEMETRY_TOLERANCE_SECONDS",
            "api_host": "AEGIS_API_HOST", "api_port": "AEGIS_API_PORT", "api_cors_origins": "AEGIS_API_CORS_ORIGINS",
            "api_key": "AEGIS_API_KEY", "api_read_key": "AEGIS_API_READ_KEY",
            "api_rate_limit_per_minute": "AEGIS_API_RATE_LIMIT_PER_MINUTE",
            "api_analyst_rate_limit_per_minute": "AEGIS_API_ANALYST_RATE_LIMIT_PER_MINUTE",
            "llm_provider": "AEGIS_LLM_PROVIDER", "ollama_base_url": "AEGIS_OLLAMA_BASE_URL",
            "ollama_model": "AEGIS_OLLAMA_MODEL", "ollama_api_key": "AEGIS_OLLAMA_API_KEY",
            "groq_api_key": "GROQ_API_KEY", "groq_model": "AEGIS_GROQ_MODEL", "groq_base_url": "AEGIS_GROQ_BASE_URL",
            "gemini_api_key": "GEMINI_API_KEY", "gemini_model": "AEGIS_GEMINI_MODEL",
            "llm_fallback": "AEGIS_LLM_FALLBACK",
            "analyst_profile": "AEGIS_ANALYST_PROFILE",
            "llm_timeout_seconds": "AEGIS_LLM_TIMEOUT_SECONDS", "llm_max_tokens": "AEGIS_LLM_MAX_TOKENS",
            "llm_temperature": "AEGIS_LLM_TEMPERATURE", "llm_context_tokens": "AEGIS_LLM_CONTEXT_TOKENS"}


def _version(package: str) -> str:
    try:
        return version(package)
    except PackageNotFoundError:
        return "not installed as a package"


def configuration_rows(current: Settings) -> pd.DataFrame:
    defaults = Settings()
    rows = []
    for f in fields(Settings):
        value = getattr(current, f.name)
        if not f.repr:                                   # secrets: show only whether they are set
            shown = "set (hidden)" if value else "not set"
        else:
            shown = ", ".join(map(str, value)) if isinstance(value, tuple | list) else str(value)
        rows.append({"Setting": f.name, "Environment variable": ENV_NAME.get(f.name, "—"), "Value": shown,
                     "Source": "default" if value == getattr(defaults, f.name) else "environment"})
    return pd.DataFrame(rows)


def reload_day() -> None:
    swap_pipeline(full_day_pipeline())
    ss.flash = "Scripted day reloaded with the current rule thresholds"


def reset_session() -> None:
    swap_pipeline(empty_pipeline())
    ss.flash = "Session observations cleared (stored missions and reviews are not affected)"


def render(ctx: DashboardContext) -> None:
    notice("AEGIS is running on scripted observations. Do not use this prototype as a live security or emergency "
           "dispatch system.", kind="warn", label="SIMULATED")
    current = settings()
    section("Configuration", "Values in effect for this session (read from AEGIS_* environment variables)")
    show_table(configuration_rows(current))
    st.caption("Only AEGIS settings are shown. Restart the dashboard after changing an environment variable.")

    section("Database", "The configured SQLite database for missions and incident reviews")
    store = video_store()

    def schema() -> tuple[ComponentState, str]:
        found = schema_version_of(store)
        state = ComponentState.CONNECTED if found == LATEST_SCHEMA_VERSION else ComponentState.ERROR
        return state, f"Schema version {found} (this build expects {LATEST_SCHEMA_VERSION})."

    tiles = [mission_store_status(), review_store_status(), simulation_review_status(),
             probe("Database schema", schema)]
    for col, tile in zip(st.columns(4), tiles, strict=True):
        with col:
            status_tile(tile)
    st.caption(f"Missions and stored reviews: {storage_label(store.database_path, store.is_persistent)} "
               "(stored reviews are read only in this build) · reviews of scripted session incidents: in memory "
               "for this browser session only · observations, rule hits and incidents of the scripted day are "
               "always held in memory for this session.")

    section("Integrations", "Drone, vision and alert delivery are declared facts (none exists); the LLM is probed")
    for col, tile in zip(st.columns(4), (DRONE_LINK, VISION, llm_component(), ALERT_DELIVERY), strict=True):
        with col:
            status_tile(tile)

    left, right = st.columns(2)
    with left:
        section("Rule thresholds", "Edit in the sidebar under Rule thresholds, then apply")
        c = st.columns(3)
        with c[0]:
            metric("Loitering limit", f'{ss.get("cfg_loiter", DEFAULT.loiter_minutes)} min')
        with c[1]:
            metric("Low battery", f'< {ss.get("cfg_battery", DEFAULT.battery_low_pct)}%')
        with c[2]:
            metric("Night window", f'{ss.get("cfg_night_start", DEFAULT.night_start_hour):02d}:00–'
                                   f'{ss.get("cfg_night_end", DEFAULT.night_end_hour):02d}:00')
    with right:
        section("Versions", "Running software")
        c = st.columns(3)
        with c[0]:
            metric("AEGIS", _version("aegis"))
        with c[1]:
            metric("Streamlit", _version("streamlit"))
        with c[2]:
            metric("Python", platform.python_version())

    section("Simulation controls", "Affect only this session's in-memory observations")
    a, b, _ = st.columns([1, 1, 2])
    a.button("Reload scripted day", type="primary", width="stretch", key="settings_full", on_click=reload_day)
    b.button("Reset session data", width="stretch", key="settings_reset", on_click=reset_session)
    st.caption("User accounts, role-based access and authentication are not implemented. Operator names in the "
               "review audit trail are self-declared.")
