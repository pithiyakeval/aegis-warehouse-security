"""AI analyst: a language model investigates a stored mission with read-only evidence tools.

The model (Ollama or Groq, native tool calling) chooses tools; AEGIS executes them through
``EvidenceService`` and ``MissionQueries``; the agent validates every cited evidence ID
before the answer is shown. The page shows what was executed (tool trace) and keeps
interpretation (model text) visibly apart from stored facts (evidence, incidents).
Nothing is shown as an answer when the model is unavailable.
"""

from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from aegis.application.analyst import MAX_QUESTION_CHARS, MAX_ROUNDS, MAX_TOOL_CALLS, answer_error
from aegis.application.analyst.schemas import AgentResponse, Conversation
from aegis.bootstrap.container import build_evidence_service, build_mission_analysis
from aegis.core.exceptions import AegisError
from aegis.domain.llm import ModelStatus
from aegis.interfaces.dashboard.components.cards import badge, empty, esc, metric, notice, pill, section
from aegis.interfaces.dashboard.components.tables import show_table
from aegis.interfaces.dashboard.context import DashboardContext
from aegis.interfaces.dashboard.health import fallback_summary, provider_label
from aegis.interfaces.dashboard.state import (
    analyst,
    invalidate_evidence,
    llm_status,
    navigate,
    settings,
    ss,
    video_store,
)

# (button label, question). The four demonstration scenarios; nothing about the answers is scripted.
EXAMPLES = [
    ("Investigate Gate A", "Investigate Gate A. What happened there, when, and how serious was it?"),
    ("Repeated vehicles / people", "Were any vehicles or people seen repeatedly during this mission?"),
    (
        "Summarise the mission",
        "Summarise this mission: the most important events, incidents and their severity.",
    ),
    ("Evidence for top finding", "Which evidence supports your most serious finding?"),
]


def _thread(mission_id: str) -> dict[str, Any]:
    """This session's conversation with the analyst about one mission (a new mission starts a new one)."""
    thread = ss.get("an_thread")
    if not thread or thread["mission_id"] != mission_id:
        thread = {
            "mission_id": mission_id,
            "conversation": Conversation(mission_id=mission_id),
            "responses": [],
        }
        ss.an_thread = thread
    return dict(thread)


def ask(question: str) -> None:
    """Callback: queue a question; it runs during the next render, with a progress spinner."""
    ss.an_pending = question


def new_conversation() -> None:
    ss.pop("an_thread", None)
    ss.flash = "New analyst conversation started"


def refresh_status() -> None:
    llm_status(refresh=True)


def analyse_mission(mission_id: str) -> None:
    """Run the deterministic security analysis (rules + incident correlation) so incidents exist."""
    try:
        result = build_mission_analysis(video_store()).analyse(mission_id)
    except AegisError as exc:
        ss.an_error = str(exc)
        return
    invalidate_evidence()
    ss.flash = f"Deterministic security analysis of {mission_id}: {result.outcome.value.lower()}"


def _run(mission_id: str, question: str) -> None:
    thread = _thread(mission_id)
    with st.spinner(
        "The analyst is investigating: the model chooses tools, AEGIS runs them. On a CPU-only "
        "machine this can take a few minutes."
    ):
        try:
            response, conversation = analyst().ask(mission_id, question, thread["conversation"])
        except AegisError as exc:
            ss.an_error = answer_error(exc)
            return
    ss.an_thread = {
        "mission_id": mission_id,
        "conversation": conversation,
        "responses": [*thread["responses"], response],
    }


