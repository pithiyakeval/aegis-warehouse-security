"""Command center: KPIs with drill-down, focus panel, live picture and priority queue.

Cards filter the focus panel on this page; "Open in ..." carries the same filters
to the workspace that owns the records.
"""
from __future__ import annotations

import streamlit as st

from aegis.application.copilot import summarize
from aegis.application.incidents import priority_queue
from aegis.interfaces.dashboard.components.cards import (
    card,
    empty,
    esc,
    incident_card,
    kpi_html,
    notification_item,
    panel_head,
    pill,
    queue_row,
    section,
)
from aegis.interfaces.dashboard.components.charts import patrol_chart, risk_donut
from aegis.interfaces.dashboard.components.tables import show_table
from aegis.interfaces.dashboard.constants import (
    ACCENT,
    LEVEL_COLOUR,
    LEVEL_ICON,
    LEVELS,
    LOCATIONS,
    VIEW_TITLE,
    ZONE_NAME,
)
from aegis.interfaces.dashboard.context import DashboardContext
from aegis.interfaces.dashboard.services import filtered_incidents, incidents_export, table_for
from aegis.interfaces.dashboard.state import (
    navigate,
    pick_incident,
    pick_level,
    pick_loc,
    pick_view,
    reset_filters,
    ss,
)

# Focus view -> (workspace that owns the records, event-explorer type filter if relevant)
OWNER = {"frames": ("Event explorer", "All events"), "detections": ("Event explorer", "Detections"),
         "hits": ("Event explorer", "Rule hits"), "incidents": ("Incident center", None),
         "notifications": ("Live operations", None)}


def open_in_workspace() -> None:
    """Callback: open the owning workspace with the focus panel's filters applied."""
    page, event_type = OWNER[ss.view]
    loc, level = ss.loc, ss.level
    if page == "Event explorer":
        for key in [k for k in ss if str(k).startswith("ev_")]:
            del ss[key]                      # start from a clean filter set
        navigate(page, ev_type=event_type, ev_loc=loc or "All", ev_level=level or "All")
    elif page == "Incident center":
        navigate(page, inc_status="Open" if ss.status == "open" else "All",
                 inc_levels=[level] if level else [], inc_locs=[loc] if loc else [])
    else:
        navigate(page, live_levels=[level] if level else [*LEVELS, "Normal"],
                 live_zones=[loc] if loc else list(LOCATIONS))


def render(ctx: DashboardContext) -> None:
    pipeline, incidents, last = ctx.pipeline, ctx.incidents, ctx.last
    level_chips = "".join(f'{pill(lv)} <b>{sum(1 for i in incidents if i.level.name == lv)}</b>&nbsp;&nbsp;'
                          for lv in LEVELS)
    st.markdown(f'<div class="hero"><div><div class="eyebrow">SITUATION SUMMARY</div>'
                f'<div class="hero-text">{esc(summarize(pipeline))}</div></div>'
                f'<div class="hero-chips">{level_chips}</div></div>', unsafe_allow_html=True)

    section("Overview", "Click any card to see its data below")
    stats = ctx.stats
    kpis = [("frames", "Observations", stats["frames"], "every frame sent", "🎞️", None),
            ("detections", "Detections", len(pipeline.observations.search()), "people, vehicles, animals", "🔍", None),
            ("hits", "Rule hits", stats["raw_rule_hits"], "before merging", "⚡", None),
            ("incidents", "Incidents", stats["incidents"], "one story per event", "📌", None),
            ("incidents_open", "Open incidents", ctx.open_count, "still need review", "🟢", "open"),
            ("notifications", "Notifications", stats["notifications_sent"], "what the owner receives", "🔔", None)]
    for col, (key, label, value, note, icon, status) in zip(st.columns(6), kpis, strict=True):
        view = "incidents" if key.startswith("incidents") else key
        with col:
            selected = ss.view == view and ss.level is None and ss.status == status
            card(f"kpi_{key}", kpi_html(label, value, note, icon, selected), pick_view, (view, status))

    left, right = st.columns(2)
    with left:
        section("Severity", "Filter by alert level")
        for row in (LEVELS[:2], LEVELS[2:]):
            for col, level in zip(st.columns(2), row, strict=True):
                n = sum(1 for i in incidents if i.level.name == level)
                with col:
                    card(f"sev_{level}", kpi_html(level, n, f"{level.lower()} incident(s)", LEVEL_ICON[level],
                                                  ss.level == level, LEVEL_COLOUR[level]), pick_level, (level,))
    with right:
        section("Locations", "Filter every table and the timeline by place")
        for pair in (LOCATIONS[:2], LOCATIONS[2:]):
            for col, place in zip(st.columns(2), pair, strict=True):
                obs_n = sum(1 for f in pipeline.frames if f.parsed.location == place)
                here = [i for i in incidents if i.location == place]
                worst = max(here, key=lambda i: int(i.level)).level.name if here else None
                badge = '<span class="drone-badge">DRONE HERE</span>' if last and last.location == place else ""
                body = (f'<div class="kpi{" sel" if ss.loc == place else ""}" style="--accent-c:{ACCENT}">'
                        f'<div class="lbl"><span>📍 {place}</span><span>{esc(ZONE_NAME[place])}</span></div>'
                        f'<div class="valrow"><div class="val">{obs_n}</div>{badge}</div>'
                        f'<div class="note">observations recorded</div>'
                        f'<div class="zone-meta">{pill(worst) if worst else ""}<span class="note">{len(here)} incident(s)</span></div>'
                        f'<div class="cta">{"SHOWING" if ss.loc == place else "FILTER ›"}</div></div>')
                with col:
                    card(f"loc_{place.replace(' ', '')}", body, pick_loc, (place,))

    _focus_panel(ctx)
    _live_picture(ctx)


