"""Incident Intelligence: the stored mission incidents, read only.

Queue (filters; review NEW first, then severity, then most recent) beside the selected
incident: summary, investigation timeline, evidence relationships (graph, chain and record
inspector), frames (frame → rule hit → other incident), telemetry correlation, notifications,
review (stored: read only; simulation: this session only) and provenance.

Data access is ``state.evidence_reader()`` only: a cached, read-only reader. This module
imports no service that can write, and it never touches the review store. Reads:
- first load: the fleet (a few batched statements), then nothing on reruns until Refresh. No
  incident is opened automatically, so the first load stays within its budget;
- opening an incident: its dossier (cached);
- opening a frame: its frame evidence (cached).
"""
from __future__ import annotations

from collections.abc import Callable

import pandas as pd
import streamlit as st

from aegis.application.evidence import FleetIncidents, IncidentDossier
from aegis.core.exceptions import AegisError, EvidenceNotFoundError
from aegis.domain.incidents.review import ReviewStatus
from aegis.interfaces.dashboard.components.charts import investigation_timeline
from aegis.interfaces.dashboard.components.evidence import (
    evidence_chain_html,
    evidence_graph_view,
    frame_record_html,
    graph_summary_html,
    hit_html,
    notification_html,
    provenance_html,
    telemetry_html,
)
from aegis.interfaces.dashboard.components.primitives import (
    empty_state,
    error_state,
    esc,
    id_ref,
    kv_html,
    prov_tags,
    provenance_kinds,
    severity_badge,
    state_badge,
    verbatim,
)
from aegis.interfaces.dashboard.components.review import session_review_panel, stored_review_panel
from aegis.interfaces.dashboard.context import DashboardContext
from aegis.interfaces.dashboard.formatting import ts_seconds, utc
from aegis.interfaces.dashboard.incident_views import (
    AUTO_STATUSES,
    LEVEL_RANK,
    SOURCES,
    IncidentFilter,
    IncidentRow,
    apply_filter,
    coverage,
    evidence_graph,
    filter_options,
    incident_rows,
    summarise,
    timeline,
)
from aegis.interfaces.dashboard.session_review import SessionReview
from aegis.interfaces.dashboard.state import evidence_reader, navigate, ss
from aegis.interfaces.dashboard.styles.tokens import SEVERITY_GLYPH

ANY = "Any"
LEVELS = tuple(LEVEL_RANK)                 # CRITICAL first
FILTER_KEYS = ("ii_f_text", "ii_f_level", "ii_f_review", "ii_f_mission", "ii_f_auto", "ii_f_loc",
               "ii_f_rule", "ii_f_source")
QUEUE_HEIGHT = 430


def _defaults() -> None:
    for key, value in (("ii_f_text", ""), ("ii_f_level", []), ("ii_f_review", []), ("ii_f_mission", []),
                       ("ii_f_auto", ANY), ("ii_f_loc", []), ("ii_f_rule", []), ("ii_f_source", ANY),
                       ("ii_incident", None), ("_ii_qv", 0), ("ii_sessions", {})):
        ss.setdefault(key, value)
    for key in FILTER_KEYS:            # keep filter values while another workspace is shown
        ss[key] = ss[key]


def _bump_queue() -> None:
    """A new queue widget identity: clears a stale row highlight after the selection or rows change."""
    ss._ii_qv = ss.get("_ii_qv", 0) + 1


def _select(incident_id: str) -> None:
    ss.ii_incident = incident_id
    _bump_queue()


def _clear_filters() -> None:
    for key in FILTER_KEYS:
        ss[key] = ANY if key in ("ii_f_auto", "ii_f_source") else ("" if key == "ii_f_text" else [])
    _bump_queue()