def render(ctx: DashboardContext) -> None:
    notice(
        "A <b>language model</b> investigates the selected stored mission by calling read-only evidence tools "
        f"(at most {MAX_ROUNDS} rounds and {MAX_TOOL_CALLS} tool calls per question). AEGIS runs every tool "
        "and checks every evidence ID the model cites; unverifiable citations are removed and listed. Model text "
        "is <b>interpretation</b>; evidence rows and incidents are <b>stored facts</b>.",
        label="LANGUAGE MODEL",
    )
    status = llm_status()
    _status_row(status)
    if ss.get("an_error"):
        st.error(ss.pop("an_error"))

    store = video_store()
    missions = store.queries.list_missions(limit=200).items
    if not missions:
        empty(
            "Load the simulated demo mission in <b>Video intelligence</b>, or import a mission, then come back.",
            why="No missions are stored, so there is nothing to investigate.",
        )
        st.button(
            "Open Video intelligence ↗", key="an_go_vi", on_click=navigate, args=("Video intelligence",)
        )
        return
    ids = [m.mission_id for m in missions]
    if ss.get("an_mission") not in ids:
        ss.an_mission = ids[0]
    mission_id = st.selectbox("Mission", ids, key="an_mission")
    _analysis_state(mission_id)

    section("Ask the analyst", "Pick a demonstration question or type your own")
    for col, (n, (short, full)) in zip(st.columns(len(EXAMPLES)), enumerate(EXAMPLES), strict=True):
        col.button(
            short,
            key=f"an_ex_{n}",
            on_click=ask,
            args=(full,),
            width="stretch",
            help=full,
            disabled=not status.ready,
        )
    with st.form("an_ask", clear_on_submit=True):
        q = st.text_area(
            "Your question",
            key="an_q",
            max_chars=MAX_QUESTION_CHARS,
            height=80,
            placeholder="What happened near Gate A, and which evidence shows it?",
        )
        if st.form_submit_button("Investigate", type="primary", disabled=not status.ready):
            if q.strip():
                ss.an_pending = q.strip()
            else:
                st.error("Type a question first, or pick one of the examples above.")
    pending = ss.pop("an_pending", None)
    if pending:
        if status.ready:
            _run(mission_id, pending)
        else:
            ss.an_error = f"The language model is not available: {status.detail}"
        st.rerun()

    thread = _thread(mission_id)
    responses: list[AgentResponse] = thread["responses"]
    if not responses:
        empty(
            "Ask a question. Follow-up questions keep the context of earlier answers; their evidence IDs are "
            "re-checked against the database on every turn.",
            why="No question asked about this mission yet.",
        )
        return
    head, reset = st.columns([5, 1], vertical_alignment="bottom")
    head.markdown(f"**Conversation** · {len(responses)} answer(s) · newest first")
    reset.button("New conversation", key="an_new", on_click=new_conversation, width="stretch")
    for n, response in enumerate(reversed(responses)):
        _answer(response, expanded=n == 0, key=f"an_r{len(responses) - n}")


def _status_row(status: ModelStatus) -> None:
    state = "CONNECTED" if status.ready else ("NOT CONFIGURED" if not status.configured else "OFFLINE")
    left, right = st.columns([5, 1], vertical_alignment="center")
    where = f" at {esc(status.endpoint)}" if status.endpoint else ""
    left.markdown(
        f"{badge(state)} {esc(provider_label(status.provider))} · Model <b>{esc(status.model)}</b>{where} · "
        f"{esc(status.detail)}",
        unsafe_allow_html=True,
    )
    for line in (status.notice, fallback_summary(status)):
        if line:
            left.caption(line)
    right.button(
        "Check model",
        key="an_status",
        on_click=refresh_status,
        width="stretch",
        help="Probe the model endpoint again (otherwise re-checked once a minute)",
    )
    if not status.ready:
        timeout = settings().llm_timeout_seconds
        if status.provider == "groq":
            how = (
                "Set GROQ_API_KEY (and AEGIS_GROQ_MODEL if not the default) in the server environment, "
                "then press Check model."
            )
        elif status.provider == "gemini":
            how = (
                "Set GEMINI_API_KEY (and AEGIS_GEMINI_MODEL if not the default) in the server environment, "
                "then press Check model."
            )
        else:
            how = f"Locally: start Ollama and run `ollama pull {status.model}`, then press Check model."
        st.warning(
            f"The AI analyst cannot answer until the model is available. {how} Requests time out after "
            f"{timeout} s (AEGIS_LLM_TIMEOUT_SECONDS). No answer is produced without the model."
        )


