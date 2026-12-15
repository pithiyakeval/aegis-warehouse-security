"""Incident review panels for stored incidents.

``stored_review_panel`` takes a ``ReviewView`` (data, never a service), so it cannot
write: the stored status, assignee, notes and audit trail are shown with every control
disabled and the reason stated.

``session_review_panel`` is the simulation: a ``SessionReview`` held in this browser
session only, using the stored workflow's transition rules. It never reaches a database.
"""
from __future__ import annotations

import streamlit as st

from aegis.application.evidence import ReviewView
from aegis.core.exceptions import AegisError
from aegis.domain.incidents.review import ReviewStatus
from aegis.interfaces.dashboard.components.primitives import (
    esc,
    id_ref,
    kv_html,
    prov_tags,
    state_badge,
)
from aegis.interfaces.dashboard.formatting import utc
from aegis.interfaces.dashboard.session_review import SessionReview

STORED_DISABLED_REASON = ("Review actions for stored incidents are disabled in this build, pending an approved "
                          "controlled test. This panel shows the stored review exactly as recorded.")
SESSION_NOTICE = ("Simulation only: held in this browser session, never written to the database, and gone when "
                  "the session ends. It starts from the stored status and follows the same transition rules.")


def _label(status: ReviewStatus) -> str:
    return status.value.replace("_", " ").title()


def stored_review_panel(view: ReviewView, key: str) -> None:
    r = view.review
    st.markdown(f'<div class="detail-head"><span class="eyebrow">Stored review</span>{prov_tags(("stored", "read-only"))}'
                "</div>", unsafe_allow_html=True)
    st.markdown(kv_html([("Status", state_badge(r.status.value)), ("Assignee", esc(r.assignee or "nobody")),
                         ("Version", esc(r.version)),
                         ("Last change", esc(utc(r.updated_at) if r.updated_at else "never reviewed"))], columns=2),
                unsafe_allow_html=True)
    with st.container(key=f"{key}_disabled"):
        c1, c2 = st.columns(2)
        c1.selectbox("Status", [_label(r.status)], disabled=True, key=f"{key}_status",
                     help=STORED_DISABLED_REASON)
        c2.text_input("Assignee", value=r.assignee or "", disabled=True, key=f"{key}_assignee",
                      help=STORED_DISABLED_REASON)
        st.text_area("Note", value="", disabled=True, key=f"{key}_note", height=68, help=STORED_DISABLED_REASON)
        st.button("Apply to stored review", disabled=True, key=f"{key}_apply", help=STORED_DISABLED_REASON)
    st.caption(STORED_DISABLED_REASON)

    st.markdown(f'<div class="eyebrow" style="margin-top:10px">Notes ({len(view.notes)})</div>', unsafe_allow_html=True)
    if not view.notes:
        st.caption("No stored note.")
    for n in view.notes:
        st.markdown(f'<div class="row muted mono">{esc(utc(n.created_at))} · {esc(n.author)}</div>'
                    f'<div class="verbatim">{esc(n.text)}</div>', unsafe_allow_html=True)
    st.markdown(f'<div class="eyebrow" style="margin-top:10px">Audit trail ({len(view.audit)}, append-only, UTC)</div>',
                unsafe_allow_html=True)
    if not view.audit:
        st.caption("No stored operator action for this incident.")
    for a in view.audit:
        e = a.event
        change = f" · {e.from_status.value} → {e.to_status.value}" if e.from_status and e.to_status else ""
        st.markdown(f'<div class="nitem" style="--c:var(--text-secondary)"><div class="nh">{id_ref(a.audit_id)}'
                    f"<b>{esc(e.action.value)}</b><span>{esc(utc(e.created_at))}</span><span>by {esc(e.actor)}</span>"
                    f'{esc(change)}</div><div class="na">{esc(e.detail)}</div></div>', unsafe_allow_html=True)


def session_review_panel(review: SessionReview, key: str) -> None:
    st.markdown(f'<div class="detail-head"><span class="eyebrow">Simulation review</span>'
                f'{prov_tags(("session", "simulated"))}</div>', unsafe_allow_html=True)
    st.markdown(f'<div class="notice sim"><div>{esc(SESSION_NOTICE)}</div></div>', unsafe_allow_html=True)
    st.markdown(kv_html([("Simulated status", state_badge(review.status.value)),
                         ("Simulated assignee", esc(review.assignee or "nobody")),
                         ("Started from", esc(f"stored status {review.stored_status.value}")),
                         ("Steps", esc(len(review.steps)))], columns=2), unsafe_allow_html=True)
    with st.form(f"{key}_form", clear_on_submit=True, border=False):
        c1, c2, c3 = st.columns(3)
        actor = c1.text_input("Your name", key=f"{key}_actor", max_chars=80)
        choices = list(review.choices())
        target = c2.selectbox("Status", choices, key=f"{key}_status", format_func=_label)
        assignee = c3.text_input("Assign to", key=f"{key}_assignee", max_chars=80)
        note = st.text_area("Note", key=f"{key}_note", height=68, max_chars=2000)
        submitted = st.form_submit_button("Record in this session", type="primary")
    if submitted:
        try:
            review.record(actor, ReviewStatus(target), assignee, note)
        except AegisError as exc:
            st.error(str(exc))
        else:
            st.rerun()
    if review.steps:
        st.markdown('<div class="eyebrow" style="margin-top:6px">Session steps (UTC, not stored)</div>',
                    unsafe_allow_html=True)
        for s in reversed(review.steps):
            change = (f"{s.from_status.value} → {s.to_status.value}" if s.from_status is not s.to_status
                      else f"status kept {s.to_status.value}")
            extra = f" · assigned to {s.assignee}" if s.assignee else ""
            st.markdown(f'<div class="nitem" style="--c:var(--prov-simulated)"><div class="nh"><b>SESSION</b>'
                        f"<span>{esc(utc(s.at))}</span><span>by {esc(s.actor)}</span><span>{esc(change + extra)}</span>"
                        f'</div>{f"<div class=verbatim>{esc(s.note)}</div>" if s.note else ""}</div>',
                        unsafe_allow_html=True)