# ---------------------------------------------------------------- page
def render(ctx: DashboardContext) -> None:
    _defaults()
    reader = evidence_reader()
    try:
        fleet = reader.fleet()
    except AegisError as exc:
        error_state("Stored incidents could not be read.", f"The database refused the read: {exc}",
                    "Check the data store in System & Integrations, then press Refresh.")
        return
    if not fleet.missions:
        empty_state("No missions are stored.",
                    "Open Mission Control to load the simulated demo mission, or start the dashboard with a "
                    "database that holds analysed missions.")
        st.button("Open Mission Control", key="ii_open_missions", on_click=navigate, args=("Video intelligence",))
        return
    rows = incident_rows(fleet)
    by_id = {r.incident_id: r for r in rows}
    _deep_link(by_id)
    if fleet.truncated:
        st.markdown(f'<div class="notice warn"><div>Showing incidents of the first {len(fleet.missions)} of '
                    f"{fleet.mission_total} stored missions.</div></div>", unsafe_allow_html=True)

    flt = _filters(fleet, rows)
    visible = apply_filter(rows, flt)
    _queue_meta(rows, visible, fleet, flt)
    if not rows:
        empty_state("No incident is stored.", "Incidents exist only for analysed missions. Run the deterministic "
                    "analysis of a mission from the AI Analyst workspace, then press Refresh.")
        _coverage(fleet)
        return
    if ss.ii_incident is not None and ss.ii_incident not in by_id:     # gone after a Refresh
        ss.ii_incident = None

    split = st.container(key="ii_split")       # side by side from 1280px, stacked below (aegis.css)
    left, right = split.columns([5, 7], gap="medium")
    with left:
        _queue(rows, visible)
    with right:
        if ss.ii_incident is None:
            empty_state("No incident is open.",
                        "Select a row in the queue, or choose an incident ID above it. Its evidence is read once "
                        "and kept until you press Refresh.")
        else:
            _detail(by_id[ss.ii_incident], visible_ids={r.incident_id for r in visible})
    _coverage(fleet)


def _deep_link(by_id: dict[str, IncidentRow]) -> None:
    """``?incident=<id>`` opens that incident; the URL follows the selection, so it can be shared."""
    asked = st.query_params.get("incident")
    if asked and asked != ss.get("_ii_link_seen"):
        ss._ii_link_seen = asked
        if asked in by_id:
            _select(asked)
        else:
            ss._ii_link_missing = asked
    selected = ss.get("ii_incident")
    if selected in by_id and st.query_params.get("incident") != selected:
        st.query_params["incident"] = selected
        ss._ii_link_seen = selected


# ---------------------------------------------------------------- filters and queue
def _filters(fleet: FleetIncidents, rows: list[IncidentRow]) -> IncidentFilter:
    opts = filter_options(fleet, rows)
    for key, allowed in (("ii_f_mission", opts.missions), ("ii_f_loc", opts.locations), ("ii_f_rule", opts.rules)):
        ss[key] = [v for v in ss[key] if v in allowed]           # drop values the data no longer has
    with st.container(key="ii_filters"):
        c1, c2, c3, c4 = st.columns([2.2, 1.6, 1.6, 2])
        c1.text_input("Search", key="ii_f_text", placeholder="ID, title, reason, location", on_change=_bump_queue)
        c2.multiselect("Severity", LEVELS, key="ii_f_level", placeholder="All severities", on_change=_bump_queue,
                       format_func=lambda lv: f"{SEVERITY_GLYPH[lv]} {lv}")
        c3.multiselect("Review status", list(ReviewStatus), key="ii_f_review", placeholder="Any review",
                       on_change=_bump_queue, format_func=lambda s: ReviewStatus(s).value.replace("_", " "))
        c4.multiselect("Mission", opts.missions, key="ii_f_mission", placeholder="All missions", on_change=_bump_queue)
        with st.expander("More filters: automatic status, location, rule, data source"):
            d1, d2, d3, d4 = st.columns(4)
            d1.selectbox("Automatic status", [ANY, *AUTO_STATUSES], key="ii_f_auto", on_change=_bump_queue)
            d2.multiselect("Location", opts.locations, key="ii_f_loc", placeholder="All locations",
                           on_change=_bump_queue)
            d3.multiselect("Rule", opts.rules, key="ii_f_rule", placeholder="All rules", on_change=_bump_queue,
                           format_func=lambda r: f"Rule {r}")
            d4.selectbox("Data source", [ANY, *SOURCES], key="ii_f_source", on_change=_bump_queue)
    return IncidentFilter(missions=frozenset(ss.ii_f_mission), levels=frozenset(ss.ii_f_level),
                          auto_status=None if ss.ii_f_auto == ANY else ss.ii_f_auto,
                          review=frozenset(ReviewStatus(s) for s in ss.ii_f_review),
                          locations=frozenset(ss.ii_f_loc), rules=frozenset(ss.ii_f_rule),
                          source=None if ss.ii_f_source == ANY else ss.ii_f_source, text=ss.ii_f_text)