def _analysis_state(mission_id: str) -> None:
    summary = build_evidence_service(video_store()).mission_evidence(mission_id)
    if summary.analysis is not None:
        return
    notice(
        f"{esc(mission_id)} has not been through the deterministic security analysis, so it has no rule hits or "
        "incidents yet. The analyst can still read frames and telemetry; run the analysis for incident "
        "evidence.",
        kind="warn",
        label="NOT ANALYSED",
    )
    st.button(
        "Run deterministic security analysis",
        key="an_analyse",
        on_click=analyse_mission,
        args=(mission_id,),
        help="Keyword reader → security rules → incident correlation. No language model.",
    )


def _answer(r: AgentResponse, expanded: bool, key: str) -> None:
    with st.expander(f"Q: {r.question}", expanded=expanded):
        for line in r.notices:  # e.g. "Groq rate limit reached. Continuing investigation with Gemini."
            st.info(line)
        with st.container(key=f"{key}_box"):
            if r.claims:
                st.caption("Model interpretation. Check the claim assessments below.")
            st.markdown(r.answer or "_(no answer)_")
            if r.summary and r.summary != r.answer:
                st.caption(f"Summary: {r.summary}")
        a, b, c, d = st.columns(4)
        with a:
            metric("Confidence", f"{r.confidence:.0%}", "model estimate × share of citations verified")
        with b:
            metric("Findings", len(r.findings), "each cites verified evidence")
        with c:
            metric("Evidence IDs", len(r.evidence_ids), f"{len(r.removed_citations)} unverifiable removed")
        with d:
            metric("Tools executed", len(r.tool_trace), f"{r.rounds} model round(s) · {r.model}")

        for claim in r.claims:
            st.write(claim.status, esc(claim.statement))
            st.caption(claim.explanation)
            if claim.contradicting_ids:
                st.caption("Conflicting records: " + ", ".join(claim.contradicting_ids))
        if r.findings:
            st.markdown("**Findings** (interpretation, each tied to stored evidence)")
        for f in r.findings:
            when = f" · {esc(f.occurred_at)}" if f.occurred_at else ""
            st.markdown(f"{pill(f.severity)} <b>{esc(f.title)}</b>{when}", unsafe_allow_html=True)
            st.caption(f.verification)
            st.markdown(esc(f.explanation))
            if f.evidence:
                show_table(
                    pd.DataFrame(
                        [
                            {
                                "Evidence ID": e.evidence_id,
                                "Kind": e.kind,
                                "Time": e.occurred_at or "—",
                                "Stored record": e.summary,
                            }
                            for e in f.evidence
                        ]
                    )
                )
        if r.evidence_ids:
            st.markdown("**All cited evidence IDs**")
            st.markdown(
                " ".join(f'<span class="ref">{esc(i)}</span>' for i in r.evidence_ids), unsafe_allow_html=True
            )
        if r.incidents:
            st.markdown("**Stored incidents retrieved** (facts from the database)")
            show_table(
                pd.DataFrame(
                    [
                        {
                            "Incident": i.get("incident_id"),
                            "Level": i.get("level"),
                            "Title": i.get("title"),
                            "Location": i.get("location"),
                            "Opened": i.get("opened_at"),
                            "Status": i.get("auto_status"),
                        }
                        for i in r.incidents
                    ]
                )
            )
        left, right = st.columns(2)
        with left:
            st.markdown("**Recommendations** (interpretation)")
            for item in r.recommendations or ["None given."]:
                st.markdown(f"- {esc(item)}")
        with right:
            st.markdown("**Limitations**")
            for item in r.limitations:
                st.markdown(f"- {esc(item)}")
            if r.removed_citations:
                st.caption("Removed (not in retrieved evidence): " + ", ".join(r.removed_citations))
        st.markdown(
            f"**Tools executed** ({len(r.tool_trace)}) · requested by the model unless marked *agent*"
        )
        show_table(
            pd.DataFrame(
                [
                    {
                        "Round": t.round,
                        "Tool": t.tool,
                        "Requested by": t.requested_by,
                        "Arguments": ", ".join(f"{k}={v}" for k, v in t.arguments.items()) or "—",
                        "Result": f"{t.evidence_count} evidence ID(s)" if t.ok else f"error: {t.error}",
                        "ms": t.duration_ms,
                    }
                    for t in r.tool_trace
                ]
            )
        )
