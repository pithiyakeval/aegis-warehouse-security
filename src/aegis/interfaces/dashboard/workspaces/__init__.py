"""One module per dashboard workspace; ``RENDERERS`` maps workspace titles to them.

This folder must not be named ``pages``: Streamlit would auto-discover it and list
every module as a separate (blank) page script.
"""
from __future__ import annotations

from collections.abc import Callable

from aegis.interfaces.dashboard.context import DashboardContext
from aegis.interfaces.dashboard.workspaces import (
    ai_agents,
    ai_analyst,
    ai_copilot,
    analytics,
    command_center,
    event_explorer,
    incident_center,
    incident_intelligence,
    live_operations,
    overview,
    system_settings,
    video_intelligence,
    warehouse_map,
)

RENDERERS: dict[str, Callable[[DashboardContext], None]] = {
    "Overview": overview.render,
    "Video intelligence": video_intelligence.render,
    "Incident intelligence": incident_intelligence.render,
    "AI analyst": ai_analyst.render,
    "System settings": system_settings.render,
    "AI agents": ai_agents.render,
    "Command center": command_center.render,
    "Live operations": live_operations.render,
    "Warehouse map": warehouse_map.render,
    "Incident center": incident_center.render,
    "Event explorer": event_explorer.render,
    "AI copilot": ai_copilot.render,
    "Analytics": analytics.render,
}
