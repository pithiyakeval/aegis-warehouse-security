"""Agent resilience over the real fallback router with deterministic fake providers (hardening,
2026-12-10): provider attribution, fallback on rate limits and outages, interruption without
losing work, resumption without re-running tools, bounded retries, and no secrets in logs."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

import pytest

from aegis.application.analyst import AnalystTools, InvestigationAgent
from aegis.application.analyst.recovery import PendingInvestigations
from aegis.core.exceptions import (
    InvestigationInterruptedError,
    InvestigationNotFoundError,
    LLMStructuredOutputError,
    LLMTemporarilyUnavailableError,
)
from aegis.domain.llm import ChatMessage, ChatReply, ModelStatus
from aegis.infrastructure.llm.router import FallbackChatModel, Provider, ProviderHealth

DEMO = "AEGIS-DEMO-001"
I_VAN, F_VAN = f"{DEMO}-I001", f"{DEMO}-F012811"
INVESTIGATE = [
    [("search_incidents", {"location": "Gate A"})],
    [("get_incident_details", {"incident_id": I_VAN})],
]


def rate_limit() -> LLMTemporarilyUnavailableError:
    return LLMTemporarilyUnavailableError(
        "Groq rate limit reached (HTTP 429).", retry_after=30, rate_limited=True
    )


def outage(name: str = "Gemini") -> LLMTemporarilyUnavailableError:
    return LLMTemporarilyUnavailableError(f"{name} is temporarily unavailable (HTTP 503).", retry_after=7)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class Flaky:
    """A provider in front of a shared scripted brain: it raises the scripted error for its Nth
    request, otherwise the brain answers. Requests that fail never reach the brain."""

    def __init__(self, key: str, brain: Any, fail: dict[int, Exception] | None = None) -> None:
        self.key, self.brain, self.fail = key, brain, dict(fail or {})
        self.requests = 0

    @property
    def name(self) -> str:
        return f"{self.key}-model"

    def chat(
        self,
        messages: Sequence[ChatMessage],
        tools: Sequence[dict[str, Any]] = (),
        response_format: dict[str, Any] | None = None,
        max_tokens: int | None = None,
    ) -> ChatReply:
        self.requests += 1
        if self.requests in self.fail:
            raise self.fail[self.requests]
        reply: ChatReply = self.brain.chat(messages, tools, response_format, max_tokens)
        return reply.model_copy(update={"model": self.name})

    def status(self) -> ModelStatus:
        raise AssertionError("not used")


def chain(groq: Flaky, gemini: Flaky, clock: Clock | None = None) -> FallbackChatModel:
    health = ProviderHealth(clock=clock or Clock())
    return FallbackChatModel(
        [
            Provider("groq", "Groq", groq, True, "GROQ_API_KEY"),
            Provider("gemini", "Gemini", gemini, True, "GEMINI_API_KEY"),
        ],
        health=health,
    )


@pytest.fixture
def counted(tools: AnalystTools, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    executed: list[str] = []
    original = tools.execute

    def execute(name: str, arguments: dict[str, Any], *, mission_id: str) -> Any:
        executed.append(name)
        return original(name, arguments, mission_id=mission_id)

    monkeypatch.setattr(tools, "execute", execute)
    return executed


def van_answer(kit: Any) -> str:
    return kit.answer(
        [
            {
                "title": "Van",
                "explanation": "e",
                "severity": "HIGH",
                "occurred_at": None,
                "evidence_ids": [I_VAN],
            }
        ]
    )


# ---------------------------------------------------------------- attribution and fallback
def test_primary_success_is_attributed_to_the_primary(tools: AnalystTools, kit: Any) -> None:
    brain = kit.ScriptedModel(INVESTIGATE, van_answer(kit))
    r, _ = InvestigationAgent(chain(Flaky("groq", brain), Flaky("gemini", brain)), tools).ask(DEMO, "Van?")
    assert r.status == "COMPLETE" and r.notices == []
    assert {c.provider for c in r.model_calls} == {"groq"} and r.final_answer_provider == "groq"
    assert [c.stage for c in r.model_calls] == ["round 1", "round 2", "round 3", "final answer"]


def test_a_primary_rate_limit_mid_investigation_continues_on_the_fallback(
    tools: AnalystTools, kit: Any, counted: list[str]
) -> None:
    brain = kit.ScriptedModel(INVESTIGATE, van_answer(kit))
    groq, gemini = Flaky("groq", brain, {2: rate_limit()}), Flaky("gemini", brain)
    r, _ = InvestigationAgent(chain(groq, gemini), tools).ask(DEMO, "Van?")
    assert r.status == "COMPLETE" and r.findings[0].evidence_ids == [I_VAN]
    assert counted == ["get_mission_summary", "search_incidents", "get_incident_details"]  # nothing repeated
    assert [(c.stage, c.provider) for c in r.model_calls] == [
        ("round 1", "groq"),
        ("round 2", "gemini"),
        ("round 3", "gemini"),
        ("final answer", "gemini"),
    ]
    assert r.final_answer_provider == "gemini"
    assert r.notices == ["Groq rate limit reached. Continuing investigation with Gemini."]


def test_a_primary_outage_falls_back_with_its_own_wording(tools: AnalystTools, kit: Any) -> None:
    brain = kit.ScriptedModel(INVESTIGATE, van_answer(kit))
    groq = Flaky("groq", brain, {1: outage("Groq")})
    r, _ = InvestigationAgent(chain(groq, Flaky("gemini", brain)), tools).ask(DEMO, "Van?")
    assert r.status == "COMPLETE" and r.final_answer_provider == "gemini"
    assert r.notices == ["Groq temporarily unavailable. Continuing investigation with Gemini."]


def test_both_unavailable_before_any_tool_is_a_plain_temporary_failure(tools: AnalystTools, kit: Any) -> None:
    brain = kit.ScriptedModel(INVESTIGATE, van_answer(kit))
    pending: PendingInvestigations[Any] = PendingInvestigations()
    agent = InvestigationAgent(
        chain(Flaky("groq", brain, {1: rate_limit()}), Flaky("gemini", brain, {1: outage()})),
        tools,
        pending=pending,
    )
    with pytest.raises(LLMTemporarilyUnavailableError) as caught:
        agent.ask(DEMO, "Van?")
    assert not isinstance(caught.value, InvestigationInterruptedError)  # nothing was gathered to keep
    assert len(pending) == 0


# ---------------------------------------------------------------- interruption keeps the work
def test_both_unavailable_after_evidence_keeps_the_investigation_and_resumes_without_tools(
    tools: AnalystTools, kit: Any, counted: list[str]
) -> None:
    brain = kit.ScriptedModel(INVESTIGATE, van_answer(kit))
    clock = Clock()
    groq = Flaky("groq", brain, {2: rate_limit()})
    gemini = Flaky("gemini", brain, {1: outage()})
    pending: PendingInvestigations[Any] = PendingInvestigations()
    agent = InvestigationAgent(chain(groq, gemini, clock), tools, pending=pending)

    with pytest.raises(InvestigationInterruptedError) as caught:
        agent.ask(DEMO, "Van?")
    error = caught.value
    assert error.resumable and len(pending) == 1 and error.retry_after == 7
    assert "was kept as " + error.investigation_id in str(error) and "Groq rate limit reached" in str(error)
    partial = error.partial or {}
    assert partial["status"] == "INTERRUPTED" and partial["findings"] == [] and partial["confidence"] == 0.0
    assert [t["tool"] for t in partial["tool_trace"]] == ["get_mission_summary", "search_incidents"]
    assert {e["kind"] for e in partial["retrieved_evidence"]} >= {"INCIDENT"}
    assert any("interrupted" in lim for lim in partial["limitations"])
    executed_before = list(counted)

    clock.now += 120  # both cooldowns are over; the providers answer again
    r, conversation = agent.resume(DEMO, error.investigation_id)
    assert counted == executed_before  # resuming ran no tool
    assert r.status == "COMPLETE" and r.investigation_id == error.investigation_id
    assert r.findings[0].evidence_ids == [I_VAN]
    assert any(n.startswith(f"Resumed investigation {error.investigation_id}") for n in r.notices)
    assert len(conversation.turns) == 1 and len(pending) == 0


def test_an_outage_at_the_final_answer_keeps_the_complete_investigation(
    tools: AnalystTools, kit: Any
) -> None:
    brain = kit.ScriptedModel(INVESTIGATE, van_answer(kit))
    clock = Clock()
    groq, gemini = Flaky("groq", brain, {4: rate_limit()}), Flaky("gemini", brain, {1: outage()})
    pending: PendingInvestigations[Any] = PendingInvestigations()
    agent = InvestigationAgent(chain(groq, gemini, clock), tools, pending=pending)
    with pytest.raises(InvestigationInterruptedError) as caught:
        agent.ask(DEMO, "Van?")
    partial = caught.value.partial or {}
    assert [t["tool"] for t in partial["tool_trace"]] == [
        "get_mission_summary",
        "search_incidents",
        "get_incident_details",
    ]
    assert "final answer was interrupted" in " ".join(partial["limitations"])
    clock.now += 120
    r, _ = agent.resume(DEMO, caught.value.investigation_id)
    assert r.status == "COMPLETE" and r.final_answer_provider == "groq"


def test_without_a_store_the_work_is_still_returned_but_not_resumable(tools: AnalystTools, kit: Any) -> None:
    brain = kit.ScriptedModel(INVESTIGATE, van_answer(kit))
    agent = InvestigationAgent(
        chain(Flaky("groq", brain, {2: rate_limit()}), Flaky("gemini", brain, {1: outage()})), tools
    )
    with pytest.raises(InvestigationInterruptedError) as caught:
        agent.ask(DEMO, "Van?")
    assert not caught.value.resumable and (caught.value.partial or {})["tool_trace"]
    with pytest.raises(InvestigationNotFoundError):
        agent.resume(DEMO, caught.value.investigation_id)


# ---------------------------------------------------------------- finalizer failure
class StructuredFailure:
    """A model whose structured final answers always fail to generate (Groq's json_validate_failed)."""

    def __init__(self, name: str, brain: Any) -> None:
        self.name, self.brain, self.final_requests = name, brain, 0

    def chat(
        self, messages: Any, tools: Any = (), response_format: Any = None, max_tokens: Any = None
    ) -> ChatReply:
        if response_format is not None:
            self.final_requests += 1
            raise LLMStructuredOutputError("could not generate", code="json_validate_failed")
        reply: ChatReply = self.brain.chat(messages, tools, response_format, max_tokens)
        return reply

    def status(self) -> ModelStatus:
        raise AssertionError("not used")


def test_a_finalizer_failure_keeps_the_investigation_for_a_later_answer(
    tools: AnalystTools, kit: Any, counted: list[str]
) -> None:
    brain = kit.ScriptedModel(INVESTIGATE, van_answer(kit))
    primary, finalizer = StructuredFailure("primary", brain), StructuredFailure("finalizer", brain)
    pending: PendingInvestigations[Any] = PendingInvestigations()
    agent = InvestigationAgent(primary, tools, finalizer=finalizer, pending=pending)  # type: ignore[arg-type]
    r, _ = agent.ask(DEMO, "Van?")
    assert r.status == "NO_VALID_ANSWER" and r.resumable and r.confidence == 0.0 and r.findings == []
    assert [t.tool for t in r.tool_trace] == [
        "get_mission_summary",
        "search_incidents",
        "get_incident_details",
    ]
    assert r.retrieved_evidence and any("No language model produced" in n for n in r.notices)
    # Bounded: one structured request, one simpler retry, one finalizer attempt. No loop.
    assert (primary.final_requests, finalizer.final_requests) == (2, 1)
    executed = list(counted)

    working = InvestigationAgent(kit.ScriptedModel([], van_answer(kit)), tools, pending=pending)
    resumed, _ = working.resume(DEMO, r.investigation_id)
    assert resumed.status == "COMPLETE" and resumed.findings and counted == executed


# ---------------------------------------------------------------- the store itself
def test_kept_investigations_are_scoped_single_use_and_expire() -> None:
    clock = Clock()
    store: PendingInvestigations[str] = PendingInvestigations(ttl_seconds=60, capacity=2, clock=clock)
    store.save("a" * 32, DEMO, "state-a")
    assert store.take("a" * 32, "OTHER-MISSION") is None  # never handed to another mission
    assert store.take("a" * 32, DEMO) == "state-a"
    assert store.take("a" * 32, DEMO) is None  # single use
    store.save("b" * 32, DEMO, "b")
    clock.now += 61
    assert store.take("b" * 32, DEMO) is None  # expired
    for key in ("c", "d", "e"):
        store.save(key * 32, DEMO, key)
    assert len(store) == 2 and store.take("c" * 32, DEMO) is None  # the oldest was evicted


# ---------------------------------------------------------------- observability without secrets
def test_logs_carry_correlation_fields_and_never_keys_or_question_text(
    monkeypatch: pytest.MonkeyPatch, llm: Any, tools: AnalystTools, kit: Any, caplog: pytest.LogCaptureFixture
) -> None:
    from aegis.infrastructure.llm import groq
    from aegis.infrastructure.llm.gemini import GeminiChatModel
    from aegis.infrastructure.llm.groq import GroqChatModel

    groq_key, gemini_key = (
        "gsk_SECRET_GROQ_KEY_never_logged_0123456789",
        "AIza_SECRET_GEMINI_KEY_never_logged",
    )
    question = "Did the courier named Jane Example enter at Gate A?"
    http = llm.FakeHTTP(
        llm.groq_completion(None, [llm.groq_call("c1", "search_incidents", '{"location": "Gate A"}')]),
        llm.http_error(429, "Rate limit reached", retry_after="40"),
    )
    monkeypatch.setattr(groq.urllib.request, "urlopen", http)
    gemini = llm.FakeGemini(
        llm.gemini_reply(llm.text("READY")),
        llm.gemini_reply(llm.text(van_answer(kit))),
    )
    chat = FallbackChatModel(
        [
            Provider(
                "groq", "Groq", GroqChatModel(groq_key, rate_limit_wait_seconds=0), True, "GROQ_API_KEY"
            ),
            Provider("gemini", "Gemini", GeminiChatModel(gemini_key, client=gemini), True, "GEMINI_API_KEY"),
        ],
        health=ProviderHealth(clock=Clock()),
    )
    with caplog.at_level(logging.DEBUG):
        r, _ = InvestigationAgent(chat, tools).ask(DEMO, question)
    assert r.status == "COMPLETE" and r.final_answer_provider == "gemini"
    text = "\n".join(f"{rec.getMessage()} {vars(rec)}" for rec in caplog.records)
    for secret in (groq_key, gemini_key, "Bearer", "Jane Example", question):
        assert secret not in text, secret
    events = {rec.getMessage(): vars(rec) for rec in caplog.records}
    for event in (
        "analyst investigation started",
        "analyst tool executed",
        "analyst llm provider switched",
        "analyst answered",
    ):
        assert events[event]["investigation_id"] == r.investigation_id, event
        assert events[event]["conversation_id"] == r.conversation_id, event
    done = events["analyst answered"]
    assert (done["status"], done["provider"], done["tools"], done["mission_id"]) == (
        "COMPLETE",
        "gemini",
        1,
        DEMO,
    )
    assert done["duration_ms"] >= 0 and done["evidence"] > 0
