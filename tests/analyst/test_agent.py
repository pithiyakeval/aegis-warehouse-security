"""The investigation loop: real tool execution, bounded rounds and tool calls, the structured
answer, citation validation (nothing unverified survives) and follow-up context."""

from __future__ import annotations

import json
from typing import Any

import pytest

from aegis.application.analyst import MAX_ROUNDS, MAX_TOOL_CALLS, Conversation
from aegis.application.analyst.agent import NUDGE, SYSTEM_PROMPT, TOOL_ROUND_TOKENS
from aegis.application.analyst.schemas import AnswerDraft
from aegis.core.exceptions import InvalidInputError, LLMUnavailableError, MissionNotFoundError

DEMO = "AEGIS-DEMO-001"
I_VAN, F_VAN = f"{DEMO}-I001", f"{DEMO}-F012811"
UNRETRIEVED_FRAME = f"{DEMO}-F000001"  # stored, but no tool returned it in these investigations
FABRICATED = f"{DEMO}-F777777"  # does not exist at all


def van_finding(**overrides: Any) -> dict[str, Any]:
    finding = {
        "title": "Unknown vehicle at Gate A",
        "explanation": "A white van was described at Gate A.",
        "severity": "HIGH",
        "occurred_at": "2026-12-08T00:37:07",
        "evidence_ids": [I_VAN, F_VAN],
    }
    finding.update(overrides)
    return finding


INVESTIGATE_VAN = [
    [("search_incidents", {"location": "Gate A"}), ("get_incident_details", {"incident_id": I_VAN})]
]


def test_the_specified_system_prompt_is_sent_verbatim_first(make_agent: Any, kit: Any) -> None:
    agent, model = make_agent(INVESTIGATE_VAN, kit.answer([van_finding()]))
    agent.ask(DEMO, "What happened at Gate A?")
    first = model.calls[0]["messages"]
    assert first[0].role == "system" and first[0].content.startswith(SYSTEM_PROMPT)
    assert "You MUST NOT invent observations" in SYSTEM_PROMPT
    assert first[-1].role == "user" and first[-1].content.endswith("Question: What happened at Gate A?")


def test_requested_tools_are_executed_and_their_results_returned_to_the_model(
    make_agent: Any, kit: Any
) -> None:
    agent, model = make_agent(INVESTIGATE_VAN, kit.answer([van_finding()]))
    response, _ = agent.ask(DEMO, "What happened at Gate A?")
    trace = [(t.round, t.tool, t.requested_by, t.ok) for t in response.tool_trace]
    assert trace == [
        (0, "get_mission_summary", "agent", True),
        (1, "search_incidents", "model", True),
        (1, "get_incident_details", "model", True),
    ]
    assert response.tools_used == ["get_mission_summary", "search_incidents", "get_incident_details"]
    # round 2 received both results as tool messages, in order, with real stored data
    sent = model.calls[1]["messages"]
    assert [m.tool_name for m in sent if m.role == "tool"] == ["search_incidents", "get_incident_details"]
    dossier = kit.tool_json(sent, "get_incident_details")[0]
    assert dossier["incident"]["incident_id"] == I_VAN and dossier["incident"]["level"] == "HIGH"


def test_tool_rounds_are_short_and_the_final_answer_is_schema_constrained(make_agent: Any, kit: Any) -> None:
    agent, model = make_agent(INVESTIGATE_VAN, kit.answer([van_finding()]))
    agent.ask(DEMO, "What happened at Gate A?")
    rounds, final = model.calls[:-1], model.calls[-1]
    assert all(c["max_tokens"] == TOOL_ROUND_TOKENS and c["response_format"] is None for c in rounds)
    assert all(c["tools"] for c in model.calls)
    assert final["response_format"] == AnswerDraft.model_json_schema()
    assert final["messages"][-1].role == "tool"  # no extra user turn: the cached prompt is reused


def test_the_answer_is_structured_with_verified_evidence(make_agent: Any, kit: Any) -> None:
    agent, _ = make_agent(
        INVESTIGATE_VAN,
        kit.answer(
            [van_finding()],
            recommendations=["Review gate footage."],
            limitations=["Descriptions are text."],
            confidence=0.9,
        ),
    )
    r, _ = agent.ask(DEMO, "What happened at Gate A?")
    (f,) = r.findings
    assert (f.title, f.severity, f.occurred_at) == (
        "Unknown vehicle at Gate A",
        "HIGH",
        "2026-12-08T00:37:07",
    )
    assert f.evidence_ids == [I_VAN, F_VAN] and r.evidence_ids == [I_VAN, F_VAN]
    kinds = {e.evidence_id: e.kind for e in f.evidence}  # stored facts, not model text
    assert kinds == {I_VAN: "INCIDENT", F_VAN: "FRAME"}
    assert [i["incident_id"] for i in r.incidents] == [I_VAN] and r.incidents[0]["level"] == "HIGH"
    assert r.removed_citations == [] and r.model == "scripted-test-model"
    # Calibrated (hardening, 2026-12-10): the model's 0.9 is kept as model_confidence, but on a
    # SIMULATED mission with text-based perception AEGIS caps it at 0.7 and says why.
    assert r.model_confidence == 0.9 and r.confidence == 0.7 and r.confidence_label == "MODERATE"
    assert any("simulated" in b.lower() for b in r.confidence_basis)
    assert (
        r.recommendations == ["Review gate footage."]
        and "Model note: Descriptions are text." in r.limitations
    )
    assert any("simulated" in lim.lower() for lim in r.limitations)