def _queue_meta(rows: list[IncidentRow], visible: list[IncidentRow], fleet: FleetIncidents,
                flt: IncidentFilter) -> None:
    s = summarise(visible)
    levels = " ".join(f"{severity_badge(lv)} <b>{n}</b>" for lv, n in s.by_level.items() if n)
    shown = f"<b>{s.total}</b> of {len(rows)} incident(s)" if flt.active else f"<b>{s.total}</b> incident(s)"
    st.markdown(f'<div class="queue-meta"><span>{shown} across {len(fleet.missions)} mission(s)</span>'
                f"<span><b>{s.awaiting_review}</b> awaiting review</span><span><b>{s.open}</b> open</span>"
                f"<span>{levels}</span></div>", unsafe_allow_html=True)
    if flt.active:
        st.button("Clear filters", key="ii_clear", on_click=_clear_filters)
    missing = ss.pop("_ii_link_missing", None)
    if missing:
        error_state(f"Incident {missing} from the link is not stored.",
                    "It may belong to another database, or the link may be mistyped.",
                    "Choose an incident from the queue.")


def _queue(rows: list[IncidentRow], visible: list[IncidentRow]) -> None:
    ids = [r.incident_id for r in rows]
    _optional_select("Open incident", ids, "ii_incident", "Choose an incident ID",
                     lambda i: f"{i} · {_title_of(rows, i)}", on_change=_bump_queue)
    if not visible:
        empty_state("No incident matches the filters.", "Clear or widen the filters to see the queue again.")
        return
    df = pd.DataFrame([{"": "▸" if r.incident_id == ss.ii_incident else "",
                        "Severity": f"{SEVERITY_GLYPH[r.level]} {r.level}", "Incident": r.incident_id,
                        "Title": r.title, "Location": r.location, "Opened (site)": ts_seconds(r.opened_at),
                        "Review": r.review.value, "Auto": r.auto_status} for r in visible])
    key = f"ii_queue_{ss._ii_qv}"
    visible_ids = [r.incident_id for r in visible]

    def picked() -> None:
        state = ss.get(key)
        chosen = state.selection.rows if state is not None else []
        if chosen and 0 <= chosen[0] < len(visible_ids):
            ss.ii_incident = visible_ids[chosen[0]]

    st.dataframe(df, key=key, on_select=picked, selection_mode="single-row", hide_index=True, width="stretch",
                 height=min(QUEUE_HEIGHT, 38 + 35 * len(df)),
                 column_config={"": st.column_config.TextColumn("", width=24),
                                "Severity": st.column_config.TextColumn("Severity", width="small"),
                                "Incident": st.column_config.TextColumn("Incident", width="medium"),
                                "Title": st.column_config.TextColumn("Title", width="large")})
    st.caption("Ordered: review NEW first, then severity, then most recently opened. Select a row, or choose an ID "
               "above (keyboard).")


def _title_of(rows: list[IncidentRow], incident_id: str) -> str:
    title = next((r.title for r in rows if r.incident_id == incident_id), "")
    return title if len(title) <= 60 else title[:59] + "…"


# ---------------------------------------------------------------- detail
def _detail(row: IncidentRow, visible_ids: set[str]) -> None:
    try:
        d = evidence_reader().dossier(row.incident_id)
    except EvidenceNotFoundError as exc:
        error_state(f"Incident {row.incident_id} could not be opened.", str(exc),
                    "Press Refresh: the stored data may have changed since the queue was read.")
        return
    if ss.get("_ii_detail_for") != row.incident_id:      # a new incident: reset its inner selections
        ss._ii_detail_for = row.incident_id
        ss.pop("ii_node", None)
        ss.pop("ii_frame", None)
    i = d.incident
    hidden = "" if row.incident_id in visible_ids else '<span class="prov readonly">Hidden by filters</span>'
    st.markdown(f'<div class="detail-head">{severity_badge(i.level.name)}{id_ref(i.incident_id, "incident")}'
                f"{state_badge(i.auto_status.value)}{state_badge(d.review.review.status.value)}"
                f"{prov_tags(provenance_kinds(d.provenance))}{hidden}"
                f'<div class="t">{esc(i.title)}</div></div>', unsafe_allow_html=True)
    tabs = st.tabs(["Summary", "Timeline", "Evidence", "Frames", "Telemetry", "Notifications", "Review",
                    "Provenance"])
    sections: list[Callable[[IncidentDossier], None]] = [_summary, _timeline, _evidence, _frames, _telemetry,
                                                         _notifications, _review, _provenance]
    for tab, section in zip(tabs, sections, strict=True):
        with tab:
            section(d)


