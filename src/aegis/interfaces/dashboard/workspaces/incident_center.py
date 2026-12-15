"""Incident center (Simulation Lab · Session Incidents): the scripted session's incidents, their
evidence and a review workflow held in this browser session only.

Two statuses, kept apart on purpose:
- automatic status (open/closed): set by the incident manager when a situation goes quiet;
- review status (NEW → ACKNOWLEDGED → INVESTIGATING → RESOLVED / FALSE ALARM): set only
  by an operator, recorded with an audit event in the SIMULATION review store, which is
  in memory for this session (``state.review_store``) and never the configured database.
Stored mission incidents are in Incident Intelligence.
"""
from __future__ import annotations

from collections.abc import Callable

import streamlit as st

from aegis.application.incidents import get_incident
from aegis.core.exceptions import AegisError
from aegis.domain.incidents.entities import Incident
from aegis.domain.incidents.review import ReviewStatus, allowed_next, incident_reference
from aegis.interfaces.dashboard.components.cards import (
    badge,
    card,
    empty,
    esc,
    incident_card,
    notice,
    panel_head,
    section,
)
from aegis.interfaces.dashboard.components.tables import show_table
from aegis.interfaces.dashboard.constants import LEVELS, LOCATIONS
from aegis.interfaces.dashboard.context import DashboardContext
from aegis.interfaces.dashboard.formatting import inc_id, utc
from aegis.interfaces.dashboard.health import storage_label
from aegis.interfaces.dashboard.services import audit_rows, evidence_table, note_rows, table_for
from aegis.interfaces.dashboard.state import pick_incident, review_store, reviews, ss

REVIEW_LABEL = {s: s.value.replace("_", " ").title() for s in ReviewStatus}


def _defaults() -> None:
    for key, value in (("inc_status", "All"), ("inc_levels", []), ("inc_locs", []),
                       ("inc_review", []), ("inc_text", "")):
        ss.setdefault(key, value)


def render(ctx: DashboardContext) -> None:
    _defaults()
    store = review_store()
    service = reviews()
    review_of = {i.id: service.review_of(incident_reference(i)) for i in ctx.incidents}
    notice("<b>Simulation.</b> Incidents of the scripted session replay. Reviews recorded here are held in memory "
           "for this browser session only: they are never written to the database and never change a stored "
           "review. Stored mission incidents are in <b>Incident Intelligence</b>.", kind="sim", label="SIMULATED")

    with st.container(key="panel_inc_filters"):
        f1, f2, f3, f4, f5 = st.columns([1.2, 1.5, 1.4, 1.5, 1.4])
        with f1:
            st.caption("Automatic status")
            with st.container(key="status_wrap"):
                st.radio("Status", ["All", "Open", "Closed"], horizontal=True, key="inc_status",
                         label_visibility="collapsed")
        f2.multiselect("Priority", LEVELS, key="inc_levels", placeholder="All priorities")
        f3.multiselect("Location", LOCATIONS, key="inc_locs", placeholder="All locations")
        f4.multiselect("Review status", list(ReviewStatus), key="inc_review", placeholder="Any review status",
                       format_func=lambda s: REVIEW_LABEL[ReviewStatus(s)])
        f5.text_input("Search title or reason", key="inc_text", placeholder="van, Gate A ...")

    text = ss.inc_text.strip().lower()
    visible = [i for i in sorted(ctx.incidents, key=lambda i: i.opened_at, reverse=True)
               if (ss.inc_status == "All" or i.status == ss.inc_status.lower())
               and (not ss.inc_levels or i.level.name in ss.inc_levels)
               and (not ss.inc_locs or i.location in ss.inc_locs)
               and (not ss.inc_review or review_of[i.id].status in ss.inc_review)
               and (not text or text in i.title.lower() or text in i.reason.lower())]

    selected = get_incident(ctx.pipeline, ss.sel_inc) if ss.sel_inc is not None else None
    if ss.sel_inc is not None and selected is None:
        st.warning(f"{inc_id(ss.sel_inc)} is not in the current session (the day was reset or replayed).")
    if selected:
        _incident_detail(ctx, selected, storage_label(store.database_path, store.is_persistent))

    st.markdown(f"**{len(visible)} incident(s)** of {len(ctx.incidents)}")
    if not ctx.incidents:
        empty("Incidents are raised when observations trigger security rules. Load the scripted day from the "
              "sidebar.", why="No incidents in this session.")
    elif not visible:
        empty("Clear a filter to see more incidents.", why="No incident matches every filter.")
    for start in range(0, len(visible), 2):
        for col, i in zip(st.columns(2), visible[start:start + 2], strict=False):
            with col:
                card(f"inc_{i.id}", incident_card(i, ss.sel_inc == i.id, review=review_of[i.id].status.value),
                     pick_incident, (i.id,), action="HIDE DETAILS" if ss.sel_inc == i.id else "SHOW DETAILS ▾")

    with st.expander("Notification history (everything the owner was sent)"):
        notes = table_for(ctx.pipeline, "notifications")
        if notes.empty:
            empty("No notifications yet.")
        else:
            show_table(notes)


