"""Warehouse map: SCHEMATIC 2 x 2 view of the configured zones with event and incident markers.

The site has no surveyed floor plan or real coordinates (the demo mission's
coordinates are synthetic), so this is a labelled schematic: positions are
conceptual, not to scale and not georeferenced.
"""
from __future__ import annotations

import pandas as pd
import streamlit as st

from aegis.application.analytics import zone_metrics
from aegis.application.events import EventFilter, search_events
from aegis.interfaces.dashboard.components.cards import card, empty, esc, incident_card, notice, pill, section
from aegis.interfaces.dashboard.components.charts import schematic_map
from aegis.interfaces.dashboard.components.tables import show_table
from aegis.interfaces.dashboard.constants import LEVEL_COLOUR, LOCATIONS, ZONE_NAME
from aegis.interfaces.dashboard.context import DashboardContext
from aegis.interfaces.dashboard.formatting import ts_short
from aegis.interfaces.dashboard.services import events_df
from aegis.interfaces.dashboard.state import inspect_zone, navigate, pick_incident, ss, video_store
from aegis.interfaces.dashboard.styles.tokens import COLOR

ROLE = {"Gate A": "MAIN ENTRANCE", "Gate B": "VEHICLE ENTRANCE", "Zone C": "GRAIN STORAGE",
        "Zone D": "BOUNDARY AREA"}


def select_zone(place: str) -> None:
    ss.map_zone = None if ss.get("map_zone") == place else place


def _video_frames_at(place: str) -> int:
    return video_store().queries.search_frames(location_id=place, limit=1).total


def render(ctx: DashboardContext) -> None:
    notice("Schematic layout of the four configured zones: <b>not to scale and not georeferenced</b>. "
           "Markers: circle size = observations, colour = highest incident severity, number = incidents.",
           label="SCHEMATIC")
    metrics = {p: zone_metrics(ctx.pipeline, p) for p in LOCATIONS}
    frames_at = {p: _video_frames_at(p) for p in LOCATIONS}
    df = pd.DataFrame([{"Location": p, "Zone": ZONE_NAME[p], "Observations": m.frames, "Incidents": m.incidents,
                        "Open": m.open_incidents, "Highest": m.highest.name if m.highest else "NONE",
                        "Video frames": frames_at[p]} for p, m in metrics.items()])
    left, right = st.columns([1.15, 1])
    with left:
        chart = schematic_map(df)
        if chart is not None:
            st.altair_chart(chart, width="stretch")
    with right:
        for row in (LOCATIONS[:2], LOCATIONS[2:]):
            for col, place in zip(st.columns(2), row, strict=True):
                m = metrics[place]
                highest = m.highest.name if m.highest else None
                colour = LEVEL_COLOUR.get(highest or "", COLOR["state-ok"])
                tag = pill(highest) if highest else "<span class='pill p-open'>NO INCIDENT</span>"
                body = (f'<div class="zone" style="--c:{colour}"><div style="display:flex;justify-content:'
                        f'space-between;align-items:center"><span class="eyebrow">{esc(ROLE[place])}</span>{tag}</div>'
                        f'<div class="big">{esc(place)}</div><div class="note">{esc(ZONE_NAME[place])}</div>'
                        f'<div class="tele"><div><div class="k">OBS</div><div class="v">{m.frames}</div></div>'
                        f'<div><div class="k">INCIDENTS</div><div class="v">{m.incidents}</div></div>'
                        f'<div><div class="k">VIDEO FRAMES</div><div class="v">{frames_at[place]}</div></div></div>'
                        f'<div class="note" style="margin-top:6px">last observation {esc(ts_short(m.last_seen))}</div>'
                        f'</div>')
                with col:
                    selected = ss.get("map_zone") == place
                    card(f"map_sel_{place.replace(' ', '')}", body, select_zone, (place,),
                         action="HIDE DETAILS" if selected else "SHOW DETAILS ▾")
                    # The Command Center jump keeps the established behaviour (a filtered focus panel).
                    st.button(f"Inspect {place} in Command center ↗", key=f"map_{place.replace(' ', '')}",
                              width="stretch", on_click=inspect_zone, args=(place,))

    section("Selected zone", "Incidents, recent observations and stored video frames for one zone")
    zone: str | None = ss.get("map_zone")
    if not zone:
        empty("Choose <b>Show details</b> on a zone.", why="No zone selected.")
        return
    st.markdown(f"**{esc(zone)} · {esc(ZONE_NAME[zone])}**")
    incidents = sorted((i for i in ctx.incidents if i.location == zone), key=lambda x: x.opened_at, reverse=True)
    if incidents:
        for i in incidents:
            card(f"map_inc_{i.id}", incident_card(i), pick_incident, (i.id, True), action="OPEN INCIDENT  ↗")
    else:
        empty("No incidents are recorded for this zone in this session.")
    st.markdown("**Recent observations**")
    records = search_events(ctx.pipeline, EventFilter(location=zone))[:10]
    if records:
        show_table(events_df(records))
    else:
        empty("No observations from this zone in this session.")
    a, b = st.columns(2)
    a.button(f"All {zone} events in Event explorer ↗", key="map_events", on_click=navigate,
             args=("Event explorer",), kwargs={"ev_loc": zone, "ev_type": "All events"}, width="stretch")
    b.button(f"{frames_at[zone]} video frame(s) at {zone} ↗", key="map_frames", on_click=navigate,
             args=("Video intelligence",), kwargs={"vi_s_loc": zone}, width="stretch",
             disabled=frames_at[zone] == 0)
