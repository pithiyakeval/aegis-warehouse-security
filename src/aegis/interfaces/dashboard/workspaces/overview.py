"""Overview: platform status, mission and incident summaries, shortcuts and recent activity."""
from __future__ import annotations

import streamlit as st

from aegis.application.copilot import summarize
from aegis.application.incidents import priority_queue
from aegis.application.system_status import mission_state
from aegis.domain.incidents.review import ReviewStatus, incident_reference
from aegis.domain.video import MissionStatus
from aegis.interfaces.dashboard.components.cards import (
    badge,
    card,
    empty,
    esc,
    metric,
    notice,
    notification_item,
    pill,
    queue_row,
    section,
    status_tile,
)
from aegis.interfaces.dashboard.constants import LEVELS, NAVIGATION
from aegis.interfaces.dashboard.context import DashboardContext
from aegis.interfaces.dashboard.formatting import ts_short, utc
from aegis.interfaces.dashboard.health import platform_status
from aegis.interfaces.dashboard.state import navigate, pick_incident, reviews, stored_reviews, video_store

RECENT = 6


def render(ctx: DashboardContext) -> None:
    notice(esc(summarize(ctx.pipeline)), label="SIMULATED")

    section("System health", "Probed on every refresh; declared items describe what this build does not include")
    statuses = platform_status(ctx)
    for start in range(0, len(statuses), 4):
        for col, status in zip(st.columns(4), statuses[start:start + 4], strict=False):
            with col:
                status_tile(status)

    left, right = st.columns(2)
    with left:
        _mission_summary()
    with right:
        _incident_summary(ctx)

    section("Workspaces", "Jump straight to a workspace")
    for group, workspaces in NAVIGATION.items():
        others = [w for w in workspaces if w.title != "Overview"]
        if not others:
            continue
        st.caption(group.upper())
        for start in range(0, len(others), 4):          # rows of four: every workspace gets its shortcut
            for col, w in zip(st.columns(4), others[start:start + 4], strict=False):
                col.button(f"{w.display} ↗", key=f"go_{w.url_path}", width="stretch", help=w.summary,
                           on_click=navigate, args=(w.title,))

    section("Recent activity", "Session notifications (site time) and stored operator actions (UTC)")
    a, b = st.columns(2)
    with a:
        st.markdown('**Latest owner notifications** <span class="prov session">Session</span>'
                    '<span class="prov simulated">Simulated</span>', unsafe_allow_html=True)
        notes = [n for f in ctx.pipeline.frames for n in f.notifications]
        if not notes:
            empty("Load the scripted day or send an observation from the sidebar.",
                  why="No notifications have been raised in this session.")
        for n in notes[-RECENT:][::-1]:
            notification_item(n)
    with b:
        st.markdown('**Latest stored operator actions** <span class="prov">Stored</span>'
                    '<span class="prov readonly">Read only</span>', unsafe_allow_html=True)
        actions = stored_reviews().recent_activity(RECENT)
        if not actions:
            empty("Stored reviews are read only in this build. Reviews of scripted session incidents are held in "
                  "this browser session only and are listed in Session Incidents.",
                  why="No stored operator action.")
        for e in actions:
            st.markdown(f'<div class="nitem" style="--c:var(--text-secondary)"><div class="nh"><b>{esc(e.action.value)}</b>'
                        f'<span>{esc(utc(e.created_at))}</span><span>by {esc(e.actor)}</span></div>'
                        f'<div class="na">{esc(e.incident_reference)} · {esc(e.detail)}</div></div>',
                        unsafe_allow_html=True)


def _mission_summary() -> None:
    section("Missions", "Stored drone missions in the configured database")
    page = video_store().queries.list_missions(limit=200)
    if not page.items:
        empty("Open <b>Video intelligence</b> to load the simulated demo mission, or start the dashboard with "
              "<b>AEGIS_DATABASE_PATH</b> pointing to a database that holds missions.",
              why="No missions are stored.")
        st.button("Open Video intelligence ↗", key="ov_open_video", on_click=navigate,
                  args=("Video intelligence",))
        return
    counts = {s: sum(1 for m in page.items if m.status is s) for s in MissionStatus}
    cols = st.columns(4)
    for col, (label, status) in zip(cols, (("Running", MissionStatus.PROCESSING), ("Completed", MissionStatus.COMPLETED),
                                           ("Failed", MissionStatus.FAILED), ("Not started", MissionStatus.CREATED)),
                                    strict=True):
        with col:
            metric(label, counts[status])
    for m in page.items[:3]:
        origin = badge("SIMULATED") if m.simulated else ""
        st.markdown(f'{badge(mission_state(m).value)} {origin} <span class="ref">{esc(m.mission_id)}</span> · '
                    f'{esc(m.mission_name)} · {m.frame_count} frame(s) · started {esc(ts_short(m.started_at))}',
                    unsafe_allow_html=True)
    if page.total > 3:
        st.caption(f"{page.total - 3} more mission(s) in Video intelligence.")
    st.button("Open Video intelligence ↗", key="ov_open_video", on_click=navigate, args=("Video intelligence",))


def _incident_summary(ctx: DashboardContext) -> None:
    section("Incidents", "Automatic status from the rules pipeline; review status from operators")
    incidents = ctx.incidents
    if not incidents:
        empty("Incidents appear when observations trigger security rules. Load the scripted day from the sidebar.",
              why="No incidents in this session.")
        return
    service = reviews()
    review_status = {i.id: service.review_of(incident_reference(i)).status for i in incidents}
    c = st.columns(3)
    with c[0]:
        metric("Incidents", len(incidents), "this session")
    with c[1]:
        metric("Open", ctx.open_count, "automatic status")
    with c[2]:
        metric("Awaiting review", sum(1 for s in review_status.values() if s is ReviewStatus.NEW), "review status NEW")
    st.markdown(" ".join(f"{pill(lv)} <b>{sum(1 for i in incidents if i.level.name == lv)}</b>&nbsp;"
                         for lv in LEVELS), unsafe_allow_html=True)
    for i in priority_queue(incidents, limit=3):
        card(f"ov_q_{i.id}", queue_row(i), pick_incident, (i.id, True), action="OPEN INCIDENT  ↗")