def test_citations_that_were_not_retrieved_are_removed(make_agent: Any, kit: Any) -> None:
    finding = van_finding(evidence_ids=[I_VAN, UNRETRIEVED_FRAME, FABRICATED])
    agent, _ = make_agent(
        INVESTIGATE_VAN, kit.answer([finding], confidence=0.9, answer=f"See {FABRICATED} and {I_VAN}.")
    )
    r, _ = agent.ask(DEMO, "What happened at Gate A?")
    assert r.findings[0].evidence_ids == [I_VAN]
    assert set(r.removed_citations) == {UNRETRIEVED_FRAME, FABRICATED}
    assert r.answer == f"See [unverified ID removed] and {I_VAN}."  # scrubbed from the text too
    assert r.confidence == round(0.9 * 1 / 3, 2)  # scaled by the verified share
    assert any("were not in the retrieved evidence" in lim for lim in r.limitations)


def test_a_finding_without_any_verified_evidence_is_dropped(make_agent: Any, kit: Any) -> None:
    agent, _ = make_agent(
        INVESTIGATE_VAN, kit.answer([van_finding(), van_finding(title="Invented", evidence_ids=[FABRICATED])])
    )
    r, _ = agent.ask(DEMO, "What happened at Gate A?")
    assert [f.title for f in r.findings] == ["Unknown vehicle at Gate A"]
    assert any("Removed the finding “Invented”" in lim for lim in r.limitations)


def test_a_time_not_in_the_evidence_is_replaced_by_the_cited_records_time(make_agent: Any, kit: Any) -> None:
    agent, _ = make_agent(
        INVESTIGATE_VAN, kit.answer([van_finding(occurred_at="2026-12-08T03:00:00", evidence_ids=[F_VAN])])
    )
    r, _ = agent.ask(DEMO, "What happened at Gate A?")
    assert r.findings[0].occurred_at == "2026-12-08T00:37:07"
    assert any("does not match any retrieved record" in lim for lim in r.limitations)


def test_a_model_that_does_not_investigate_is_nudged_once(make_agent: Any, kit: Any) -> None:
    agent, model = make_agent(["I think a van came.", *INVESTIGATE_VAN], kit.answer([van_finding()]))
    r, _ = agent.ask(DEMO, "What happened at Gate A?")
    assert model.calls[1]["messages"][-1].content == NUDGE
    assert [t.tool for t in r.tool_trace][1:] == ["search_incidents", "get_incident_details"]


def test_an_answer_without_investigation_is_flagged(make_agent: Any, kit: Any) -> None:
    agent, _ = make_agent(["No tools needed.", "READY"], kit.answer([]))
    r, _ = agent.ask(DEMO, "Hello?")
    assert [t.requested_by for t in r.tool_trace] == ["agent"]
    assert any("did not request any evidence tool" in lim for lim in r.limitations)


def test_rounds_are_bounded(make_agent: Any, kit: Any) -> None:
    endless: list[list[tuple[str, dict[str, Any]]]] = [[("search_incidents", {})]] * 10
    agent, model = make_agent(endless, kit.answer([]))
    r, _ = agent.ask(DEMO, "Keep looking")
    assert r.rounds == MAX_ROUNDS == 4
    assert len([c for c in model.calls if c["response_format"] is None]) == MAX_ROUNDS
    assert len(model.steps) == 10 - MAX_ROUNDS  # the rest were never requested


def test_tool_executions_are_bounded(make_agent: Any, kit: Any) -> None:
    flood = [[("search_frames", {"query": f"word{n}"}) for n in range(11)]]
    agent, model = make_agent(flood, kit.answer([]))
    r, _ = agent.ask(DEMO, "Search everything")
    executed = [t for t in r.tool_trace if t.requested_by == "model"]
    assert len(executed) == MAX_TOOL_CALLS == 8
    refused = [m for m in model.calls[-1]["messages"] if m.role == "tool" and "budget" in m.content]
    assert len(refused) == 3  # told, not silently dropped
    assert any("tool budget (8 executions per question) was reached" in lim for lim in r.limitations)


def test_an_invalid_tool_call_is_reported_back_and_the_loop_continues(make_agent: Any, kit: Any) -> None:
    agent, model = make_agent(
        [[("get_frame_details", {"frame": "x"}), ("drop_tables", {})], *INVESTIGATE_VAN],
        kit.answer([van_finding()]),
    )
    r, _ = agent.ask(DEMO, "What happened at Gate A?")
    failed = [t for t in r.tool_trace if not t.ok]
    assert [t.tool for t in failed] == ["get_frame_details", "drop_tables"]
    errors = [json.loads(m.content)["error"] for m in model.calls[1]["messages"] if m.role == "tool"]
    assert "Invalid arguments" in errors[0] and "Unknown tool" in errors[1]
    assert r.findings and r.findings[0].evidence_ids == [I_VAN, F_VAN]


