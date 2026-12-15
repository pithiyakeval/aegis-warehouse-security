"""Video intelligence: stored drone missions, their frames, telemetry and correlation.

Reads only through application services (``MissionQueries``, ``FrameInsights``).
Frame descriptions are untrusted text: shown in data tables, with ``st.text``, or
HTML-escaped, never rendered as markdown. No video is decoded and no image is
fabricated: frames without a stored image get a labelled placeholder.
"""
from __future__ import annotations

from datetime import datetime, timedelta

import streamlit as st

from aegis.application.frame_insights import FrameFilter, FrameInsights
from aegis.application.system_status import mission_state
from aegis.application.video_queries import FrameView, MissionSummary
from aegis.bootstrap.container import DEMO_MISSION_ID, VideoIntelligence
from aegis.domain.telemetry import CorrelationQuality
from aegis.domain.video import VideoMission
from aegis.interfaces.dashboard.components.cards import badge, empty, esc, metric, notice, section
from aegis.interfaces.dashboard.components.charts import telemetry_chart
from aegis.interfaces.dashboard.components.tables import show_table
from aegis.interfaces.dashboard.constants import LOCATIONS, OBJECT_TYPES
from aegis.interfaces.dashboard.context import DashboardContext
from aegis.interfaces.dashboard.formatting import ts, ts_seconds
from aegis.interfaces.dashboard.health import storage_label
from aegis.interfaces.dashboard.services import (
    detections_table,
    frame_rows,
    telemetry_gaps,
    telemetry_rows,
    timeline_rows,
)
from aegis.interfaces.dashboard.state import (
    correlate_mission,
    frame_insights,
    load_demo_mission,
    remove_demo_mission,
    settings,
    ss,
    video_store,
)
from aegis.interfaces.dashboard.styles.tokens import CHART_CATEGORICAL

TIMELINE_PAGE = 500
TELEMETRY_LIMIT = 1000
SEARCH_LIMIT = 500
TELEMETRY_INTERVAL = timedelta(seconds=30)


def _label(mission: VideoMission) -> str:
    origin = "SIMULATED" if mission.simulated else "recorded"
    return f"{mission.mission_id} · {mission.mission_name} · {mission.status.value} · {origin}"


def step_frame(delta: int) -> None:
    """Callback: select the previous/next frame in the current result list."""
    ids: list[str] = ss.get("_vi_result_ids", [])
    if ss.get("vi_frame") in ids:
        ss.vi_frame = ids[max(0, min(len(ids) - 1, ids.index(ss.vi_frame) + delta))]


def render(ctx: DashboardContext) -> None:
    store = video_store()
    where = storage_label(store.database_path, store.is_persistent)
    notice(f"Missions are stored records in <b>{esc(where)}</b>. No live drone or video stream is connected; "
           "a frame is a stored text description, not decoded video.", label="STORED MISSIONS")
    if ss.get("vi_error"):
        st.error(ss.pop("vi_error"))

    missions = store.queries.list_missions(limit=200).items
    if not missions:
        _no_missions(store)
        return

    by_id = {m.mission_id: m for m in missions}
    if ss.get("vi_mission") not in by_id:
        ss.vi_mission = missions[0].mission_id
    st.selectbox("Mission", list(by_id), key="vi_mission", format_func=lambda mid: _label(by_id[mid]))
    summary = store.queries.get_mission(ss.vi_mission)
    if summary is None:                                   # removed by another session since listing
        st.warning("This mission is no longer stored. Press Refresh data to reload the list.")
        return

    _overview(summary, demo_loaded=DEMO_MISSION_ID in by_id)
    explorer_tab, timeline_tab, telemetry_tab = st.tabs(["Frame explorer", "Mission timeline", "Telemetry"])
    with explorer_tab:
        _explorer(store, frame_insights(), summary)
    with timeline_tab:
        _timeline(store, summary)
    with telemetry_tab:
        _telemetry(store, summary)