def _summary(d: IncidentDossier) -> None:
    i, m = d.incident, d.mission
    st.markdown(kv_html([
        ("Mission", f"{id_ref(m.mission_id, 'mission')} {esc(m.mission_name)}"),
        ("Mission status", state_badge(m.status.value)),
        ("Location", esc(i.location)),
        ("Opened (site)", esc(ts_seconds(i.opened_at))), ("Last seen (site)", esc(ts_seconds(i.last_seen))),
        ("Closed (site)", esc(ts_seconds(i.closed_at) if i.closed_at else "not closed: still open at mission end")),
        ("Rules", esc(", ".join(f"Rule {r}" for r in i.rule_ids))),
        ("Evidence", esc(f"{len(i.evidence_hit_ids)} rule hit(s) · {len(d.frames)} frame(s) · "
                         f"{len(d.notifications)} notification(s)")),
    ], columns=2), unsafe_allow_html=True)
    st.markdown('<div class="eyebrow" style="margin-top:8px">Reason (stored)</div>', unsafe_allow_html=True)
    verbatim(i.reason)
    st.markdown('<div class="eyebrow" style="margin-top:8px">Recommended action (stored rule text)</div>',
                unsafe_allow_html=True)
    verbatim(i.recommendation)
    if d.truncated:
        st.markdown('<div class="notice warn"><div>This dossier is truncated; see Provenance.</div></div>',
                    unsafe_allow_html=True)
    c1, c2, _ = st.columns([1, 1, .4])
    c1.button("Ask the AI Analyst", key="ii_ask", width="stretch", on_click=navigate,
              args=("AI analyst",), kwargs={"an_mission": i.mission_id},
              help="Opens the AI Analyst with this incident's mission selected. Nothing is sent until you "
                   "ask a question.")
    c2.button("Open in Mission Control", key="ii_mission", width="stretch", on_click=navigate,
              args=("Video intelligence",), kwargs={"vi_mission": i.mission_id},
              help="Opens this incident's mission in Mission Control.")


def _timeline(d: IncidentDossier) -> None:
    events = timeline(d)
    chart = investigation_timeline(events)
    if chart is not None:
        # An explicit pixel height: inside a tab that is hidden when it first renders, a chart sized
        # to its content measures 0 px and its lanes collapse onto one row.
        lanes = len({e.lane for e in events})
        st.altair_chart(chart, width="stretch", height=34 * lanes + 130)
    df = pd.DataFrame([{"Time (site)": ts_seconds(e.at), "Event": e.kind,
                        "Level": e.level or "", "ID": e.subject_id, "What": e.text, "Frame": e.frame_id or ""}
                       for e in events])
    st.dataframe(df, hide_index=True, width="stretch", height=min(360, 38 + 35 * len(df)))
    st.caption("Event times are site-local, as recorded. Review actions are system time (UTC) and are listed under "
               "Review, not on this axis.")


def _evidence(d: IncidentDossier) -> None:
    graph = evidence_graph(d)
    node_ids = [n.id for n in graph.nodes if n.kind != "more"]
    clicked = evidence_graph_view(graph, selected=ss.get("ii_node"), key="ii_graph",
                                  label=f"Evidence relationships of {d.incident.incident_id}")
    if clicked in node_ids:
        ss.ii_node = clicked                       # before the select box below is created
    st.markdown(graph_summary_html(graph), unsafe_allow_html=True)
    kinds = {n.id: n.kind for n in graph.nodes}
    chosen = _optional_select("Inspect evidence", node_ids, "ii_node",
                              "Choose an evidence ID, or select a node in the graph",
                              lambda n: f"{kinds.get(n, '')} · {n}")
    if chosen:
        _inspect(d, chosen)
    with st.expander("Full evidence chain (text)", expanded=not chosen):
        st.markdown(evidence_chain_html(d), unsafe_allow_html=True)


def _optional_select(label: str, options: list[str], key: str, placeholder: str,
                     format_func: Callable[[str], str], on_change: Callable[[], None] | None = None) -> str | None:
    """A select box that starts empty. Session state may already hold its value (a graph click,
    a queue row, a link): then no default is passed, because Streamlit refuses a default and a
    session value set in code together."""
    if ss.get(key) in options:
        return st.selectbox(label, options, key=key, placeholder=placeholder, format_func=format_func,
                            on_change=on_change)
    return st.selectbox(label, options, index=None, key=key, placeholder=placeholder, format_func=format_func,
                        on_change=on_change)