def _incident_detail(ctx: DashboardContext, sel: Incident, where: str) -> None:
    frames_df, names = evidence_table(ctx.pipeline, sel)
    with st.container(key="panel_detail"):
        panel_head(f"{inc_id(sel.id)} · full story", "why it fired, the evidence, the review")
        st.markdown(incident_card(sel, True, cta=False), unsafe_allow_html=True)
        rules_txt = "<br>".join(f"<b style='display:inline;color:var(--text);letter-spacing:0;font-size:.85rem'>"
                                f"Rule #{rid}</b> · {esc(n)}" for rid, n in sorted(names.items()))
        st.markdown(f'<div class="why"><b>WHY WAS I ALERTED?</b>{rules_txt or "No rule detail recorded."}<br>'
                    f'<span style="color:var(--muted)">{sel.observations} observation(s) were merged into this one '
                    f'incident, so the owner is notified only when something new is learned.</span></div>',
                    unsafe_allow_html=True)
        st.markdown("**Evidence: the observations behind this incident**")
        if frames_df.empty:
            empty("No evidence observations recorded.")
        else:
            show_table(frames_df)
        st.markdown("**Video-frame evidence**")
        empty("Incidents are raised by the observation pipeline. Stored video-mission frames are not yet run "
              "through perception and rules, so no video frame is linked to this incident. Search frames by "
              "time and location in Video intelligence.", why="No video frame is linked.")
        _review(sel, where)
        st.button("Close details", key="close_detail", on_click=pick_incident, args=(sel.id,))


def _review(sel: Incident, where: str) -> None:
    ref = incident_reference(sel)
    service = reviews()
    record = service.record(ref)
    review = record.review
    section("Review", f"Stored in {where} · reference {ref}")
    notice(f"Review status <b>{esc(REVIEW_LABEL[review.status])}</b> · assigned to "
           f"<b>{esc(review.assignee or 'nobody')}</b> · last change {esc(utc(review.updated_at))}. "
           "Operator names are self-declared: AEGIS has no user accounts yet.", kind="warn",
           label=review.status.value)
    if ss.get("review_error"):
        st.error(ss.pop("review_error"))
    if ss.get("review_ok"):
        st.success(ss.pop("review_ok"))

    st.text_input("Your name (recorded in the audit trail)", key="operator", max_chars=80)
    options = allowed_next(review.status)
    a, b, c = st.columns(3)
    with a, st.form(f"status_{sel.id}", clear_on_submit=True):
        st.markdown("**Change review status**")
        target = st.selectbox("New status", options, format_func=lambda s: REVIEW_LABEL[s],
                              key=f"rv_target_{sel.id}")
        reason = st.text_input("Reason (optional)", key=f"rv_reason_{sel.id}", max_chars=500)
        if st.form_submit_button("Apply status change", type="primary", key=f"rv_apply_{sel.id}"):
            _apply(lambda: service.change_status(ref, target, ss.operator, reason),
                   f"{inc_id(sel.id)} moved to {REVIEW_LABEL[target]}.")
    with b, st.form(f"assign_{sel.id}", clear_on_submit=True):
        st.markdown("**Assign**")
        assignee = st.text_input("Assignee", key=f"rv_assignee_{sel.id}", max_chars=80,
                                 placeholder="Shift supervisor")
        if st.form_submit_button("Assign incident", key=f"rv_assign_btn_{sel.id}"):
            _apply(lambda: service.assign(ref, assignee, ss.operator), f"{inc_id(sel.id)} assigned to {assignee}.")
    with c, st.form(f"note_{sel.id}", clear_on_submit=True):
        st.markdown("**Add note**")
        text = st.text_area("Note", key=f"rv_note_{sel.id}", max_chars=2000, height=68,
                            placeholder="What was checked, follow-up, handover context ...")
        if st.form_submit_button("Save note", key=f"rv_note_btn_{sel.id}"):
            _apply(lambda: service.add_note(ref, text, ss.operator), "Note saved.")

    n, h = st.columns(2)
    with n:
        st.markdown(f"**Notes** ({len(record.notes)})")
        if record.notes:
            show_table(note_rows(record.notes))
        else:
            empty("No notes yet.")
    with h:
        st.markdown(f"**Audit history** ({len(record.audit)}) {badge('APPEND-ONLY') if record.audit else ''}",
                    unsafe_allow_html=True)
        if record.audit:
            show_table(audit_rows(record.audit))
        else:
            empty("No operator action has been recorded for this incident.")


def _apply(action: Callable[[], object], success: str) -> None:
    """Run a review action; report the stored result or the reason it was refused, then rerun."""
    try:
        action()
    except AegisError as exc:
        ss.review_error = f"Not saved: {exc}"
    else:
        ss.review_ok = success
    st.rerun()