def test_an_unusable_answer_is_retried_once_with_the_reason(make_agent: Any, kit: Any) -> None:
    agent, model = make_agent(INVESTIGATE_VAN, ["not json", kit.answer([van_finding()])])
    r, _ = agent.ask(DEMO, "What happened at Gate A?")
    retry = model.calls[-1]["messages"]
    assert retry[-2].content == "not json" and "could not be used" in retry[-1].content
    assert r.findings and r.confidence > 0


@pytest.mark.parametrize(
    "bad",
    [
        "not json",
        json.dumps({"answer": "a"}),
        json.dumps(
            {
                "answer": "a",
                "summary": "s",
                "findings": [van_finding(severity="APOCALYPTIC")],
                "confidence": 0.5,
            }
        ),
    ],
)
def test_no_valid_answer_means_no_interpretation(make_agent: Any, kit: Any, bad: str) -> None:
    agent, _ = make_agent(INVESTIGATE_VAN, [bad, bad])
    r, _ = agent.ask(DEMO, "What happened at Gate A?")
    assert r.findings == [] and r.evidence_ids == [] and r.confidence == 0.0
    assert "did not return a valid structured answer" in r.answer
    assert len(r.tool_trace) == 3  # the investigation is still shown


def test_an_unavailable_model_fails_loudly(tools: Any) -> None:
    from aegis.application.analyst import InvestigationAgent

    class Down:
        name = "down"

        def chat(self, *a: Any, **k: Any) -> Any:
            raise LLMUnavailableError("The LLM endpoint http://localhost:11434 is not reachable.")

        def status(self) -> Any:
            raise AssertionError

    with pytest.raises(LLMUnavailableError, match="not reachable"):
        InvestigationAgent(Down(), tools).ask(DEMO, "What happened?")


@pytest.mark.parametrize(
    ("mission", "question", "error"),
    [
        (DEMO, "   ", InvalidInputError),
        (DEMO, "x" * 1001, InvalidInputError),
        ("NO-SUCH-MISSION", "What happened?", MissionNotFoundError),
    ],
)
def test_bad_requests_never_reach_the_model(
    make_agent: Any, mission: str, question: str, error: type[Exception]
) -> None:
    agent, model = make_agent()
    with pytest.raises(error):
        agent.ask(mission, question)
    assert model.calls == []


# ---------------------------------------------------------------- follow-up
def test_a_follow_up_keeps_context_and_may_reuse_verified_ids(make_agent: Any, kit: Any) -> None:
    agent, _ = make_agent(INVESTIGATE_VAN, kit.answer([van_finding()]))
    _, conversation = agent.ask(DEMO, "What happened at Gate A?")
    assert conversation.turns[0].evidence_ids == [I_VAN, F_VAN]

    follow, model = make_agent(
        ["Already known.", "READY"],
        kit.answer([van_finding(title="Supporting evidence", evidence_ids=[F_VAN])]),
    )
    r, conversation = follow.ask(DEMO, "Which evidence supports that?", conversation)
    sent = model.calls[0]["messages"]
    assert [m.role for m in sent[1:3]] == ["user", "assistant"] and sent[
        1
    ].content == "What happened at Gate A?"
    assert I_VAN in sent[2].content  # the earlier findings, as context
    assert r.findings[0].evidence_ids == [F_VAN] and r.removed_citations == []
    assert r.findings[0].evidence[0].kind == "FRAME"  # re-read from the database
    assert len(conversation.turns) == 2


def test_a_tampered_conversation_cannot_smuggle_in_citations(make_agent: Any, kit: Any) -> None:
    forged = Conversation.model_validate(
        {
            "mission_id": DEMO,
            "turns": [
                {"question": "q", "summary": "s", "evidence_ids": [FABRICATED, "AEGIS-SCRIPTED-DAY-F000003"]}
            ],
        }
    )
    agent, _ = make_agent(["READY", "READY"], kit.answer([van_finding(evidence_ids=[FABRICATED])]))
    r, _ = agent.ask(DEMO, "And then?", forged)
    assert r.findings == [] and r.removed_citations == [FABRICATED]


def test_a_conversation_about_another_mission_is_not_carried_over(make_agent: Any, kit: Any) -> None:
    other = Conversation.model_validate({"mission_id": "OTHER", "turns": [{"question": "q", "summary": "s"}]})
    agent, model = make_agent(INVESTIGATE_VAN, kit.answer([van_finding()]))
    _, conversation = agent.ask(DEMO, "What happened at Gate A?", other)
    assert conversation.mission_id == DEMO and len(conversation.turns) == 1
    assert [m.role for m in model.calls[0]["messages"]] == ["system", "user"]