def _inspect(d: IncidentDossier, evidence_id: str) -> None:
    """Show one record of this dossier (no further read)."""
    hit = next((h for h in d.hits if h.hit_id == evidence_id), None)
    frame = next((f for f in d.frames if f.frame.frame_id == evidence_id), None)
    tel = next((t for f in d.frames for t in f.telemetry if t.telemetry_id == evidence_id), None)
    note = next((n for n in d.notifications if n.notification_id == evidence_id), None)
    with st.container(border=True, key="ii_inspector"):
        if hit is not None:
            st.markdown(hit_html(hit, [b for b in d.basis if b.hit_id == hit.hit_id]), unsafe_allow_html=True)
        elif frame is not None:
            st.markdown(frame_record_html(frame), unsafe_allow_html=True)
            verbatim(frame.frame.description)
        elif tel is not None:
            st.markdown(telemetry_html(tel), unsafe_allow_html=True)
        elif note is not None:
            st.markdown(notification_html(note), unsafe_allow_html=True)
        elif evidence_id.startswith("rule:"):
            rule = int(evidence_id.split(":", 1)[1])
            hits = [h for h in d.hits if h.rule_id == rule]
            st.markdown(f"<b>Rule {rule}</b> · {len(hits)} hit(s) in this incident", unsafe_allow_html=True)
            for h in hits:
                st.markdown(f'<div class="row">{severity_badge(h.level.name)} {id_ref(h.hit_id)} '
                            f'<span class="muted mono">{esc(ts_seconds(h.timestamp))}</span> {esc(h.title)}</div>',
                            unsafe_allow_html=True)
        else:
            st.markdown(f"{id_ref(evidence_id, 'incident')} is the incident itself; see Summary.",
                        unsafe_allow_html=True)


def _frames(d: IncidentDossier) -> None:
    if not d.frames:
        empty_state("No frame is linked to this incident.", "The incident record lists its rule hits only.")
        return
    hits_in = {f.frame.frame_id: sum(h.frame_id == f.frame.frame_id for h in d.hits) for f in d.frames}
    df = pd.DataFrame([{"Frame": f.frame.frame_id, "Time (site)": ts_seconds(f.frame.timestamp),
                        "Location": f.frame.location_id or "not reported", "Detections": len(f.detections),
                        "Hits (this incident)": hits_in[f.frame.frame_id],
                        "Telemetry": f.telemetry_link.quality.value if f.telemetry_link else "NOT CORRELATED",
                        "Description": f.frame.description} for f in d.frames])
    st.dataframe(df, hide_index=True, width="stretch", height=min(300, 38 + 35 * len(df)),
                 column_config={"Description": st.column_config.TextColumn("Description", width="large")})
    ids = [f.frame.frame_id for f in d.frames]
    frame_id = _optional_select("Open frame evidence", ids, "ii_frame",
                                "Choose a frame to see every rule hit in it, across incidents", str)
    if frame_id:
        _frame_evidence(frame_id, d.incident.incident_id)


def _frame_evidence(frame_id: str, current: str) -> None:
    try:
        fe = evidence_reader().frame(frame_id)
    except AegisError as exc:
        error_state(f"Frame {frame_id} could not be read.", str(exc), "Press Refresh and try again.")
        return
    with st.container(border=True, key="ii_frame_panel"):
        st.markdown(frame_record_html(fe.record), unsafe_allow_html=True)
        st.markdown('<div class="eyebrow" style="margin-top:6px">Description (stored text, verbatim)</div>',
                    unsafe_allow_html=True)
        verbatim(fe.record.frame.description)
        st.markdown(f'<div class="eyebrow" style="margin-top:10px">Rule hits in this frame ({len(fe.hits)})</div>',
                    unsafe_allow_html=True)
        if not fe.hits:
            st.caption("No rule fired on this frame.")
        basis = {h.hit_id: [b for b in fe.basis if b.hit_id == h.hit_id] for h in fe.hits}
        for h in fe.hits:
            owner = fe.incident_of_hit.get(h.hit_id)
            st.markdown(hit_html(h, basis[h.hit_id]), unsafe_allow_html=True)
            if owner and owner != current:
                st.button(f"Open incident {owner}", key=f"ii_goto_{h.hit_id}", on_click=_select, args=(owner,))
            elif owner:
                st.caption("Part of this incident.")
            else:
                st.caption("Not part of any incident.")
        if fe.notifications:
            st.markdown('<div class="eyebrow" style="margin-top:10px">Notifications from this frame</div>',
                        unsafe_allow_html=True)
            for n in fe.notifications:
                st.markdown(notification_html(n), unsafe_allow_html=True)


