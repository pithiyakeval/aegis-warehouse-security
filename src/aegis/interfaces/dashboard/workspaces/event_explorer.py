"""Event explorer: search every processed observation, inspect its evidence, open its incidents.

Reads through ``aegis.application.events`` (observations, rule hits, notifications,
incidents citing them). Observation text is untrusted input: it is shown with
``st.text`` or in data tables, never as markdown.
"""
from __future__ import annotations

from datetime import date, datetime
from datetime import time as dt_time

import streamlit as st

from aegis.application.events import EventFilter, EventKind, event_detail, search_events
from aegis.domain.security_rules.entities import Level
from aegis.interfaces.dashboard.components.cards import empty, esc, pill, section
from aegis.interfaces.dashboard.components.tables import show_table
from aegis.interfaces.dashboard.constants import LEVELS, LOCATIONS, OBJECT_TYPES
from aegis.interfaces.dashboard.context import DashboardContext
from aegis.interfaces.dashboard.formatting import inc_id, ts
from aegis.interfaces.dashboard.services import (
    detection_df,
    detections_table,
    events_df,
    frame_level,
    hits_table,
)
from aegis.interfaces.dashboard.state import navigate, ss

# Event type filter: label -> (kinds, has_detections)
EVENT_TYPES: dict[str, tuple[frozenset[EventKind] | None, bool]] = {
    "All events": (None, False),
    "Detections": (None, True),
    "Rule hits": (frozenset({EventKind.RULE_HIT, EventKind.NOTIFICATION}), False),
    "Notifications": (frozenset({EventKind.NOTIFICATION}), False),
    "Quiet": (frozenset({EventKind.QUIET}), False),
}
FILTER_KEYS = ("ev_text", "ev_loc", "ev_type", "ev_object", "ev_level", "ev_from_d", "ev_from_t", "ev_to_d",
               "ev_to_t", "ev_selected")


def clear_filters() -> None:
    for key in FILTER_KEYS:
        ss.pop(key, None)


def step_event(ids: list[int], delta: int) -> None:
    """Callback: select the previous/next observation in the current result list."""
    current = ss.get("ev_selected")
    if current in ids:
        ss.ev_selected = ids[max(0, min(len(ids) - 1, ids.index(current) + delta))]


def _defaults(ctx: DashboardContext) -> None:
    first = ctx.pipeline.frames[0].parsed.timestamp.date() if ctx.pipeline.frames else date(2026, 12, 6)
    final = ctx.last.timestamp.date() if ctx.last else date(2026, 12, 7)
    for key, value in (("ev_text", ""), ("ev_loc", "All"), ("ev_type", "All events"), ("ev_object", "All"),
                       ("ev_level", "All"), ("ev_from_d", first), ("ev_from_t", dt_time(0, 0)),
                       ("ev_to_d", final), ("ev_to_t", dt_time(23, 59))):
        ss.setdefault(key, value)
    if ss.ev_type not in EVENT_TYPES:
        ss.ev_type = "All events"


def render(ctx: DashboardContext) -> None:
    pipeline = ctx.pipeline
    if not pipeline.frames:
        empty("Load the scripted day or send an observation from the sidebar; every processed observation "
              "becomes a searchable event here.", why="No observations have been processed in this session.")
        return
    _defaults(ctx)
    events_tab, detections_tab = st.tabs(["Observations", "Detection search"])
    with events_tab:
        _events(ctx)
    with detections_tab:
        _detections(ctx)


def _events(ctx: DashboardContext) -> None:
    pipeline = ctx.pipeline
    with st.container(key="panel_ev_filters"):
        c = st.columns([2, 1, 1.1, 1, 1])
        c[0].text_input("Search observation text", key="ev_text", placeholder="van, smoke, fence ...")
        c[1].selectbox("Location", ["All", *LOCATIONS], key="ev_loc")
        c[2].selectbox("Event type", list(EVENT_TYPES), key="ev_type")
        c[3].selectbox("Object type", ["All", *OBJECT_TYPES], key="ev_object")
        c[4].selectbox("Alert level", ["All", *LEVELS], key="ev_level")
        d = st.columns([1, 1, 1, 1, 1])
        d[0].date_input("From date", key="ev_from_d")
        d[1].time_input("From time", key="ev_from_t", step=60)
        d[2].date_input("To date", key="ev_to_d")
        d[3].time_input("To time", key="ev_to_t", step=60)
        d[4].button("Reset filters", key="ev_reset", on_click=clear_filters, width="stretch")
    start, end = datetime.combine(ss.ev_from_d, ss.ev_from_t), datetime.combine(ss.ev_to_d, ss.ev_to_t)
    if end < start:
        st.error("The end of the time range is before its start. Move the 'To' date or time later.")
        return
    kinds, has_detections = EVENT_TYPES[ss.ev_type]
    records = search_events(pipeline, EventFilter(
        text=ss.ev_text.strip() or None, location=None if ss.ev_loc == "All" else ss.ev_loc,
        object_type=None if ss.ev_object == "All" else ss.ev_object,
        level=None if ss.ev_level == "All" else Level[ss.ev_level], kinds=kinds,
        has_detections=has_detections, start=start, end=end))

    h1, h2 = st.columns([6, 1.2], vertical_alignment="center")
    h1.markdown(f"**{len(records)} matching observation(s)** of {len(pipeline.frames)} · newest first")
    if not records:
        empty("Widen the time range, clear the text search, or press <b>Reset filters</b>.",
              why="No observation matches every filter.")
        return
    df = events_df(records)
    h2.download_button("⬇ CSV", df.to_csv(index=False), file_name="events.csv", mime="text/csv", width="stretch")
    show_table(df, height=min(400, 36 * (len(df) + 1) + 3))

    ids = [r.frame_id for r in records]
    if ss.get("ev_selected") not in ids:
        ss.ev_selected = ids[0]
    _detail(ctx, ids)


