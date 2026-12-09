"""AI agents: what each pipeline component is, what it has measurably done, and what you can run.

AEGIS runs NO autonomous agents. The components below are deterministic code;
their activity figures are computed from the current session and stores. Planned
integrations are shown as not configured / offline, never as running.
"""
from __future__ import annotations

import pandas as pd
import streamlit as st

from aegis.application.analytics import rule_hit_counts
from aegis.application.system_status import ComponentState, ComponentStatus, declared
from aegis.domain.security_rules.engine import RULE_CATALOGUE
from aegis.interfaces.dashboard.components.cards import empty, notice, section, status_tile
from aegis.interfaces.dashboard.components.tables import show_table
from aegis.interfaces.dashboard.context import DashboardContext
from aegis.interfaces.dashboard.formatting import ts_short
from aegis.interfaces.dashboard.health import VISION, llm_component, mission_store_status
from aegis.interfaces.dashboard.services import execution_trace
from aegis.interfaces.dashboard.state import full_day_pipeline, navigate, ss, swap_pipeline


def rerun_day() -> None:
    swap_pipeline(full_day_pipeline())
    ss.flash = "Scripted day re-run through the pipeline with the current rule thresholds"


def _components(ctx: DashboardContext) -> list[ComponentStatus]:
    p = ctx.pipeline
    frames, stats = len(p.frames), ctx.stats
    last = f" Last run on the observation of {ts_short(ctx.last.timestamp)}." if ctx.last else ""
    detections = sum(len(f.parsed.detections) for f in p.frames)
    state = ComponentState.SIMULATED if frames else ComponentState.PENDING
    computed = [
        ComponentStatus("Perception · keyword reader", state,
                        f"Deterministic text parser. Read {frames} observation(s) into {detections} detection(s)."
                        + last, probed=True),
        ComponentStatus("Risk analysis · rules engine", state,
                        f"{len(RULE_CATALOGUE)} deterministic rules evaluated on {frames} observation(s); "
                        f"{stats['raw_rule_hits']} hit(s).", probed=True),
        ComponentStatus("Incident correlation", state,
                        f"Merged {stats['raw_rule_hits']} rule hit(s) into {stats['incidents']} incident(s) and "
                        f"{stats['notifications_sent']} owner notification(s).", probed=True),
        ComponentStatus("Copilot · deterministic retrieval", ComponentState.SIMULATED if ss.history else
                        ComponentState.PENDING,
                        f"Keyword question parser over stored records. {len(ss.history)} question(s) asked in "
                        "this session.", probed=True),
        mission_store_status(),
    ]
    return [*computed, llm_component(), VISION,
            declared("Autonomous agent runtime", ComponentState.NOT_CONFIGURED,
                     "Nothing runs on its own. The AI analyst is a bounded, operator-triggered loop of "
                     "read-only evidence tools; it changes no record and dispatches nothing.")]


def render(ctx: DashboardContext) -> None:
    notice("AEGIS runs <b>no autonomous agents</b>. The pipeline components are deterministic; activity "
           "figures are measured from the current session. The one language-model component, the <b>AI "
           "analyst</b>, answers an operator's question with read-only evidence tools (at most 4 rounds and 8 "
           "tool calls). Closing incidents, changing severity or dispatching stays a human decision.",
           kind="warn", label="HUMAN-REVIEWED")
    section("Components", "Measured activity (probed) and build capabilities (declared)")
    comps = _components(ctx)
    for start in range(0, len(comps), 4):
        for col, comp in zip(st.columns(4), comps[start:start + 4], strict=False):
            with col:
                status_tile(comp)

    section("Available actions", "Each runs a real operation")
    a, b, c, d = st.columns(4)
    a.button("Re-run the scripted day", key="ag_rerun", on_click=rerun_day, width="stretch",
             help="Rebuilds the in-memory pipeline from the scripted observations with the sidebar thresholds")
    b.button("Ask the AI analyst ↗", key="ag_copilot", on_click=navigate, args=("AI analyst",), width="stretch")
    c.button("Re-run telemetry correlation ↗", key="ag_correlate", on_click=navigate, args=("Video intelligence",),
             width="stretch", help="Correlation runs per mission in Video intelligence")
    d.button("Inspect rule hits ↗", key="ag_events", on_click=navigate, args=("Event explorer",),
             kwargs={"ev_type": "Rule hits"}, width="stretch")
    st.caption("To process a new observation, use “Send your own observation” in the sidebar.")

    section("Rule catalogue", "The deterministic rules and how often each fired in this session")
    hits = rule_hit_counts(ctx.pipeline)
    show_table(pd.DataFrame([{"Rule": f"#{r.rule_id}", "Name": r.name, "Level": r.level.name, "Checks": r.checks,
                              "Hits this session": hits.get(r.rule_id, 0)} for r in RULE_CATALOGUE]))

    section("Execution trace", "Pipeline stages per observation in this session, newest first")
    trace = execution_trace(ctx.pipeline)
    if not trace.empty:
        show_table(trace, height=400)
    else:
        empty("Re-run the scripted day or send an observation from the sidebar.",
              why="No observation has been processed in this session.")