def _telemetry(d: IncidentDossier) -> None:
    rows = []
    for f in d.frames:
        link = f.telemetry_link
        tel = f.telemetry[0] if f.telemetry else None
        rows.append({"Frame": f.frame.frame_id, "Frame time (site)": ts_seconds(f.frame.timestamp),
                     "Correlation": link.quality.value if link else "NOT CORRELATED",
                     "Telemetry": (link.telemetry_id if link else None) or "",
                     "Offset (s)": link.offset_seconds if link else None,
                     "Zone conflict": "yes" if link and link.location_conflict else "",
                     "Battery %": tel.battery_pct if tel else None, "Altitude (m)": tel.altitude_m if tel else None,
                     "Note": link.note if link else "The frame has not been correlated with telemetry."})
    if not rows:
        empty_state("No frame, so no telemetry.", "Telemetry is linked through the incident's frames.")
        return
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch", height=min(330, 38 + 35 * len(rows)),
                 column_config={"Note": st.column_config.TextColumn("Note", width="large"),
                                "Offset (s)": st.column_config.NumberColumn("Offset (s)", format="%.1f")})
    tolerance = next((f.telemetry_link.tolerance_seconds for f in d.frames if f.telemetry_link), None)
    if tolerance is not None:
        st.caption(f"Correlation tolerance {tolerance:g} s. EXACT: same second; APPROXIMATE: within the tolerance; "
                   "MISSING: nothing within it. Values are recorded telemetry, never interpolated.")


def _notifications(d: IncidentDossier) -> None:
    if not d.notifications:
        empty_state("No notification was raised for this incident.",
                    "Notifications are stored records only; nothing is sent outside the dashboard.")
        return
    df = pd.DataFrame([{"Notification": n.notification_id, "Kind": n.kind.value, "Level": n.level.name,
                        "Time (site)": ts_seconds(n.timestamp), "Title": n.title, "Recommendation": n.recommendation,
                        "Hit": n.hit_id, "Frame": n.frame_id} for n in d.notifications])
    st.dataframe(df, hide_index=True, width="stretch")
    st.caption("Stored notification records. External delivery (SMS, e-mail, pager) does not exist in this build.")


def _review(d: IncidentDossier) -> None:
    a, b = st.columns(2, gap="medium")
    with a:
        stored_review_panel(d.review, key=f"ii_stored_{d.incident.incident_id}")
    with b:
        sessions: dict[str, SessionReview] = ss.ii_sessions
        incident_id = d.incident.incident_id
        review = sessions.get(incident_id)
        if review is None or (review.stored_status is not d.review.review.status and not review.steps):
            review = sessions[incident_id] = SessionReview(incident_id, d.review.review.status)
        session_review_panel(review, key=f"ii_sim_{incident_id}")
        if review.steps:
            st.button("Discard this simulation", key="ii_sim_discard", on_click=_discard_session, args=(incident_id,))


def _discard_session(incident_id: str) -> None:
    ss.ii_sessions.pop(incident_id, None)


def _provenance(d: IncidentDossier) -> None:
    st.markdown(provenance_html(d), unsafe_allow_html=True)
    st.caption(f"Dossier read {utc(evidence_reader().read_at)} with the queue; Refresh re-reads it. The fingerprint "
               "changes if and only if the dossier's content does.")


# ---------------------------------------------------------------- coverage
def _coverage(fleet: FleetIncidents) -> None:
    items = coverage(fleet)
    zero = sum(1 for c in items if c.analysed and c.incidents == 0)
    unanalysed = sum(1 for c in items if not c.analysed)
    with st.expander(f"Mission coverage: {len(items)} mission(s) · {unanalysed} not analysed · "
                     f"{zero} analysed with no incident"):
        st.dataframe(pd.DataFrame([{"Mission": c.mission_id, "Name": c.mission_name, "Status": c.status,
                                    "Source": c.source, "Analysed": "yes" if c.analysed else "no",
                                    "Incidents": c.incidents, "Note": c.note} for c in items]),
                     hide_index=True, width="stretch")