def _no_missions(store: VideoIntelligence) -> None:
    if store.is_persistent:
        why = f"No missions are stored in {esc(store.database_path)}."
        step = ("Load the <b>simulated</b> demo mission AEGIS-DEMO-001 into this database, or import missions with "
                "<b>scripts/load_demo_mission.py</b>.")
    else:
        why = "No missions are stored in this session's in-memory database."
        step = ("Load the <b>simulated</b> demo mission AEGIS-DEMO-001 to explore frames, telemetry and "
                "correlation. To see missions stored on disk, start the dashboard with "
                "<b>AEGIS_DATABASE_PATH</b> set to that SQLite file (for example the demo database written by "
                "<b>scripts/load_demo_mission.py</b>).")
    empty(step, why=why)
    st.button("Load simulated demo mission", key="vi_load_demo", type="primary", on_click=load_demo_mission)


def _overview(summary: MissionSummary, demo_loaded: bool) -> None:
    m = summary.mission
    if m.simulated:
        st.warning("SIMULATED DATA · generated demo mission. Not recorded by a real drone.")
    else:
        st.info("Recorded mission · imported data. Not a live link.")
    st.markdown(f'{badge(mission_state(m).value)} {badge("SIMULATED") if m.simulated else ""} '
                f'<span class="ref">{esc(m.mission_id)}</span> · {esc(m.mission_name)} · property '
                f'{esc(m.property_id)} · source {esc(m.source_id)}', unsafe_allow_html=True)
    duration = f"{m.duration.total_seconds() / 60:.1f} min" if m.duration else "—"
    for col, (label, value) in zip(st.columns(6), (
            ("STATUS", m.status.value), ("STARTED", ts_seconds(m.started_at)), ("ENDED", ts_seconds(m.ended_at)),
            ("DURATION", duration), ("FRAMES", m.frame_count), ("TELEMETRY RECORDS", summary.telemetry_count)),
            strict=True):
        with col:
            metric(label, value)
    counts = summary.correlation_counts
    c = st.columns(4)
    c[0].metric("Exact telemetry match", counts[CorrelationQuality.EXACT])
    c[1].metric("Approximate match", counts[CorrelationQuality.APPROXIMATE])
    c[2].metric("No telemetry (missing)", counts[CorrelationQuality.MISSING])
    c[3].metric("Frames not yet correlated", m.frame_count - summary.correlated_frames)
    if m.failure_reason:
        st.error(f"Mission failed: {m.failure_reason}")
    a, b, _ = st.columns([1.3, 1.3, 3])
    a.button("Re-run telemetry correlation", key="vi_correlate", on_click=correlate_mission,
             args=(m.mission_id,), width="stretch",
             help=f"Tolerance {settings().telemetry_tolerance_seconds}s (AEGIS_TELEMETRY_TOLERANCE_SECONDS)")
    if demo_loaded:
        b.button("Remove demo mission", key="vi_reset_demo", on_click=remove_demo_mission, width="stretch",
                 help="Deletes only the simulated mission AEGIS-DEMO-001. Real missions cannot be removed here.")
    else:
        b.button("Load simulated demo mission", key="vi_load_demo", on_click=load_demo_mission, width="stretch")