def _focus_panel(ctx: DashboardContext) -> None:
    section("Focus", "Exactly what you clicked")
    chips = [f'<span class="fchip">{esc(VIEW_TITLE[ss.view])}</span>']
    if ss.status:
        chips.append('<span class="fchip">open only</span>')
    if ss.level:
        chips.append(f'<span class="fchip">level: {esc(ss.level)}</span>')
    if ss.loc:
        chips.append(f'<span class="fchip">📍 {esc(ss.loc)}</span>')

    items = []
    if ss.view == "incidents":
        items = filtered_incidents(ctx.incidents, ss.loc, ss.level, ss.status)
        count, export = len(items), incidents_export(items)
    else:
        table = table_for(ctx.pipeline, ss.view, ss.loc, ss.level)
        count, export = len(table), table

    owner = OWNER[ss.view][0]
    hl, ho, hc, hr = st.columns([5, 1.6, 1.1, 0.9], vertical_alignment="center")
    hl.markdown(f'<div class="focus-head">{"".join(chips)}<span class="count">{count} result(s)</span></div>',
                unsafe_allow_html=True)
    ho.button(f"Open in {owner} ↗", key="cc_open_owner", on_click=open_in_workspace, width="stretch",
              help=f"Show these records in {owner} with the same filters")
    hc.button("✕ Clear filters", on_click=reset_filters, width="stretch")
    hr.download_button("⬇ CSV", export.to_csv(index=False), file_name=f"{ss.view}.csv", mime="text/csv",
                       width="stretch", disabled=export.empty)
    if count == 0:
        if ctx.pipeline.frames:
            empty("Click <b>Clear filters</b> or pick another card.", why="Nothing matches these filters.")
        else:
            empty("Load the scripted day or send an observation from the sidebar.",
                  why="No observations have been processed in this session.")
    elif ss.view == "incidents":
        for i in items:
            card(f"inc_{i.id}", incident_card(i, ss.sel_inc == i.id), pick_incident, (i.id, True),
                 action="OPEN IN INCIDENT CENTER  ↗")
    else:
        show_table(table)


def _live_picture(ctx: DashboardContext) -> None:
    pipeline, last = ctx.pipeline, ctx.last
    section("Live picture", "Patrol activity, risk mix and what needs attention first")
    pl, pr = st.columns([1.55, 1])
    with pl:
        with st.container(key="panel_timeline"):
            panel_head("Patrol timeline", "every frame, coloured by the alert it raised")
            chart = patrol_chart(pipeline, ss.loc)
            if chart is not None:
                st.altair_chart(chart, width="stretch")
            else:
                empty("Press <b>Replay the day</b> in the sidebar.", why="No observations yet.")
            if last:
                st.markdown(
                    f'<div class="tele"><div><div class="k">Zone</div><div class="v">{esc(last.location)}</div></div>'
                    f'<div><div class="k">Altitude</div><div class="v">{last.altitude_m:.0f} m</div></div>'
                    f'<div><div class="k">Battery</div><div class="v">{last.battery_pct}%</div></div>'
                    f'<div><div class="k">Last frame</div><div class="v">{last.timestamp:%H:%M}</div></div></div>',
                    unsafe_allow_html=True)
        with st.container(key="panel_activity"):
            panel_head("Latest owner notifications", "only sent when something is new")
            notes = [n for f in pipeline.frames for n in f.notifications]
            if not notes:
                empty("Quiet observations never notify the owner.", why="No notifications yet.")
            for n in notes[-4:][::-1]:
                notification_item(n)
    with pr:
        with st.container(key="panel_risk"):
            panel_head("Risk distribution", "incidents by severity")
            donut = risk_donut(ctx.incidents)
            if donut is not None:
                st.altair_chart(donut, width="stretch")
            else:
                empty("Incidents appear when observations trigger rules.", why="No incidents yet.")
        with st.container(key="panel_queue"):
            panel_head("Priority queue", "click one to open its full story")
            ranked = priority_queue(ctx.incidents)
            if not ranked:
                empty("Incidents appear here, most severe first.", why="Nothing needs attention.")
            for i in ranked:
                card(f"q_{i.id}", queue_row(i), pick_incident, (i.id, True), action="OPEN INCIDENT  ↗")
