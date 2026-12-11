"""Phase B2: final-answer recovery (D2), finalization errors (D3) and the round limit (D4).

D2: when every reply to the structured request is invalid, the agent recovers from the SAME
evidence transcript (simpler retry, then the finalizer) and otherwise reports a clear "no valid
answer" notice. A malformed reply never becomes an answer.

D3: a permanent provider or response error while writing the final answer keeps the
investigation (tool trace, retrieved evidence, resumable) instead of discarding it; a transient
error still interrupts it (retry later). Every path is bounded.

D4: an investigation that used every model round says so in ``limitations`` and in the log
(``stop_reason``); one that finished earlier does not. Confidence calibration is unchanged.

The models are deterministic fakes over the real tools and the demo mission: no network.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

import pytest

from aegis.application.analyst import AnalystTools, InvestigationAgent
from aegis.application.analyst.agent import (
    FINAL_ANSWER_ATTEMPTS,
    MAX_ROUNDS,
    ROUND_LIMIT_NOTE,
    SIMPLE_FINAL_INSTRUCTION,
)
from aegis.application.analyst.recovery import PendingInvestigations
from aegis.core.exceptions import (
    InvestigationInterruptedError,
    LLMResponseError,
    LLMStructuredOutputError,
    LLMTemporarilyUnavailableError,
    LLMUnavailableError,
)
from aegis.domain.llm import ChatMessage, ChatReply, ModelStatus
from aegis.infrastructure.llm.router import FallbackChatModel, Provider, ProviderHealth
from aegis.infrastructure.llm.transcript import FINALIZE_REQUEST

DEMO = "AEGIS-DEMO-001"
I_VAN = f"{DEMO}-I001"
INVESTIGATE = [
    [("search_incidents", {"location": "Gate A"})],
    [("get_incident_details", {"incident_id": I_VAN})],
]  # then READY (the scripted brain's default)
TOOLS_RUN = ["get_mission_summary", "search_incidents", "get_incident_details"]
MALFORMED = '{"answer": "MALFORMED-REPLY-TEXT", "findings": ['  # cut off: not JSON
WRONG_SHAPE = '{"answer": "MALFORMED-REPLY-TEXT"}'  # JSON, but not an answer
PROVIDER_TEXT = "Primary rejected the API key (HTTP 401): check PRIMARY_API_KEY."
LIMIT = ROUND_LIMIT_NOTE.format(rounds=MAX_ROUNDS)

Outcome = str | Exception


class Model:
    """Investigates with a scripted brain; its structured (final-answer) requests follow
    ``finals`` in order (an exception is raised, a string is the reply; the last one repeats)."""

    def __init__(self, name: str, brain: Any, *finals: Outcome) -> None:
        self.name, self.brain, self.finals = name, brain, list(finals)
        self.final_requests: list[list[ChatMessage]] = []
        self.requests = 0  # every request, tool rounds included

    def chat(
        self,
        messages: Sequence[ChatMessage],
        tools: Sequence[dict[str, Any]] = (),
        response_format: dict[str, Any] | None = None,
        max_tokens: int | None = None,
    ) -> ChatReply:
        self.requests += 1
        if response_format is None:
            reply: ChatReply = self.brain.chat(messages, tools, None, max_tokens)
            return reply
        self.final_requests.append(list(messages))
        outcome = self.finals.pop(0) if len(self.finals) > 1 else self.finals[0]
        if isinstance(outcome, Exception):
            raise outcome
        return ChatReply(message=ChatMessage(role="assistant", content=outcome), model=self.name)

    def status(self) -> ModelStatus:
        raise AssertionError("not used")


@pytest.fixture
def counted(tools: AnalystTools, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    executed: list[str] = []
    original = tools.execute

    def execute(name: str, arguments: dict[str, Any], *, mission_id: str) -> Any:
        executed.append(name)
        return original(name, arguments, mission_id=mission_id)

    monkeypatch.setattr(tools, "execute", execute)
    return executed


def van(kit: Any, answer: str = "A van at Gate A.") -> str:
    finding = {"title": "Van", "explanation": "e", "severity": "HIGH", "evidence_ids": [I_VAN]}
    return str(kit.answer([finding], answer=answer))


def primary(kit: Any, *finals: Outcome) -> Model:
    return Model("primary-model", kit.ScriptedModel(INVESTIGATE), *finals)


def finalizer(*finals: Outcome) -> Model:
    return Model("finalizer-model", None, *finals)


def agent(
    tools: AnalystTools, model: Model, second: Model | None = None, pending: Any = None, **limits: int
) -> InvestigationAgent:
    return InvestigationAgent(model, tools, finalizer=second, pending=pending, **limits)  # type: ignore[arg-type]


CONFIGURATION = (
    "This is a configuration problem (for example a rejected key or a missing model), so no other model "
    "was used."
)


def no_answer_notice(notices: list[str]) -> str:
    return next(n for n in notices if n.startswith("No language model produced a valid final answer ("))


def unavailable() -> LLMUnavailableError:
    return LLMUnavailableError(PROVIDER_TEXT)


def rate_limit() -> LLMTemporarilyUnavailableError:
    return LLMTemporarilyUnavailableError("Rate limit reached (HTTP 429).", retry_after=30, rate_limited=True)


# ================================================================ D2: invalid structured answers
def test_one_invalid_reply_is_corrected_on_the_same_model_without_recovery(
    tools: AnalystTools, kit: Any, counted: list[str]
) -> None:
    model = primary(kit, MALFORMED, van(kit))
    r, _ = agent(tools, model).ask(DEMO, "Van?")
    assert r.status == "COMPLETE" and r.findings[0].evidence_ids == [I_VAN]
    assert len(model.final_requests) == 2
    retry = model.final_requests[1]
    assert retry[-2] == ChatMessage(role="assistant", content=MALFORMED)
    assert retry[-1].role == "user" and "could not be used" in retry[-1].content
    assert [c.stage for c in r.model_calls][-2:] == ["final answer", "final answer"]
    assert r.notices == [] and counted == TOOLS_RUN


@pytest.mark.parametrize("bad", [MALFORMED, WRONG_SHAPE])
def test_repeated_invalid_replies_go_to_recovery_from_the_same_evidence(
    tools: AnalystTools, kit: Any, counted: list[str], bad: str
) -> None:
    """Before B2, two invalid replies ended the answer at once: no simpler retry, no finalizer,
    no notice."""
    model = primary(kit, bad, bad, van(kit, "Recovered."))
    r, _ = agent(tools, model).ask(DEMO, "Van?")
    assert r.status == "COMPLETE" and r.answer == "Recovered." and r.findings[0].evidence_ids == [I_VAN]
    assert len(model.final_requests) == FINAL_ANSWER_ATTEMPTS + 1
    first, simpler = model.final_requests[0], model.final_requests[-1]
    # the evidence transcript itself, without the rejected replies or the corrections
    assert simpler == [*first, ChatMessage(role="user", content=SIMPLE_FINAL_INSTRUCTION)]
    assert "MALFORMED-REPLY-TEXT" not in "".join(m.content for m in simpler)
    assert [c.stage for c in r.model_calls][-3:] == [
        "final answer",
        "final answer",
        "final answer (simpler retry)",
    ]
    assert r.notices == [
        "primary-model could not generate the structured answer (invalid answer); a simpler retry "
        "from the same evidence succeeded."
    ]
    assert counted == TOOLS_RUN  # recovery never runs a tool


def test_repeated_invalid_replies_are_answered_by_the_finalizer(
    tools: AnalystTools, kit: Any, counted: list[str]
) -> None:
    model, second = primary(kit, MALFORMED), finalizer(van(kit, "From the finalizer."))
    r, _ = agent(tools, model, second).ask(DEMO, "Van?")
    assert r.status == "COMPLETE" and r.answer == "From the finalizer."
    assert r.findings[0].evidence_ids == [I_VAN]  # validated like any answer
    assert (len(model.final_requests), len(second.final_requests)) == (FINAL_ANSWER_ATTEMPTS + 1, 1)
    assert second.final_requests[0] == model.final_requests[-1]  # the same evidence, verbatim
    assert r.model == "primary-model (investigation) + finalizer-model (final answer)"
    notice = next(n for n in r.notices if "wrote the final answer" in n)
    assert notice.startswith("primary-model could not generate the structured answer (invalid answer), also")
    assert counted == TOOLS_RUN


@pytest.mark.parametrize("with_finalizer", [True, False], ids=["finalizer fails too", "no finalizer"])
def test_exhausted_recovery_is_a_clear_resumable_no_answer_never_the_malformed_reply(
    tools: AnalystTools, kit: Any, counted: list[str], with_finalizer: bool
) -> None:
    model = primary(kit, MALFORMED)
    second = finalizer(WRONG_SHAPE) if with_finalizer else None
    pending: PendingInvestigations[Any] = PendingInvestigations()
    r, _ = agent(tools, model, second, pending).ask(DEMO, "Van?")

    assert r.status == "NO_VALID_ANSWER" and r.resumable and len(pending) == 1
    assert r.findings == [] and r.evidence_ids == [] and r.recommendations == [] and r.confidence == 0.0
    assert "did not return a valid structured answer" in r.answer
    assert "MALFORMED-REPLY-TEXT" not in r.model_dump_json()  # the bad reply is never shown
    notice = no_answer_notice(r.notices)
    assert "primary-model: invalid answer; simpler retry: the reply was not a valid answer" in notice
    if second is not None:
        assert "finalizer-model: the reply was not a valid answer" in notice
        assert len(second.final_requests) == 1
    assert len(model.final_requests) == FINAL_ANSWER_ATTEMPTS + 1  # bounded: no loop
    assert [t.tool for t in r.tool_trace] == TOOLS_RUN and r.retrieved_evidence  # evidence kept
    executed = list(counted)

    working = InvestigationAgent(kit.ScriptedModel([], van(kit)), tools, pending=pending)
    resumed, _ = working.resume(DEMO, r.investigation_id)
    assert resumed.status == "COMPLETE" and resumed.findings and counted == executed


# ================================================================ D3: errors while finalizing
@pytest.mark.parametrize("with_finalizer", [False, True], ids=["no finalizer", "finalizer configured"])
def test_a_permanent_error_on_the_final_answer_keeps_the_investigation_and_switches_nothing(
    tools: AnalystTools, kit: Any, counted: list[str], with_finalizer: bool
) -> None:
    """Before B2, ``LLMUnavailableError`` here escaped ``ask`` and the evidence was discarded. A
    rejected key or missing model is a configuration problem: like the router, the agent never
    works around it with another model, even one that would have answered."""
    model = primary(kit, unavailable())
    second = finalizer(van(kit, "Would have answered.")) if with_finalizer else None
    pending: PendingInvestigations[Any] = PendingInvestigations()
    r, _ = agent(tools, model, second, pending).ask(DEMO, "Van?")

    assert r.status == "NO_VALID_ANSWER" and r.resumable and r.findings == [] and r.confidence == 0.0
    assert [t.tool for t in r.tool_trace] == TOOLS_RUN
    assert {e.kind for e in r.retrieved_evidence} >= {"INCIDENT"}
    assert len(model.final_requests) == 1  # no simpler retry: the same model would fail the same way
    if second is not None:
        assert second.requests == 0  # the finalizer was never asked
    notice = no_answer_notice(r.notices)
    assert notice.startswith(
        "No language model produced a valid final answer (primary-model: model unavailable)."
    )
    assert CONFIGURATION in notice and "simpler retry" not in notice
    assert PROVIDER_TEXT not in r.model_dump_json()  # a fixed reason, not the provider's message
    assert {c.stage for c in r.model_calls} == {"round 1", "round 2", "round 3"}
    executed = list(counted)

    resumed, _ = agent(tools, primary(kit, van(kit)), pending=pending).resume(DEMO, r.investigation_id)
    assert resumed.status == "COMPLETE" and resumed.findings[0].evidence_ids == [I_VAN]
    assert counted == executed  # resuming ran no tool


@pytest.mark.parametrize(
    "first",
    [LLMStructuredOutputError("x", code="json_validate_failed"), LLMResponseError("unusable"), MALFORMED],
    ids=["structured output failed", "unusable reply", "invalid answers"],
)
def test_a_permanent_error_on_the_simpler_retry_does_not_switch_to_the_finalizer(
    tools: AnalystTools, kit: Any, counted: list[str], first: Outcome
) -> None:
    # an exception goes to recovery at once; invalid replies are rejected FINAL_ANSWER_ATTEMPTS times.
    # Then the key is rejected by the time of the simpler retry.
    rejected = [first] if isinstance(first, Exception) else [first] * FINAL_ANSWER_ATTEMPTS
    model = primary(kit, *rejected, unavailable())
    second = finalizer(van(kit, "Would have answered."))
    pending: PendingInvestigations[Any] = PendingInvestigations()
    r, _ = agent(tools, model, second, pending).ask(DEMO, "Van?")
    assert r.status == "NO_VALID_ANSWER" and r.resumable and second.requests == 0
    notice = no_answer_notice(r.notices)
    assert "; simpler retry: model unavailable)." in notice and CONFIGURATION in notice
    assert PROVIDER_TEXT not in r.model_dump_json()
    assert counted == TOOLS_RUN


def test_the_finalizers_own_configuration_error_is_reported_not_retried(
    tools: AnalystTools, kit: Any
) -> None:
    model = primary(kit, LLMStructuredOutputError("x", code="json_validate_failed"))
    second = finalizer(LLMUnavailableError("Finalizer key rejected."))
    r, _ = agent(tools, model, second).ask(DEMO, "Van?")
    assert r.status == "NO_VALID_ANSWER" and second.requests == 1 and len(model.final_requests) == 2
    assert "finalizer-model: Finalizer key rejected." in no_answer_notice(r.notices)


# ---------------------------------------------------------------- D3 over the real provider router
def router(groq: Model, gemini: Model) -> FallbackChatModel:
    return FallbackChatModel(
        [
            Provider("groq", "Groq", groq, True, "GROQ_API_KEY"),  # type: ignore[arg-type]
            Provider("gemini", "Gemini", gemini, True, "GEMINI_API_KEY"),  # type: ignore[arg-type]
        ],
        health=ProviderHealth(clock=lambda: 1000.0),
    )


def test_a_rejected_key_at_the_final_answer_respects_the_router_policy(
    tools: AnalystTools, kit: Any, counted: list[str]
) -> None:
    """The router propagates a rejected key without switching; the agent must not switch either
    (the container makes the router's fallback provider the finalizer)."""
    groq = Model("groq-model", kit.ScriptedModel(INVESTIGATE), unavailable())
    gemini = Model("gemini-model", kit.ScriptedModel(), van(kit, "Would have answered."))
    pending: PendingInvestigations[Any] = PendingInvestigations()
    agent_ = InvestigationAgent(router(groq, gemini), tools, finalizer=gemini, pending=pending)  # type: ignore[arg-type]
    r, _ = agent_.ask(DEMO, "Van?")

    assert gemini.requests == 0  # neither the router nor the agent used the other provider
    assert r.status == "NO_VALID_ANSWER" and r.resumable and r.final_answer_provider is None
    assert {c.provider for c in r.model_calls} == {"groq"}
    assert CONFIGURATION in no_answer_notice(r.notices)
    assert [t.tool for t in r.tool_trace] == TOOLS_RUN
    executed = list(counted)

    fixed = Model("groq-model", kit.ScriptedModel(), van(kit))  # the key was replaced
    working = InvestigationAgent(router(fixed, gemini), tools, finalizer=gemini, pending=pending)  # type: ignore[arg-type]
    resumed, _ = working.resume(DEMO, r.investigation_id)
    assert resumed.status == "COMPLETE" and resumed.final_answer_provider == "groq"
    assert gemini.requests == 0 and counted == executed


def test_a_rate_limit_at_the_final_answer_still_falls_back_through_the_router(
    tools: AnalystTools, kit: Any, counted: list[str]
) -> None:
    groq = Model("groq-model", kit.ScriptedModel(INVESTIGATE), rate_limit())
    gemini = Model("gemini-model", kit.ScriptedModel(), van(kit, "From Gemini."))
    r, _ = InvestigationAgent(router(groq, gemini), tools, finalizer=gemini).ask(DEMO, "Van?")  # type: ignore[arg-type]
    assert r.status == "COMPLETE" and r.answer == "From Gemini." and r.final_answer_provider == "gemini"
    assert r.notices == ["Groq rate limit reached. Continuing investigation with Gemini."]
    assert (len(groq.final_requests), len(gemini.final_requests)) == (1, 1)
    assert counted == TOOLS_RUN


def test_a_rate_limit_on_the_simpler_retry_still_lets_the_finalizer_answer(
    tools: AnalystTools, kit: Any, counted: list[str]
) -> None:
    model = primary(kit, LLMStructuredOutputError("x", code="json_validate_failed"), rate_limit())
    second = finalizer(van(kit, "From the finalizer."))
    r, _ = agent(tools, model, second).ask(DEMO, "Van?")
    assert r.status == "COMPLETE" and r.answer == "From the finalizer." and second.requests == 1
    assert counted == TOOLS_RUN


def test_an_unusable_reply_on_the_final_answer_gets_one_simpler_retry(
    tools: AnalystTools, kit: Any, counted: list[str]
) -> None:
    model = primary(kit, LLMResponseError("The reply has no message."), van(kit, "Recovered."))
    r, _ = agent(tools, model).ask(DEMO, "Van?")
    assert r.status == "COMPLETE" and r.answer == "Recovered."
    assert len(model.final_requests) == 2
    assert model.final_requests[1][-1].content == SIMPLE_FINAL_INSTRUCTION
    assert r.notices == [
        "primary-model could not generate the structured answer (unusable reply); a simpler retry from "
        "the same evidence succeeded."
    ]
    assert counted == TOOLS_RUN


def test_a_transient_error_on_the_final_answer_still_interrupts_not_fails(
    tools: AnalystTools, kit: Any
) -> None:
    model = primary(kit, rate_limit(), van(kit))
    pending: PendingInvestigations[Any] = PendingInvestigations()
    with pytest.raises(InvestigationInterruptedError) as caught:
        agent(tools, model, finalizer(van(kit)), pending).ask(DEMO, "Van?")
    error = caught.value
    assert error.resumable and error.retry_after == 30 and error.rate_limited
    partial = error.partial or {}
    assert partial["status"] == "INTERRUPTED" and [t["tool"] for t in partial["tool_trace"]] == TOOLS_RUN
    assert len(model.final_requests) == 1  # no recovery attempt on a transient error


@pytest.mark.parametrize(
    ("primary_finals", "finalizer_finals"),
    [
        ((LLMStructuredOutputError("x", code="json_validate_failed"), rate_limit()), None),
        ((LLMResponseError("unusable"),), (rate_limit(),)),
        ((MALFORMED, MALFORMED, rate_limit()), (WRONG_SHAPE,)),
    ],
    ids=["simpler retry rate limited", "unusable, finalizer rate limited", "invalid, then rate limited"],
)
def test_a_transient_error_during_recovery_interrupts_and_resumes_from_the_same_evidence(
    tools: AnalystTools,
    kit: Any,
    counted: list[str],
    primary_finals: tuple[Outcome, ...],
    finalizer_finals: tuple[Outcome, ...] | None,
) -> None:
    """Before B2, a rate limit during recovery was reported as "no valid answer" (permanent)."""
    model = primary(kit, *primary_finals)
    second = finalizer(*finalizer_finals) if finalizer_finals else None
    pending: PendingInvestigations[Any] = PendingInvestigations()
    with pytest.raises(InvestigationInterruptedError) as caught:
        agent(tools, model, second, pending).ask(DEMO, "Van?")
    error = caught.value
    partial = error.partial or {}
    assert error.resumable and error.retry_after == 30
    assert partial["status"] == "INTERRUPTED" and [t["tool"] for t in partial["tool_trace"]] == TOOLS_RUN
    assert not any(n.startswith("No language model produced") for n in partial["notices"])
    executed = list(counted)

    resumed, _ = agent(tools, primary(kit, van(kit)), pending=pending).resume(DEMO, error.investigation_id)
    assert resumed.status == "COMPLETE" and resumed.findings and counted == executed


def test_exhausted_finalization_is_bounded_on_every_model(tools: AnalystTools, kit: Any) -> None:
    model = primary(kit, LLMResponseError("unusable"))
    second = finalizer(LLMStructuredOutputError("x", code="json_validate_failed"))
    r, _ = agent(tools, model, second).ask(DEMO, "Van?")
    assert r.status == "NO_VALID_ANSWER" and not r.resumable  # no store configured: shown, not kept
    # one structured request, one simpler retry, one finalizer attempt (failed requests are not
    # listed in model_calls, which records the calls a model answered)
    assert (len(model.final_requests), len(second.final_requests)) == (2, 1)
    assert "primary-model: unusable reply; simpler retry: unusable" in no_answer_notice(r.notices)


def test_b1_the_first_structured_request_still_ends_with_the_evidence_on_the_agent_side(
    tools: AnalystTools, kit: Any
) -> None:
    """The agent's own history is unchanged by B2 (FINALIZE_REQUEST is added only when a cloud
    adapter flattens it; see test_transcript.py and the provider tests)."""
    model = primary(kit, van(kit))
    agent(tools, model).ask(DEMO, "Van?")
    (request,) = model.final_requests
    assert request[-1].role == "tool" and FINALIZE_REQUEST not in [m.content for m in request]


# ================================================================ D4: the round limit
def keep_searching(rounds: int) -> list[Any]:
    return [[("search_frames", {"query": f"word{n}"})] for n in range(rounds)]


def answered_log(caplog: pytest.LogCaptureFixture) -> logging.LogRecord:
    (record,) = [r for r in caplog.records if r.getMessage() == "analyst answered"]
    return record


def test_reaching_the_round_limit_is_recorded_and_reported(
    tools: AnalystTools, kit: Any, caplog: pytest.LogCaptureFixture
) -> None:
    model = kit.ScriptedModel(keep_searching(10), kit.answer([]))
    with caplog.at_level(logging.INFO, logger="aegis.application.analyst.agent"):
        r, _ = InvestigationAgent(model, tools).ask(DEMO, "Keep looking")
    assert r.rounds == MAX_ROUNDS and LIMIT in r.limitations
    assert LIMIT == (
        "The investigation reached its round limit (4 model rounds per question) before the model said "
        "it had enough evidence; the answer was written from the evidence retrieved by then."
    )
    assert r.status == "COMPLETE"  # a valid answer was written; the stop reason is stated separately
    assert answered_log(caplog).stop_reason == "round_limit"  # type: ignore[attr-defined]
    assert any(r.getMessage() == "analyst investigation reached the round limit" for r in caplog.records)


INCOMPLETE = (
    "Capped at 0.60: The investigation was incomplete (tool budget or round limit reached, interrupted, "
    "or a tool call failed and was not recovered)."
)
SIMULATED_CAP = "Capped at 0.70: The mission is simulated"


@pytest.mark.parametrize(
    ("extra_rounds", "limited"),
    [(MAX_ROUNDS - len(INVESTIGATE), True), (0, False)],
    ids=["round limit", "READY before the limit"],
)
def test_the_round_limit_takes_the_existing_incomplete_investigation_cap(
    tools: AnalystTools, kit: Any, extra_rounds: int, limited: bool
) -> None:
    """The same evidence and the same model answer (confidence 0.8): only the stop differs. The
    existing ``CAP_INCOMPLETE`` applies to a round-limited run; nothing new is calculated."""
    steps = [*INVESTIGATE, *keep_searching(extra_rounds)]
    r, _ = InvestigationAgent(kit.ScriptedModel(steps, van(kit)), tools).ask(DEMO, "Van?")
    assert r.status == "COMPLETE" and r.model_confidence == 0.8 and r.findings
    assert any(line.startswith(SIMULATED_CAP) for line in r.confidence_basis)
    if limited:
        assert r.rounds == MAX_ROUNDS and LIMIT in r.limitations
        assert r.confidence == 0.6 and r.confidence_label == "MODERATE" and INCOMPLETE in r.confidence_basis
    else:
        assert r.rounds == len(INVESTIGATE) + 1 and LIMIT not in r.limitations
        assert r.confidence == 0.7 and not any("incomplete" in line for line in r.confidence_basis)


def test_finishing_before_the_limit_is_not_reported_as_round_limited(
    tools: AnalystTools, kit: Any, caplog: pytest.LogCaptureFixture
) -> None:
    model = kit.ScriptedModel(INVESTIGATE, van(kit))
    with caplog.at_level(logging.INFO, logger="aegis.application.analyst.agent"):
        r, _ = InvestigationAgent(model, tools).ask(DEMO, "Van?")
    assert r.rounds == 3 < MAX_ROUNDS and r.status == "COMPLETE"
    assert not any("round limit" in lim for lim in r.limitations)
    assert answered_log(caplog).stop_reason == "ready"  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    ("tool_rounds", "limited"),
    [(MAX_ROUNDS - 1, False), (MAX_ROUNDS, True)],
    ids=["READY on the last round", "tools on the last round"],
)
def test_the_round_limit_boundary(tools: AnalystTools, kit: Any, tool_rounds: int, limited: bool) -> None:
    r, _ = InvestigationAgent(kit.ScriptedModel(keep_searching(tool_rounds), kit.answer([])), tools).ask(
        DEMO, "Look"
    )
    assert r.rounds == MAX_ROUNDS
    assert (LIMIT in r.limitations) is limited