# ---------------------------------------------------------------- frame explorer
def _explorer(store: VideoIntelligence, insights: FrameInsights, summary: MissionSummary) -> None:
    m = summary.mission
    if m.frame_count == 0:
        empty("Frames appear here once the mission has ingested them.", why="This mission has no stored frames yet.")
        return
    start = m.started_at or datetime(2026, 1, 1)
    end = m.ended_at or start + timedelta(days=1)
    with st.container(key="panel_vi_search"):
        c = st.columns([1, 1, 1, 1])
        d_from = c[0].date_input("From", value=start.date(), key="vi_s_from_d")
        t_from = c[1].time_input("From time", value=start.time().replace(microsecond=0), step=60,
                                 key="vi_s_from_t")
        d_to = c[2].date_input("To", value=end.date(), key="vi_s_to_d")
        t_to = c[3].time_input("To time", value=(end + timedelta(minutes=1)).time().replace(
            second=0, microsecond=0), step=60, key="vi_s_to_t")
        c = st.columns([1, 1, 2])
        loc = c[0].selectbox("Location", ["All", *LOCATIONS], key="vi_s_loc")
        obj = c[1].selectbox("Object (from text)", ["All", *OBJECT_TYPES], key="vi_s_obj",
                             help="Matched against detections read from the description by the keyword reader")
        text = c[2].text_input("Description contains", placeholder="van, person, fence ...", key="vi_s_text")
    lo, hi = datetime.combine(d_from, t_from), datetime.combine(d_to, t_to)
    if hi < lo:
        st.error("The end must be after the start.")
        return
    result = insights.find(FrameFilter(mission_id=m.mission_id, start=lo, end=hi,
                                       location_id=None if loc == "All" else loc,
                                       text=text.strip() or None, object_type=None if obj == "All" else obj),
                           limit=SEARCH_LIMIT)
    st.markdown(f"**{result.total} matching frame(s)** of {m.frame_count}")
    if result.scan_limited:
        st.warning("The object filter stopped at its scan limit; the count may be incomplete. Narrow the time range.")
    if not result.items:
        empty("Widen the time range or clear a filter. Text search covers the stored description; the object "
              "filter uses detections read from that text.", why="No frames match.")
        ss._vi_result_ids = []
        return
    objects = {v.frame.frame_id: ", ".join(d.name for d in insights.detections(v.frame)) or "—"
               for v in result.items}
    show_table(frame_rows(result.items, objects), height=min(380, 36 * (len(result.items) + 1) + 3))
    if result.has_more:
        st.caption(f"Showing the first {len(result.items)} matches.")

    ids = [v.frame.frame_id for v in result.items]
    ss._vi_result_ids = ids
    if ss.get("vi_frame") not in ids:
        ss.vi_frame = ids[0]
    _frame_detail(store, insights, ids)


def _frame_detail(store: VideoIntelligence, insights: FrameInsights, ids: list[str]) -> None:
    section("Frame detail", "Step through the matching frames, or pick one")
    s, p, n = st.columns([3, 0.6, 0.6], vertical_alignment="bottom")
    s.selectbox("Inspect a frame", ids, key="vi_frame")
    pos = ids.index(ss.vi_frame)
    p.button("◀ Previous", key="vi_prev", on_click=step_frame, args=(-1,), disabled=pos == 0, width="stretch")
    n.button("Next ▶", key="vi_next", on_click=step_frame, args=(1,), disabled=pos == len(ids) - 1, width="stretch")
    st.caption(f"Frame {pos + 1} of {len(ids)} in the current results")
    view = store.queries.get_frame(ss.vi_frame)
    if view is None:
        st.warning("This frame is no longer stored. Press Refresh data.")
        return
    left, right = st.columns([1, 1.25])
    with left:
        _image_panel(view)
    with right:
        f = view.frame
        st.markdown(f"**{f.frame_id}** · frame {f.frame_number} · {ts(f.timestamp)}")
        st.caption("Camera description (untrusted text, shown verbatim)")
        st.text(f.description)
        st.caption(f"Location in frame: {f.location_id or 'not reported'} · processing: {f.processing_status.value}")
        st.markdown("**Detections** · read from the description by the keyword reader (simulated perception, "
                    "not computer vision, not stored)")
        detections = insights.detections(f)
        if detections:
            show_table(detections_table(detections))
        else:
            empty("No known object words in this description.")
        _correlation(view)
        _evidence(view)


