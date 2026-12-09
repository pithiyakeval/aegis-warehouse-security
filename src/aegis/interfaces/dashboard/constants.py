"""Presentation constants: workspaces, colours and copy for the dashboard."""
from __future__ import annotations

from dataclasses import dataclass

from aegis.domain.locations import location_codes, location_names


@dataclass(frozen=True)
class Workspace:
    title: str
    icon: str            # Material Symbols name, rendered by st.navigation
    url_path: str
    summary: str


# Sidebar sections, in display order. The first workspace is the landing page.
NAVIGATION: dict[str, tuple[Workspace, ...]] = {
    "Operations": (
        Workspace("Overview", ":material/space_dashboard:", "overview",
                  "Platform status, missions, incidents and recent activity"),
        Workspace("Command center", ":material/radar:", "command-center",
                  "Operational KPIs with drill-down filters and the priority queue"),
        Workspace("Live operations", ":material/monitor_heart:", "live-operations",
                  "Component and mission status with the observation and notification streams"),
        Workspace("Warehouse map", ":material/map:", "warehouse-map",
                  "Schematic site map with event and incident markers per zone"),
    ),
    "Investigation": (
        Workspace("Incident center", ":material/report:", "incident-center",
                  "Incident evidence, human review status, notes and audit history"),
        Workspace("Event explorer", ":material/manage_search:", "event-explorer",
                  "Search every processed observation and its rule hits"),
        Workspace("Video intelligence", ":material/videocam:", "video-intelligence",
                  "Stored drone missions: frames, telemetry correlation and frame search"),
    ),
    "Intelligence": (
        Workspace("AI analyst", ":material/psychology:", "ai-analyst",
                  "A language model investigates a stored mission with read-only evidence tools"),
        Workspace("AI copilot", ":material/forum:", "ai-copilot",
                  "Evidence-grounded questions over observations, incidents and missions"),
        Workspace("AI agents", ":material/account_tree:", "ai-agents",
                  "What each pipeline component does, its measured activity and actions"),
        Workspace("Analytics", ":material/insights:", "analytics",
                  "Trends and distributions computed from the current data"),
    ),
    "System": (
        Workspace("System settings", ":material/settings:", "system-settings",
                  "Configuration, database status and simulation controls"),
    ),
}
WORKSPACES: dict[str, Workspace] = {w.title: w for group in NAVIGATION.values() for w in group}
PAGES: tuple[str, ...] = tuple(WORKSPACES)

LOCATIONS = location_codes()
ZONE_NAME = location_names()
LEVELS = ("CRITICAL", "HIGH", "MEDIUM", "LOW")
LEVEL_COLOUR = {"CRITICAL": "#ff4d6a", "HIGH": "#ff9f43", "MEDIUM": "#ffd166",
                "LOW": "#4cc9f0", "Normal": "#5b6b85"}
LEVEL_ICON = {"CRITICAL": "🔥", "HIGH": "⚠️", "MEDIUM": "🔔", "LOW": "🛈"}
ACCENT = "#3ddcff"
OBJECT_TYPES = ("person", "vehicle", "animal", "smoke", "fire")
VIEW_TITLE = {"frames": "Observations", "detections": "Detections", "hits": "Rule hits",
              "incidents": "Incidents", "notifications": "Owner notifications"}
QUESTION_CHIPS = [("What was seen?", "What objects were in the video?"),
                  ("Vehicles yesterday", "Show all vehicles that entered yesterday"),
                  ("Suspicious at Gate A?", "Was there any suspicious activity near Gate A?"),
                  ("Midnight to 2 AM", "What happened between midnight and 2 AM?"),
                  ("Blue truck visits", "How many times did the blue truck come?"),
                  ("Stored missions", "Which missions are stored?"),
                  ("Frames with a person", "Show video frames with a person")]
