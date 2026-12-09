"""Regression: Groq GPT-OSS cannot generate the structured final answer (HTTP 400
``json_validate_failed``, "Failed to generate JSON ... See 'failed_generation'").

The investigation itself has finished by then. The agent must keep its evidence, retry the
answer once with a simpler request, then let Gemini write the answer from the same evidence,
and otherwise report "no answer". It never runs a tool again, never offers tools while
finalizing, never invents an answer, and never treats the 400 as a rate limit.

Groq is faked at ``urlopen`` and Gemini at its SDK client: no network, no keys, no usage.
"""

from __future__ import annotations

import email.message
import io
import json
import logging
import urllib.error
from typing import Any

import pytest

from aegis.application.analyst import AnalystTools, InvestigationAgent
from aegis.application.analyst.agent import SIMPLE_FINAL_INSTRUCTION
from aegis.bootstrap.container import build_analyst, build_chat_model
from aegis.core.config import Settings
from aegis.core.exceptions import LLMResponseError, LLMStructuredOutputError, LLMTemporarilyUnavailableError
from aegis.domain.llm import ChatMessage
from aegis.infrastructure.llm import groq
from aegis.infrastructure.llm.gemini import GeminiChatModel
from aegis.infrastructure.llm.groq import GroqChatModel

KEY = "gsk_test_not_a_real_key_0123456789"
GEMINI_KEY = "gemini-test-not-a-real-key"
GROQ_MODEL = "openai/gpt-oss-20b"
GEMINI_MODEL = "gemini-3.8-flash"
FAILED_JSON = "Failed to generate JSON. Please adjust your prompt. See 'failed_generation' for more details."
# The raw output Groq returns in failed_generation: it must never be logged, kept or shown.
LEAKED = '{"name": "search_frames", "arguments": {"query": "PRIVATE-FAILED-GENERATION"}}'
FABRICATED = "AEGIS-DEMO-001-I999"


# ---------------------------------------------------------------- fakes
@pytest.fixture
def http(monkeypatch: pytest.MonkeyPatch, llm: Any) -> Any:
    def install(*replies: Any) -> Any:
        fake = llm.FakeHTTP(*replies)
        monkeypatch.setattr(groq.urllib.request, "urlopen", fake)
        return fake

    return install


@pytest.fixture
def executions(monkeypatch: pytest.MonkeyPatch, tools: AnalystTools) -> list[str]:
    """Every tool the agent actually executes, in order (the real tools still run)."""
    ran: list[str] = []
    real = tools.execute

    def counting(name: str, arguments: dict[str, Any], *, mission_id: str) -> Any:
        ran.append(name)
        return real(name, arguments, mission_id=mission_id)

    monkeypatch.setattr(tools, "execute", counting)
    return ran


def groq_model() -> GroqChatModel:
    return GroqChatModel(KEY, GROQ_MODEL, timeout_seconds=90, max_tokens=1200, temperature=0.2)


def gemini_model(fake: Any) -> GeminiChatModel:
    return GeminiChatModel(GEMINI_KEY, GEMINI_MODEL, timeout_seconds=90, max_tokens=1200, client=fake)


def json_failure(llm: Any, generation: str | None = LEAKED, status: int = 400) -> urllib.error.HTTPError:
    """Groq's reply when GPT-OSS cannot produce the requested JSON (as observed in production)."""
    error: dict[str, Any] = {
        "message": FAILED_JSON,
        "type": "invalid_request_error",
        "code": "json_validate_failed",
    }
    if generation is not None:
        error["failed_generation"] = generation
    body = io.BytesIO(json.dumps({"error": error}).encode())
    return urllib.error.HTTPError(
        f"{llm.GROQ_BASE}/chat/completions", status, "error", email.message.Message(), body
    )


def investigation(llm: Any, *finals: Any) -> tuple[Any, ...]:
    """One tool round (search_incidents), then READY, then the scripted final-answer replies."""
    return (
        llm.groq_completion(None, [llm.groq_call("call_inc", "search_incidents", '{"limit": 5}')]),
        llm.groq_completion("READY"),
        *finals,
    )


def evidence_text(body: dict[str, Any]) -> str:
    return next(m["content"] for m in body["messages"] if m["content"].startswith(groq.EVIDENCE_HEADER))


def first_incident(kit: Any, transcript: str) -> str:
    return next(i for i in kit.ids_in([transcript]) if "-I" in i and "-N" not in i)


