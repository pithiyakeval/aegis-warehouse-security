"""Presentation constants: workspaces, colours and copy for the dashboard."""
from __future__ import annotations

from dataclasses import dataclass

from aegis.domain.locations import location_codes, location_names
from aegis.interfaces.dashboard.styles.tokens import CHART_CATEGORICAL, COLOR, SEVERITY_COLOR


@dataclass(frozen=True)
class Workspace:
    title: str           # internal title: session key ``nav``, tests and callbacks use it (unchanged)
    icon: str            # Material Symbols name
    url_path: str        # unchanged URL path (deep links)
    summary: str
    label: str = ""      # what the navigation and page header show (defaults to the title)
    tags: tuple[str, ...] = ()   # provenance tags for the page header (see components.primitives)

    @property
    def display(self) -> str:
        return self.label or self.title


@dataclass(frozen=True)
class Planned:
    """A destination that is not built yet: shown disabled and labelled Planned, never a page."""

    label: str
    summary: str


_SIM = ("session", "simulated")

# Navigation groups, in display order. The first workspace is the landing page. Display labels
# changed in UI-1; internal titles, URL paths and widget keys did not.
NAVIGATION: dict[str, tuple[Workspace, ...]] = {
    "Operations": (
        Workspace("Overview", ":material/space_dashboard:", "overview",
                  "Platform status, stored missions, review activity and the session simulation",
                  label="Command", tags=("stored", "session")),
        Workspace("Video intelligence", ":material/flight:", "video-intelligence",
                  "Stored drone missions: frames, telemetry correlation and frame search",
                  label="Mission Control", tags=("stored",)),
        Workspace("Incident intelligence", ":material/policy:", "incident-intelligence",
                  "Stored mission incidents: queue, investigation timeline, evidence chain and review",
                  label="Incident Intelligence", tags=("stored", "read-only")),
    ),
    "Intelligence": (
        Workspace("AI analyst", ":material/psychology:", "ai-analyst",
                  "A language model investigates a stored mission with read-only evidence tools",
                  label="AI Analyst", tags=("stored", "model")),
    ),
    "Evaluation & System": (
        Workspace("System settings", ":material/settings:", "system-settings",
                  "Configuration, data stores, integrations and simulation controls",
                  label="System & Integrations"),
        Workspace("AI agents", ":material/account_tree:", "ai-agents",
                  "What each pipeline component does, its measured activity and the rule catalogue",
                  label="Component Register", tags=_SIM),
    ),
    "Simulation Lab": (
        Workspace("Command center", ":material/radar:", "command-center",
                  "Scripted session: KPIs with drill-down filters and the priority queue",
                  label="Scenario Console", tags=_SIM),
        Workspace("Live operations", ":material/monitor_heart:", "live-operations",
                  "Scripted session: component status with the observation and notification streams",
                  label="Session Streams", tags=_SIM),
        Workspace("Warehouse map", ":material/map:", "warehouse-map",
                  "Scripted session: schematic site map with event and incident markers per zone",
                  label="Site Map", tags=_SIM),
        Workspace("Incident center", ":material/report:", "incident-center",
                  "Scripted session incidents with a review held in this browser session only",
                  label="Session Incidents", tags=_SIM),
        Workspace("Event explorer", ":material/manage_search:", "event-explorer",
                  "Scripted session: search every processed observation and its rule hits",
                  label="Event Explorer", tags=_SIM),
        Workspace("AI copilot", ":material/forum:", "ai-copilot",
                  "Deterministic keyword lookup over the session and stored missions (no language model)",
                  label="Deterministic Lookup", tags=("session", "stored")),
        Workspace("Analytics", ":material/insights:", "analytics",
                  "Scripted session: trends and distributions computed from the current data",
                  label="Session Analytics", tags=_SIM),
    ),
}
WORKSPACES: dict[str, Workspace] = {w.title: w for group in NAVIGATION.values() for w in group}

# Destinations that do not exist yet. Shown disabled in the navigation, never as a page.
PLANNED: dict[str, tuple[Planned, ...]] = {
    "Intelligence": (
        Planned("Video Intelligence", "Drone video ingestion and video-to-JSON processing"),
        Planned("Investigation History", "Stored, resumable analyst investigations"),
    ),
    "Evaluation & System": (
        Planned("Agent Evaluations", "Agent reliability and performance measurement"),
    ),
}
PAGES: tuple[str, ...] = tuple(WORKSPACES)

LOCATIONS = location_codes()
ZONE_NAME = location_names()
LEVELS = ("CRITICAL", "HIGH", "MEDIUM", "LOW")
LEVEL_COLOUR = {**SEVERITY_COLOR, "Normal": COLOR["text-tertiary"]}
LEVEL_ICON = {"CRITICAL": "🔥", "HIGH": "⚠️", "MEDIUM": "🔔", "LOW": "🛈"}
ACCENT = CHART_CATEGORICAL[0]      # neutral series colour (amber is for interaction only)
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