def _detail(ctx: DashboardContext, ids: list[int]) -> None:
    section("Event detail", "Select an observation, or step through the results")
    s, p, n = st.columns([3, 0.6, 0.6], vertical_alignment="bottom")
    s.selectbox("Observation", ids, key="ev_selected", format_func=lambda i: f"OBS-{i}")
    pos = ids.index(ss.ev_selected)
    p.button("◀ Previous", key="ev_prev", on_click=step_event, args=(ids, -1), disabled=pos == 0, width="stretch")
    n.button("Next ▶", key="ev_next", on_click=step_event, args=(ids, 1), disabled=pos == len(ids) - 1,
             width="stretch")
    detail = event_detail(ctx.pipeline, ss.ev_selected)
    if detail is None:
        st.warning("This observation is no longer in the current session (the day was reset or replayed).")
        return
    r = detail.record
    with st.container(key="panel_ev_detail"):
        level = pill(r.level.name) if r.level else '<span class="pill p-closed">NO ALERT</span>'
        st.markdown(f'{level} <span class="ref">{esc(r.observation_id)}</span> · {esc(ts(r.timestamp))} · '
                    f'📍 {esc(r.location)} · battery {r.battery_pct}% · altitude {r.altitude_m:.0f} m · '
                    f'type: <b>{esc(r.kind.value)}</b>', unsafe_allow_html=True)
        st.caption("Camera observation (untrusted text, shown verbatim)")
        st.text(r.raw_text)
        a, b = st.columns(2)
        with a:
            st.markdown("**Detections** (keyword reader, from the text)")
            if r.detections:
                show_table(detections_table(r.detections))
            else:
                empty("Nothing was detected in this observation.")
        with b:
            st.markdown("**Rule hits**")
            if detail.hits:
                show_table(hits_table(detail.hits))
            else:
                empty("No security rule fired for this observation.")
        st.markdown("**Incidents citing this observation as evidence**")
        if not detail.incidents:
            empty("No incident cites this observation.")
        for i in detail.incidents:
            st.button(f"Open {inc_id(i.id)} · {i.level.name} · {i.title} ↗", key=f"ev_open_inc_{i.id}",
                      on_click=navigate, args=("Incident center",), kwargs={"sel_inc": i.id})


def _detections(ctx: DashboardContext) -> None:
    pipeline = ctx.pipeline
    st.caption("One row per detected object (the event index behind the copilot).")
    with st.container(key="panel_search"):
        c = st.columns([1, 1, 1, 1.2])
        s_type = c[0].selectbox("Object type", ["All", *OBJECT_TYPES], key="det_type")
        s_loc = c[1].selectbox("Location", ["All", *LOCATIONS], key="det_loc")
        s_alert = c[2].selectbox("Alert level", ["All", *LEVELS], key="det_alert")
        s_label = c[3].text_input("Object label", placeholder="truck, cow ...", key="det_label")
    rows = pipeline.observations.search(object_type=None if s_type == "All" else s_type,
                                        label=s_label.strip().lower() or None,
                                        location=None if s_loc == "All" else s_loc)
    if s_alert != "All":
        rows = [r for r in rows if frame_level(pipeline, r["frame_id"]) == s_alert]
    st.markdown(f"**{len(rows)} matching detection(s)**")
    if rows:
        show_table(detection_df(pipeline, rows), height=min(420, 36 * (len(rows) + 1) + 3))
    else:
        empty("Try another object type or label.", why="No detection matches these filters.")