def cite(kit: Any, transcript: str, **fields: Any) -> str:
    """An answer built only from the evidence it was sent, plus one fabricated ID."""
    finding = {
        "title": "Serious incident",
        "explanation": "From the evidence.",
        "severity": "HIGH",
        "evidence_ids": [first_incident(kit, transcript), FABRICATED],
    }
    return str(kit.answer([finding], **fields))


# ---------------------------------------------------------------- 1. classification and safe inspection
@pytest.mark.parametrize(
    ("generation", "shape"),
    [
        (LEAKED, "tool_call"),
        ('{"answer": "cut', "invalid_json"),
        ("I think the answer is", "text"),
        ("", "empty"),
    ],
)
def test_the_400_is_a_structured_output_error_never_a_rate_limit(
    http: Any, llm: Any, caplog: pytest.LogCaptureFixture, generation: str, shape: str
) -> None:
    http(json_failure(llm, generation))
    with (
        caplog.at_level(logging.WARNING, logger=groq.__name__),
        pytest.raises(LLMStructuredOutputError) as caught,
    ):
        groq_model().chat([ChatMessage(role="user", content="q")], response_format={"type": "object"})
    error = caught.value
    assert error.code == "json_validate_failed"
    assert not isinstance(error, LLMTemporarilyUnavailableError)  # not a rate limit, not an outage
    assert "rate limit" not in str(error).lower() and "HTTP 400" in str(error)

    (record,) = [
        r for r in caplog.records if r.getMessage() == "groq could not generate the requested output"
    ]
    assert (record.phase, record.error_code, record.failed_generation_shape) == (
        "final_answer",
        "json_validate_failed",
        shape,
    )  # type: ignore[attr-defined]
    assert record.failed_generation_chars == len(generation)  # type: ignore[attr-defined]
    logged = " ".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    for secret in ("PRIVATE-FAILED-GENERATION", KEY):
        assert secret not in logged and secret not in str(error)


def test_the_same_400_on_a_tool_round_is_not_a_structured_output_error(
    http: Any, llm: Any, caplog: Any
) -> None:
    http(json_failure(llm))
    with caplog.at_level(logging.WARNING, logger=groq.__name__), pytest.raises(LLMResponseError) as caught:
        groq_model().chat([ChatMessage(role="user", content="q")], AnalystTools.specs())
    assert not isinstance(caught.value, LLMStructuredOutputError | LLMTemporarilyUnavailableError)
    assert [getattr(r, "phase", None) for r in caplog.records if hasattr(r, "phase")] == ["tool_round"]


# ---------------------------------------------------------------- 2. one simpler retry
def test_one_simpler_retry_without_tools_recovers_the_answer(
    http: Any, llm: Any, kit: Any, tools: AnalystTools, executions: list[str]
) -> None:
    fake = http(
        *investigation(
            llm,
            json_failure(llm),
            lambda body: llm.groq_completion(
                cite(kit, evidence_text(body), answer="Recovered on the retry.")
            ),
        )
    )
    response, _ = InvestigationAgent(groq_model(), tools).ask(
        kit.DEMO, "What were the most serious incidents?"
    )

    assert len(fake.requests) == 4  # 2 investigation rounds, the failed answer, exactly ONE retry
    first, retry = fake.requests[2]["body"], fake.requests[3]["body"]
    for body in (first, retry):
        assert "response_format" in body and "tools" not in body and "tool_choice" not in body
    assert evidence_text(retry) == evidence_text(first)  # the same evidence, verbatim
    assert retry["messages"][-1] == {"role": "user", "content": SIMPLE_FINAL_INSTRUCTION}

    assert response.answer == "Recovered on the retry."
    assert response.removed_citations == [FABRICATED]  # validation still applies
    assert response.findings[0].evidence_ids == [first_incident(kit, evidence_text(retry))]
    assert executions == ["get_mission_summary", "search_incidents"]  # nothing ran again
    assert any("simpler retry from the same evidence succeeded" in n for n in response.notices)
    assert response.model == GROQ_MODEL