def _image_panel(view: FrameView) -> None:
    f = view.frame
    if f.image_reference:
        tag, extra = "IMAGE REFERENCE STORED · NOT RENDERED", (
            f"Reference: {esc(f.image_reference)}<br>Image serving is not implemented in this build.")
    else:
        tag, extra = "NO IMAGE STORED · SIMULATED TEXT FRAME", "This frame has a text description only."
    st.markdown(f'<div class="frame-ph"><div class="tag">{tag}</div><div class="fid">{esc(f.frame_id)}</div>'
                f'<div class="meta">Frame {f.frame_number} · {esc(ts(f.timestamp))}<br>'
                f'Location {esc(f.location_id or "not reported")} · source {esc(f.source_id)}<br>{extra}</div>'
                f'<div class="desc">“{esc(f.description)}”</div></div>', unsafe_allow_html=True)


def _correlation(view: FrameView) -> None:
    st.markdown("**Telemetry correlation**")
    if view.link is None:
        st.info("Telemetry correlation has not been run for this frame yet. Use Re-run telemetry correlation.")
        return
    c = view.link.correlation
    st.markdown(f"Match: **{c.quality.value}**")
    st.text(c.note)
    if view.telemetry is not None:
        show_table(telemetry_rows([view.telemetry]).drop(columns=["Timestamp"]))


def _evidence(view: FrameView) -> None:
    f, link = view.frame, view.link
    tel = link.correlation.telemetry_id if link and link.correlation.telemetry_id else "none"
    refs = [("Frame ID", f.frame_id), ("Mission ID", f.mission_id), ("Telemetry ID (correlated)", tel),
            ("Telemetry reference (from source)", f.telemetry_reference or "none"),
            ("Image reference", f.image_reference or "none stored")]
    st.markdown("**Evidence references** " + " · ".join(
        f'{esc(k)}: <span class="ref">{esc(v)}</span>' for k, v in refs), unsafe_allow_html=True)


# ---------------------------------------------------------------- timeline & telemetry
def _timeline(store: VideoIntelligence, summary: MissionSummary) -> None:
    timeline = store.queries.timeline(summary.mission.mission_id, limit=TIMELINE_PAGE)
    if timeline.frames_total == 0:
        empty("Frames appear here once the mission has ingested them.", why="This mission has no stored frames yet.")
        return
    show_table(timeline_rows(timeline), height=460)
    if timeline.has_more_frames:
        st.caption(f"Showing the first {TIMELINE_PAGE} of {timeline.frames_total} frames.")
    st.caption("Match: EXACT = telemetry at the frame's time · APPROXIMATE = nearest telemetry within the "
               "tolerance (position is an estimate) · MISSING = none within the tolerance (nothing assumed).")


def _telemetry(store: VideoIntelligence, summary: MissionSummary) -> None:
    page = store.queries.telemetry(summary.mission.mission_id, limit=TELEMETRY_LIMIT)
    records = list(page.items)
    if not records:
        empty("Frames will show as MISSING when correlated.", why="No telemetry is stored for this mission.")
        return
    df = telemetry_rows(records)
    c = st.columns(3)
    c[0].metric("Telemetry records", page.total)
    c[1].metric("Records with a position", sum(r.has_position for r in records))
    c[2].metric("Records with missing values", sum(bool(r.missing_fields) for r in records))
    charts = (("Battery %", CHART_CATEGORICAL[2]), ("Altitude (m)", CHART_CATEGORICAL[0]),
              ("Speed (m/s)", CHART_CATEGORICAL[1]))
    for col, (column, colour) in zip(st.columns(3), charts, strict=True):
        with col:
            st.markdown(f"**{column}**")
            chart = telemetry_chart(df, column, colour)
            if chart is not None:
                st.altair_chart(chart, width="stretch")
            else:
                empty(f"No {column} values reported.")
    gaps = telemetry_gaps(records, TELEMETRY_INTERVAL)
    if not gaps.empty:
        st.markdown("**Telemetry gaps** (no records for more than twice the 30 s interval)")
        show_table(gaps)
    if page.has_more:
        st.caption(f"Showing the first {TELEMETRY_LIMIT} of {page.total} records.")
    show_table(df.drop(columns=["Timestamp"]), height=380)
