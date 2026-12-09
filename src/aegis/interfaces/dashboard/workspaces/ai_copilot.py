"""AI copilot: evidence-grounded Q&A over observations, incidents and stored missions.

Deterministic keyword retrieval (``aegis.application.copilot``), not an LLM, and
labelled as such. Every answer shows the evidence IDs and rows it was built from
and the limitations that apply.
"""
from __future__ import annotations

import pandas as pd
import streamlit as st

from aegis.interfaces.dashboard.components.cards import empty, esc, notice, section
from aegis.interfaces.dashboard.components.tables import show_table
from aegis.interfaces.dashboard.constants import QUESTION_CHIPS
from aegis.interfaces.dashboard.context import DashboardContext
from aegis.interfaces.dashboard.state import run_question, ss


def render(ctx: DashboardContext) -> None:
    notice("Answers come from <b>deterministic keyword retrieval</b> over the current session's observations and "
           "incidents and the stored missions. <b>This copilot uses no language model</b>: nothing is generated "
           "beyond the records cited below. For a language-model investigation of a stored mission, use the "
           "<b>AI analyst</b>.", kind="warn", label="DETERMINISTIC")
    section("Ask a question", "Pick an example or type your own")
    for start in range(0, len(QUESTION_CHIPS), 4):
        row = list(enumerate(QUESTION_CHIPS))[start:start + 4]
        for col, (n, (short, full)) in zip(st.columns(4), row, strict=False):
            col.button(short, key=f"ex_{n}", on_click=run_question, args=(full,), width="stretch", help=full)
    with st.form("ask"):
        q = st.text_input("Your question", key="ask_q", max_chars=300,
                          placeholder="Was there any suspicious activity near Gate A?")
        if st.form_submit_button("Ask", type="primary"):
            if q.strip():
                run_question(q)
            else:
                ss.ask_error = "Type a question first, or pick one of the examples above."
    if ss.get("ask_error"):
        st.error(ss.pop("ask_error"))

    res = ss.answer
    if res is None:
        empty("Ask about objects, locations, incidents, time windows, battery, stored missions or video frames.",
              why="No question asked yet.")
    else:
        with st.container(key="answer_box"):
            st.markdown(f"**Q:** {esc(res.question or '(empty)')}")
            st.markdown(res.answer)
        a, b = st.columns([1.2, 1])
        with a:
            st.markdown(f"**Evidence IDs** ({len(res.evidence_ids)})")
            if res.evidence_ids:
                st.markdown(" ".join(f'<span class="ref">{esc(i)}</span>' for i in res.evidence_ids[:60])
                            + (" …" if len(res.evidence_ids) > 60 else ""), unsafe_allow_html=True)
            else:
                st.caption("No record supports this answer directly.")
        with b:
            st.markdown("**Limitations**")
            for limit in res.limitations:
                st.markdown(f"- {esc(limit)}")
        if res.rows:
            st.markdown("**Supporting records** (timestamps are site time)")
            show_table(pd.DataFrame(res.rows))
    if ss.history:
        st.caption("Recent questions (click to ask again)")
        for n, h in enumerate(reversed(ss.history)):
            st.button(f"↺  {h}", key=f"hist_{n}", on_click=run_question, args=(h,))
    with st.expander("What can I ask?"):
        st.markdown("- **Objects:** what was in the video, how many times a vehicle came\n"
                    "- **Places:** everything at Gate A, suspicious activity near Zone C\n"
                    "- **Time:** yesterday, or between midnight and 2 AM (windows can wrap midnight)\n"
                    "- **Incidents:** alerts, critical incidents, suspicious activity\n"
                    "- **Drone:** battery level and low-battery alerts\n"
                    "- **Missions:** which missions are stored, their status and frame counts\n"
                    "- **Video frames:** frames with a person / vehicle / van, optionally at a location\n"
                    "- **Summary:** a one-line recap of the whole period")