# ---------------------------------------------------------------- 3. Gemini finalization fallback
def test_gemini_writes_the_final_answer_from_the_same_evidence_when_groq_fails_twice(
    http: Any, llm: Any, kit: Any, tools: AnalystTools, executions: list[str]
) -> None:
    fake = http(*investigation(llm, json_failure(llm), json_failure(llm)))
    seen: list[str] = []

    def gemini_answers(contents: Any, config: Any) -> Any:
        assert config.tools is None and config.tool_config is None  # no tools while finalizing
        assert config.response_mime_type == "application/json" and config.response_json_schema
        transcript = "\n".join(str(d) for _, kind, d in llm.parts_of(contents) if kind == "text")
        seen.append(transcript)
        return llm.gemini_reply(llm.text(cite(kit, transcript, answer="Written by Gemini.")))

    gemini = llm.FakeGemini(gemini_answers)
    agent = InvestigationAgent(groq_model(), tools, finalizer=gemini_model(gemini))
    response, _ = agent.ask(kit.DEMO, "What were the most serious incidents?")

    assert len(fake.requests) == 4 and len(gemini.requests) == 1  # one retry on Groq, one Gemini request
    groq_evidence = evidence_text(fake.requests[3]["body"])
    tool_result = groq_evidence.split("Result:\n", 1)[1]
    assert tool_result in seen[0]  # Gemini got the retrieved evidence verbatim
    assert set(kit.ids_in([groq_evidence])) <= set(kit.ids_in(seen))  # every verified ID preserved

    assert response.answer == "Written by Gemini."
    assert response.removed_citations == [FABRICATED]
    assert response.findings[0].evidence_ids == [first_incident(kit, seen[0])]  # the verified one only
    assert executions == ["get_mission_summary", "search_incidents"]  # no tool ran again
    assert [t.tool for t in response.tool_trace] == ["get_mission_summary", "search_incidents"]
    assert response.model == f"{GROQ_MODEL} (investigation) + {GEMINI_MODEL} (final answer)"
    notice = next(n for n in response.notices if "wrote the final answer" in n)
    assert "json_validate_failed" in notice and "No tool was run again" in notice
    assert "PRIVATE-FAILED-GENERATION" not in response.model_dump_json()


def test_a_finalizer_that_tries_to_call_a_tool_runs_nothing(
    http: Any, llm: Any, kit: Any, tools: AnalystTools, executions: list[str]
) -> None:
    http(*investigation(llm, json_failure(llm), json_failure(llm)))
    gemini = llm.FakeGemini(llm.gemini_reply(llm.function_call("search_frames", {"query": "van"}, "c9")))
    response, _ = InvestigationAgent(groq_model(), tools, finalizer=gemini_model(gemini)).ask(
        kit.DEMO, "Anything serious?"
    )
    assert executions == ["get_mission_summary", "search_incidents"]
    assert response.findings == [] and response.confidence == 0.0


# ---------------------------------------------------------------- 4. both fail: a clear "no answer"
@pytest.mark.parametrize("finalizer", ["gemini fails too", "no finalizer configured"])
def test_when_every_model_fails_the_answer_is_a_clear_no_answer_never_invented(
    http: Any, llm: Any, kit: Any, tools: AnalystTools, executions: list[str], finalizer: str
) -> None:
    from google.genai import errors as genai_errors

    http(*investigation(llm, json_failure(llm), json_failure(llm)))
    gemini = llm.FakeGemini(
        genai_errors.ClientError(
            400,
            {
                "error": {
                    "code": 400,
                    "status": "INVALID_ARGUMENT",
                    "message": "schema could not be satisfied",
                }
            },
        )
    )
    second = gemini_model(gemini) if finalizer == "gemini fails too" else None
    response, _ = InvestigationAgent(groq_model(), tools, finalizer=second).ask(kit.DEMO, "Anything serious?")

    assert response.findings == [] and response.evidence_ids == [] and response.confidence == 0.0
    assert response.recommendations == [] and "did not return a valid structured answer" in response.answer
    notice = next(
        n for n in response.notices if n.startswith("No language model produced a valid final answer")
    )
    assert (
        f"{GROQ_MODEL}: error code json_validate_failed; simpler retry: error code json_validate_failed"
        in notice
    )
    assert "Nothing was invented" in notice
    if second is not None:
        assert f"{GEMINI_MODEL}: error code INVALID_ARGUMENT" in notice and len(gemini.requests) == 1
    assert [t.tool for t in response.tool_trace] == [
        "get_mission_summary",
        "search_incidents",
    ]  # evidence kept
    assert executions == ["get_mission_summary", "search_incidents"]


# ---------------------------------------------------------------- 5. wiring
def test_the_container_makes_the_fallback_provider_the_finalizer(store: Any) -> None:
    chain = Settings(llm_provider="groq", groq_api_key=KEY, gemini_api_key=GEMINI_KEY, llm_fallback="gemini")
    agent = build_analyst(store, build_chat_model(chain))
    assert isinstance(agent._finalizer, GeminiChatModel)

    alone = Settings(llm_provider="groq", groq_api_key=KEY, llm_fallback="none")
    assert build_analyst(store, build_chat_model(alone))._finalizer is None