def test_a_smaller_configured_limit_is_the_one_reported(tools: AnalystTools, kit: Any) -> None:
    model = kit.ScriptedModel(keep_searching(5), kit.answer([]))
    r, _ = InvestigationAgent(model, tools, max_rounds=2).ask(DEMO, "Look")
    assert r.rounds == 2 and ROUND_LIMIT_NOTE.format(rounds=2) in r.limitations


def test_a_model_nudged_on_its_only_round_is_round_limited(tools: AnalystTools, kit: Any) -> None:
    model = kit.ScriptedModel(["I think a van came."], kit.answer([]))
    r, _ = InvestigationAgent(model, tools, max_rounds=1).ask(DEMO, "What happened?")
    assert r.rounds == 1 and ROUND_LIMIT_NOTE.format(rounds=1) in r.limitations
    assert any("did not request any evidence tool" in lim for lim in r.limitations)


def test_the_tool_budget_is_not_reported_as_the_round_limit(
    tools: AnalystTools, kit: Any, caplog: pytest.LogCaptureFixture
) -> None:
    flood = [[("search_frames", {"query": f"word{n}"}) for n in range(11)]]
    with caplog.at_level(logging.INFO, logger="aegis.application.analyst.agent"):
        r, _ = InvestigationAgent(kit.ScriptedModel(flood, kit.answer([])), tools).ask(DEMO, "All")
    assert any("tool budget" in lim for lim in r.limitations)
    assert not any("round limit" in lim for lim in r.limitations)
    assert answered_log(caplog).stop_reason == "tool_budget"  # type: ignore[attr-defined]


def test_the_round_limit_survives_an_interruption_and_the_resume(tools: AnalystTools, kit: Any) -> None:
    model = Model("primary-model", kit.ScriptedModel(keep_searching(10)), rate_limit(), kit.answer([]))
    pending: PendingInvestigations[Any] = PendingInvestigations()
    with pytest.raises(InvestigationInterruptedError) as caught:
        agent(tools, model, pending=pending).ask(DEMO, "Keep looking")
    assert LIMIT in (caught.value.partial or {})["limitations"]
    resumed, _ = agent(tools, model, pending=pending).resume(DEMO, caught.value.investigation_id)
    assert resumed.status == "COMPLETE" and LIMIT in resumed.limitations
