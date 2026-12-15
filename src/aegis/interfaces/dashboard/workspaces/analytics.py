"""Security analytics: distributions and trends computed from the current data (not predictive)."""
from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from aegis.application.analytics import detection_counts, incidents_by_hour
from aegis.interfaces.dashboard.components.cards import empty, metric, section
from aegis.interfaces.dashboard.components.charts import (
    activity_chart,
    bar_chart,
    incidents_over_time_chart,
    risk_donut,
    zone_incidents_chart,
)
from aegis.interfaces.dashboard.components.tables import show_table
from aegis.interfaces.dashboard.constants import ACCENT, LOCATIONS, OBJECT_TYPES
from aegis.interfaces.dashboard.context import DashboardContext
from aegis.interfaces.dashboard.formatting import inc_id
from aegis.interfaces.dashboard.services import event_rows, mission_rows
from aegis.interfaces.dashboard.state import video_store

NO_DATA = "Load the scripted day from the sidebar (or send an observation) to populate this chart."


def _chart(chart: Any, why: str) -> None:
    if chart is None:
        empty(NO_DATA, why=why)
    else:
        st.altair_chart(chart, width="stretch")


def render(ctx: DashboardContext) -> None:
    incidents, pipeline = ctx.incidents, ctx.pipeline
    ev = event_rows(pipeline)
    detections = detection_counts(pipeline)
    c = st.columns(5)
    for col, (label, value, note) in zip(c, (
            ("Observations", len(ev), "this session"), ("Detections", sum(detections.values()), "objects read"),
            ("Rule hits", ctx.stats["raw_rule_hits"], "before merging"), ("Incidents", len(incidents), "merged"),
            ("Open incidents", ctx.open_count, "automatic status")), strict=True):
        with col:
            metric(label, value, note)

    left, right = st.columns(2)
    with left:
        section("Incidents over time", "Incidents opened per hour, by severity")
        df = pd.DataFrame([{"Hour": h, "Level": lv.name, "Incidents": n} for h, lv, n in incidents_by_hour(incidents)])
        _chart(incidents_over_time_chart(df), "No incidents in this session.")
    with right:
        section("Severity distribution", "Current incidents by priority")
        _chart(risk_donut(incidents), "No incidents in this session.")

    left, right = st.columns(2)
    with left:
        section("Detection distribution", "Objects read from observations, by type")
        det_df = pd.DataFrame([{"Object type": t, "Detections": detections.get(t, 0)} for t in OBJECT_TYPES])
        _chart(bar_chart(det_df, "Object type", "Detections", ACCENT, sort=list(OBJECT_TYPES)),
               "No detections in this session.")
    with right:
        section("Incidents by location", "Incident count at each configured location")
        zone_df = pd.DataFrame([{"Location": p, "Incidents": sum(1 for i in incidents if i.location == p)}
                                for p in LOCATIONS])
        _chart(zone_incidents_chart(zone_df), "No incidents in this session.")

    section("Observation activity", "Processed observations per hour")
    if ev.empty:
        empty(NO_DATA, why="No observations in this session.")
    else:
        hourly = ev.copy()
        hourly["Hour"] = hourly["Timestamp"].dt.strftime("%d %b %H:00")
        _chart(activity_chart(hourly.groupby("Hour", as_index=False).size().rename(columns={"size": "Observations"})),
               "No observations in this session.")

    section("Mission statistics", "Stored missions: frames, telemetry and correlation quality")
    store = video_store()
    summaries = [s for m in store.queries.list_missions(limit=200).items
                 if (s := store.queries.get_mission(m.mission_id)) is not None]
    if summaries:
        show_table(mission_rows(summaries))
    else:
        empty("Load the simulated demo mission in Video intelligence, or point AEGIS_DATABASE_PATH at a database "
              "with missions.", why="No missions are stored.")

    section("Incident response", "Duration and evidence per incident")
    if incidents:
        show_table(pd.DataFrame([{
            "Incident": inc_id(i.id), "Severity": i.level.name, "Location": i.location,
            "Status": i.status.upper(), "Observations merged": i.observations,
            "Duration (min)": round(i.duration_minutes, 1), "Opened": i.opened_at.strftime("%d %b %H:%M"),
        } for i in sorted(incidents, key=lambda x: x.opened_at, reverse=True)]))
    else:
        empty(NO_DATA, why="No incidents in this session.")
