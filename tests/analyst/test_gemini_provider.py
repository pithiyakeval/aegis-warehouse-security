"""Gemini provider: configuration, factory, native function calling through the google-genai
types, function-response matching, parallel calls, thought signatures, the structured final
answer, usage, status and failures.

The SDK client is replaced by a scripted fake (``llm.FakeGemini``) that receives the real
``google.genai.types`` objects the adapter builds: no network, no Google account.
"""

from __future__ import annotations

import base64
import json
import logging
from typing import Any

import httpx
import pytest
from google.genai import errors as genai_errors
from google.genai import types

from aegis.application.analyst import AnalystTools, InvestigationAgent
from aegis.bootstrap.container import build_chat_model
from aegis.core.config import Settings
from aegis.core.exceptions import (
    ConfigurationError,
    LLMResponseError,
    LLMStructuredOutputError,
    LLMTemporarilyUnavailableError,
    LLMUnavailableError,
)
from aegis.domain.llm import ChatMessage, ToolCall
from aegis.infrastructure.llm import gemini
from aegis.infrastructure.llm.gemini import GeminiChatModel
from aegis.infrastructure.llm.groq import GroqChatModel
from aegis.infrastructure.llm.router import FallbackChatModel
from aegis.infrastructure.llm.transcript import EVIDENCE_HEADER, FINALIZE_REQUEST

KEY = "AIza-test-not-a-real-key-0123456789"
MODEL = "gemini-3.8-flash"
SIGNATURE = b"\x01\x02opaque-thought-signature\x03"
USER = [ChatMessage(role="system", content="rules"), ChatMessage(role="user", content="What happened?")]


def model(fake: Any, name: str = MODEL, key: str | None = KEY, **kw: Any) -> GeminiChatModel:
    return GeminiChatModel(key, name, timeout_seconds=90, max_tokens=1200, temperature=0.2, client=fake, **kw)


def api_error(code: int, status: str, message: str = "error", details: list[Any] | None = None) -> Exception:
    body = {"error": {"code": code, "message": message, "status": status, "details": details or []}}
    cls = genai_errors.ServerError if code >= 500 else genai_errors.ClientError
    return cls(code, body)


# ---------------------------------------------------------------- configuration and factory
def test_gemini_defaults_and_environment() -> None:
    assert (Settings().gemini_model, Settings().gemini_api_key, Settings().llm_fallback) == (
        MODEL,
        None,
        "gemini",
    )
    s = Settings.from_env(
        {
            "AEGIS_LLM_PROVIDER": "gemini",
            "GEMINI_API_KEY": f" {KEY} ",
            "AEGIS_GEMINI_MODEL": "gemini-3.7-flash",
            "AEGIS_LLM_FALLBACK": "groq",
        }
    )
    assert (s.llm_provider, s.gemini_api_key, s.gemini_model, s.llm_fallback) == (
        "gemini",
        KEY,
        "gemini-3.7-flash",
        "groq",
    )
    assert s.llm_model == "gemini-3.7-flash"
    assert KEY not in repr(s)
    assert Settings.from_env({"GEMINI_API_KEY": "  "}).gemini_api_key is None


def test_an_unknown_fallback_fails_loudly() -> None:
    with pytest.raises(ConfigurationError, match="AEGIS_LLM_FALLBACK"):
        Settings.from_env({"AEGIS_LLM_FALLBACK": "ollama"})


def test_factory_builds_groq_then_gemini_by_default() -> None:
    chat = build_chat_model(Settings(llm_provider="groq", groq_api_key="g", gemini_api_key=KEY))
    assert isinstance(chat, FallbackChatModel)
    groq, fallback = chat.providers
    assert (groq.key, groq.configured, isinstance(groq.model, GroqChatModel)) == ("groq", True, True)
    assert (fallback.key, fallback.configured, isinstance(fallback.model, GeminiChatModel)) == (
        "gemini",
        True,
        True,
    )
    assert chat.fallback_model is fallback.model and chat.name == "openai/gpt-oss-20b"
    assert KEY not in repr(chat.providers)


def test_factory_manual_selection() -> None:
    alone = build_chat_model(Settings(llm_provider="gemini", gemini_api_key=KEY))
    assert isinstance(alone, GeminiChatModel) and alone.name == MODEL  # fallback "gemini" = itself
    reverse = build_chat_model(Settings(llm_provider="gemini", llm_fallback="groq"))
    assert isinstance(reverse, FallbackChatModel) and [p.key for p in reverse.providers] == ["gemini", "groq"]
    no_fallback = build_chat_model(Settings(llm_provider="groq", llm_fallback="none"))
    assert isinstance(no_fallback, GroqChatModel)
    assert type(build_chat_model(Settings())).__name__ == "OllamaChatModel"  # Ollama stays the default


def test_the_sdk_client_gets_the_key_timeout_and_no_hidden_retries(
    monkeypatch: pytest.MonkeyPatch, llm: Any
) -> None:
    created: list[dict[str, Any]] = []
    fake = llm.FakeGemini(llm.gemini_reply(llm.text("ok")))

    def client(**kwargs: Any) -> Any:
        created.append(kwargs)
        return fake

    monkeypatch.setattr(gemini.genai, "Client", client)
    GeminiChatModel(KEY, MODEL, timeout_seconds=42).chat(USER)
    (kwargs,) = created
    assert kwargs["api_key"] == KEY and kwargs["vertexai"] is False
    assert kwargs["http_options"].timeout == 42_000
    assert kwargs["http_options"].retry_options.attempts == 1


def test_a_missing_key_fails_without_a_client_or_request(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gemini.genai, "Client", lambda **_: pytest.fail("no client without a key"))
    with pytest.raises(LLMUnavailableError, match="GEMINI_API_KEY is not set"):
        GeminiChatModel(None).chat(USER)
    status = GeminiChatModel(None).status()
    assert (status.provider, status.configured, status.ready) == ("gemini", False, False)
    assert "GEMINI_API_KEY" in status.detail


# ---------------------------------------------------------------- chat: text
def test_a_text_reply_with_usage_duration_and_request_config(llm: Any) -> None:
    fake = llm.FakeGemini(
        llm.gemini_reply(
            llm.text("Nothing "),
            llm.text("unusual."),
            usage={"prompt_token_count": 1200, "candidates_token_count": 20, "thoughts_token_count": 64},
            model_version="gemini-3.8-flash-001",
        )
    )
    reply = model(fake).chat(USER, max_tokens=256)
    assert reply.message.content == "Nothing unusual." and reply.message.tool_calls == ()
    assert (reply.message.provider, reply.provider) == ("gemini", "gemini")
    assert (reply.model, reply.done_reason) == ("gemini-3.8-flash-001", "stop")
    assert (reply.prompt_tokens, reply.output_tokens) == (1200, 84)  # answer + thinking tokens
    assert reply.duration_seconds >= 0
    request = fake.requests[0]
    config: types.GenerateContentConfig = request["config"]
    assert request["model"] == MODEL
    assert config.system_instruction == "rules"
    assert llm.parts_of(request["contents"]) == [("user", "text", "What happened?")]
    assert config.max_output_tokens == 256 + gemini.THINKING_HEADROOM_TOKENS
    assert (
        config.thinking_config is not None
        and config.thinking_config.thinking_level == types.ThinkingLevel.LOW
    )
    assert config.temperature is None  # deprecated on Gemini 3
    assert config.tools is None and config.response_json_schema is None
    assert config.automatic_function_calling is not None and config.automatic_function_calling.disable is True


def test_older_models_get_temperature_and_no_thinking_level(llm: Any) -> None:
    fake = llm.FakeGemini(llm.gemini_reply(llm.text("ok")))
    model(fake, "gemini-2.5-flash").chat(USER, max_tokens=256)
    config = fake.requests[0]["config"]
    assert config.temperature == 0.2 and config.thinking_config is None and config.max_output_tokens == 256


def test_missing_usage_is_unknown_not_zero(llm: Any) -> None:
    fake = llm.FakeGemini(llm.gemini_reply(llm.text("ok"), usage={}))
    reply = model(fake).chat(USER)
    assert (reply.prompt_tokens, reply.output_tokens) == (None, None)


def test_thought_parts_are_never_returned_as_text(llm: Any) -> None:
    fake = llm.FakeGemini(
        llm.gemini_reply(types.Part(text="private thinking", thought=True), llm.text("Answer."))
    )
    assert model(fake).chat(USER).message.content == "Answer."


# ---------------------------------------------------------------- chat: function calling
def test_all_nine_tools_are_native_function_declarations(llm: Any) -> None:
    fake = llm.FakeGemini(llm.gemini_reply(llm.text("ok")))
    specs = AnalystTools.specs()
    model(fake).chat(USER, specs)
    config = fake.requests[0]["config"]
    (tool,) = config.tools
    declared = {d.name: d for d in tool.function_declarations}
    assert set(declared) == {s["function"]["name"] for s in specs} and len(declared) == 9
    for spec in specs:
        d = declared[spec["function"]["name"]]
        assert d.parameters_json_schema == spec["function"]["parameters"]
        assert d.description == spec["function"]["description"]
    assert config.tool_config.function_calling_config.mode == types.FunctionCallingConfigMode.AUTO
    assert "search_incidents" not in str(config.system_instruction)  # tools are not described in the prompt


def test_a_single_function_call_keeps_name_arguments_id_and_signature(llm: Any) -> None:
    fake = llm.FakeGemini(
        llm.gemini_reply(
            llm.function_call(
                "get_incident_details", {"incident_id": "AEGIS-DEMO-001-I001"}, "fc-1", SIGNATURE
            )
        )
    )
    reply = model(fake).chat(USER, AnalystTools.specs())
    (call,) = reply.message.tool_calls
    assert (call.name, call.arguments, call.call_id) == (
        "get_incident_details",
        {"incident_id": "AEGIS-DEMO-001-I001"},
        "fc-1",
    )
    assert call.signature == base64.b64encode(SIGNATURE).decode()
    assert SIGNATURE.decode("latin-1") not in repr(call)


def test_parallel_calls_without_ids_get_distinct_ids_and_only_the_first_signature(llm: Any) -> None:
    fake = llm.FakeGemini(
        llm.gemini_reply(
            llm.text("Checking both."),
            llm.function_call("search_incidents", {"limit": 3}, signature=SIGNATURE),
            llm.function_call("search_frames", {"query": "van"}),
        )
    )
    reply = model(fake).chat(USER, AnalystTools.specs())
    first, second = reply.message.tool_calls
    assert [first.name, second.name] == ["search_incidents", "search_frames"]
    assert first.call_id and second.call_id and first.call_id != second.call_id
    assert first.signature and second.signature is None
    assert reply.message.content == "Checking both."


def test_function_responses_are_matched_ordered_and_sent_in_one_turn(llm: Any) -> None:
    """Results arrive in a different order than the calls; they go back in call order, each with
    the call's id and name, after the model turn that carries the signature in its original part."""
    fake = llm.FakeGemini(llm.gemini_reply(llm.text("done")))
    history = [
        *USER,
        ChatMessage(
            role="assistant",
            provider="gemini",
            tool_calls=(
                ToolCall(
                    name="search_incidents",
                    arguments={"limit": 3},
                    call_id="a",
                    signature=base64.b64encode(SIGNATURE).decode(),
                ),
                ToolCall(name="search_frames", arguments={"query": "van"}, call_id="b"),
            ),
        ),
        ChatMessage(
            role="tool", tool_name="search_frames", tool_call_id="b", content='{"ok": true, "frames": []}'
        ),
        ChatMessage(
            role="tool", tool_name="search_incidents", tool_call_id="a", content='{"ok": true, "n": 3}'
        ),
    ]
    model(fake).chat(history, AnalystTools.specs())
    contents = fake.requests[0]["contents"]
    assert llm.parts_of(contents) == [
        ("user", "text", "What happened?"),
        ("model", "call", ("a", "search_incidents")),
        ("model", "call", ("b", "search_frames")),
        ("user", "response", ("a", "search_incidents")),
        ("user", "response", ("b", "search_frames")),
    ]
    model_turn, responses = contents[1], contents[2]
    assert model_turn.parts[0].thought_signature == SIGNATURE  # back in its original part
    assert model_turn.parts[1].thought_signature is None
    assert model_turn.parts[0].function_call.args == {"limit": 3}
    assert [p.function_response.response for p in responses.parts] == [
        {"ok": True, "n": 3},
        {"ok": True, "frames": []},
    ]


def test_a_non_json_tool_result_is_wrapped_as_output(llm: Any) -> None:
    fake = llm.FakeGemini(llm.gemini_reply(llm.text("done")))
    history = [
        *USER,
        ChatMessage(role="assistant", tool_calls=(ToolCall(name="search_frames", call_id="a"),)),
        ChatMessage(role="tool", tool_name="search_frames", tool_call_id="a", content="plain text"),
    ]
    model(fake).chat(history)
    assert fake.requests[0]["contents"][-1].parts[0].function_response.response == {"output": "plain text"}


def test_an_unanswered_call_gets_an_explicit_error_response(llm: Any) -> None:
    fake = llm.FakeGemini(llm.gemini_reply(llm.text("done")))
    history = [
        *USER,
        ChatMessage(
            role="assistant",
            tool_calls=(
                ToolCall(name="search_frames", call_id="a"),
                ToolCall(name="search_incidents", call_id="b"),
            ),
        ),
        ChatMessage(role="tool", tool_name="search_frames", tool_call_id="a", content="{}"),
    ]
    model(fake).chat(history)
    responses = fake.requests[0]["contents"][-1].parts
    assert [p.function_response.id for p in responses] == ["a", "b"]
    assert responses[1].function_response.response == {"error": "No result was returned for this call."}


def test_a_tool_result_that_answers_no_call_is_refused_before_sending(llm: Any) -> None:
    fake = llm.FakeGemini()
    with pytest.raises(LLMResponseError, match="does not answer any function call"):
        model(fake).chat([*USER, ChatMessage(role="tool", tool_name="search_frames", content="{}")])
    assert fake.requests == []


def test_calls_made_by_another_provider_get_the_documented_placeholder_and_no_reasoning(llm: Any) -> None:
    fake = llm.FakeGemini(llm.gemini_reply(llm.text("done")))
    secret = "groq private reasoning that must not reach gemini"
    history = [
        *USER,
        ChatMessage(
            role="assistant",
            provider="groq",
            reasoning=secret,
            tool_calls=(
                ToolCall(name="search_incidents", call_id="call_x", signature="Zm9yZWlnbg=="),
                ToolCall(name="search_frames", call_id="call_y"),
            ),
        ),
        ChatMessage(role="tool", tool_name="search_incidents", tool_call_id="call_x", content="{}"),
        ChatMessage(role="tool", tool_name="search_frames", tool_call_id="call_y", content="{}"),
    ]
    model(fake).chat(history)
    turn = fake.requests[0]["contents"][1]
    assert turn.parts[0].thought_signature == gemini.SKIP_SIGNATURE  # not the foreign token
    assert turn.parts[1].thought_signature is None
    assert secret not in repr(fake.requests[0])


def test_multiple_rounds_carry_every_call_and_response(llm: Any) -> None:
    fake = llm.FakeGemini(
        llm.gemini_reply(llm.function_call("search_incidents", {}, "c1", SIGNATURE)),
        llm.gemini_reply(llm.function_call("get_mission_details", {}, "c2", SIGNATURE)),
        llm.gemini_reply(llm.text("All checked.")),
    )
    m = model(fake)
    history = list(USER)
    for _ in range(2):
        reply = m.chat(history, AnalystTools.specs(), max_tokens=256)
        history.append(reply.message)
        for c in reply.message.tool_calls:
            history.append(
                ChatMessage(role="tool", tool_name=c.name, tool_call_id=c.call_id, content='{"ok": true}')
            )
    assert m.chat(history, AnalystTools.specs()).message.content == "All checked."
    assert llm.parts_of(fake.requests[2]["contents"]) == [
        ("user", "text", "What happened?"),
        ("model", "call", ("c1", "search_incidents")),
        ("user", "response", ("c1", "search_incidents")),
        ("model", "call", ("c2", "get_mission_details")),
        ("user", "response", ("c2", "get_mission_details")),
    ]
    assert all(
        c.parts[0].thought_signature == SIGNATURE for c in fake.requests[2]["contents"] if c.role == "model"
    )


# ---------------------------------------------------------------- structured final answer
def test_the_final_answer_uses_a_json_schema_over_the_evidence_transcript(llm: Any) -> None:
    fake = llm.FakeGemini(llm.gemini_reply(llm.text('{"answer": "x"}')))
    schema = {"type": "object", "properties": {"answer": {"type": "string"}}, "$defs": {}}
    history = [
        *USER,
        ChatMessage(
            role="assistant",
            provider="gemini",
            tool_calls=(
                ToolCall(name="search_incidents", arguments={"limit": 2}, call_id="c1", signature="AQID"),
            ),
        ),
        ChatMessage(
            role="tool",
            tool_name="search_incidents",
            tool_call_id="c1",
            content='{"ids": ["AEGIS-DEMO-001-I001"]}',
        ),
    ]
    before = [m.model_dump() for m in history]
    reply = model(fake).chat(history, AnalystTools.specs(), response_format=schema)
    assert [m.model_dump() for m in history] == before
    assert reply.message.content == '{"answer": "x"}'
    config = fake.requests[0]["config"]
    assert config.response_mime_type == "application/json" and config.response_json_schema == schema
    assert config.tools is None and config.tool_config is None  # no executable tools
    kinds = llm.parts_of(fake.requests[0]["contents"])
    assert all(kind == "text" for _, kind, _ in kinds) and kinds[-1] == ("user", "text", FINALIZE_REQUEST)
    assert kinds[-2][0] == "user"
    evidence = kinds[-2][2]
    assert 'Tool: search_incidents\nArguments: {"limit": 2}' in evidence and "AEGIS-DEMO-001-I001" in evidence


# ---------------------------------------------------------------- failures
@pytest.mark.parametrize(
    ("failure", "error", "message"),
    [
        (api_error(401, "UNAUTHENTICATED"), LLMUnavailableError, "check GEMINI_API_KEY"),
        (api_error(403, "PERMISSION_DENIED"), LLMUnavailableError, "check GEMINI_API_KEY"),
        (
            api_error(400, "INVALID_ARGUMENT", "API key not valid.", [{"reason": "API_KEY_INVALID"}]),
            LLMUnavailableError,
            "check GEMINI_API_KEY",
        ),
        (api_error(404, "NOT_FOUND", "models/x is not found"), LLMUnavailableError, "AEGIS_GEMINI_MODEL"),
        (
            api_error(400, "FAILED_PRECONDITION", "not available in your region"),
            LLMUnavailableError,
            "region",
        ),
        (api_error(400, "INVALID_ARGUMENT", "bad schema"), LLMResponseError, "HTTP 400"),
        (
            api_error(500, "INTERNAL"),
            LLMTemporarilyUnavailableError,
            "temporarily unavailable \\(HTTP 500\\)",
        ),
        (api_error(503, "UNAVAILABLE", "overloaded"), LLMTemporarilyUnavailableError, "overloaded"),
        (httpx.ReadTimeout("timed out"), LLMTemporarilyUnavailableError, "did not answer within 90 s"),
        (httpx.ConnectError("refused"), LLMTemporarilyUnavailableError, "not reachable"),
    ],
)
def test_failures_are_explicit(llm: Any, failure: Exception, error: type[Exception], message: str) -> None:
    with pytest.raises(error, match=message) as caught:
        model(llm.FakeGemini(failure)).chat(USER)
    assert KEY not in str(caught.value)
    auth_or_config = isinstance(caught.value, LLMUnavailableError) and not isinstance(
        caught.value, LLMTemporarilyUnavailableError
    )
    assert auth_or_config == (error is LLMUnavailableError)  # never retryable


def test_a_rate_limit_or_quota_is_temporary_with_the_retry_delay(llm: Any) -> None:
    details = [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "31s"}]
    with pytest.raises(LLMTemporarilyUnavailableError, match="Retry after 31 s") as caught:
        model(llm.FakeGemini(api_error(429, "RESOURCE_EXHAUSTED", "Quota exceeded", details))).chat(USER)
    assert caught.value.rate_limited and caught.value.retry_after == 31.0


def test_a_rejected_structured_answer_is_a_structured_output_error(llm: Any) -> None:
    fake = llm.FakeGemini(api_error(400, "INVALID_ARGUMENT", "schema too complex"))
    with pytest.raises(LLMStructuredOutputError) as caught:
        model(fake).chat(USER, response_format={"type": "object"})
    assert caught.value.code == "INVALID_ARGUMENT"


def test_an_echoed_key_is_redacted(llm: Any) -> None:
    with pytest.raises(LLMUnavailableError) as caught:
        model(llm.FakeGemini(api_error(401, "UNAUTHENTICATED", f"bad key {KEY}"))).chat(USER)
    assert KEY not in str(caught.value) and "[redacted]" in str(caught.value)


def test_a_reply_the_sdk_cannot_parse_is_a_response_error(llm: Any) -> None:
    def broken(*_: Any) -> Any:
        return types.GenerateContentResponse.model_validate({"candidates": "not a list"})

    with pytest.raises(LLMResponseError, match="documented shape"):
        model(llm.FakeGemini(broken)).chat(USER)


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        (types.GenerateContentResponse(candidates=[]), "no answer"),
        (
            types.GenerateContentResponse(
                candidates=[],
                prompt_feedback=types.GenerateContentResponsePromptFeedback(block_reason="SAFETY"),
            ),
            "blocked: SAFETY",
        ),
        (None, "MALFORMED_FUNCTION_CALL"),
        (None, "SAFETY"),
        ("nameless", "without a name"),
    ],
)
def test_malformed_replies_are_rejected(llm: Any, reply: Any, message: str) -> None:
    if reply is None:
        reply = llm.gemini_reply(finish=message)
    elif reply == "nameless":
        reply = llm.gemini_reply(types.Part(function_call=types.FunctionCall(name="", args={})))
    with pytest.raises(LLMResponseError, match=message):
        model(llm.FakeGemini(reply)).chat(USER)


def test_a_length_cut_is_reported(llm: Any) -> None:
    fake = llm.FakeGemini(llm.gemini_reply(llm.text('{"answer": "cut'), finish="MAX_TOKENS"))
    assert model(fake).chat(USER).done_reason == "length"


def test_neither_the_key_nor_thoughts_are_logged(llm: Any, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    fake = llm.FakeGemini(
        llm.gemini_reply(
            types.Part(text="secret thought", thought=True), llm.function_call("search_frames", {}, "c")
        ),
        api_error(429, "RESOURCE_EXHAUSTED"),
    )
    m = model(fake)
    m.chat(USER)
    with pytest.raises(LLMTemporarilyUnavailableError):
        m.chat(USER)
    logged = " ".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    assert "llm chat" in logged and KEY not in logged and "secret thought" not in logged


# ---------------------------------------------------------------- status
def _info(actions: list[str] | None = None) -> types.Model:
    return types.Model(
        name=f"models/{MODEL}", supported_actions=actions or ["generateContent", "countTokens"]
    )


def test_status_ready_with_native_function_calling(llm: Any) -> None:
    fake = llm.FakeGemini(model_info=_info())
    status = model(fake).status()
    assert status.ready and status.supports_tools is True and status.provider == "gemini"
    assert "function calling" in status.detail and KEY not in status.model_dump_json()
    assert fake.gets[0]["model"] == MODEL
    assert fake.gets[0]["config"].http_options.timeout == gemini.STATUS_TIMEOUT_SECONDS * 1000


def test_status_for_other_families_leaves_function_calling_unverified(llm: Any) -> None:
    status = model(llm.FakeGemini(model_info=_info()), "gemini-1.5-flash").status()
    assert status.ready and status.supports_tools is None and "unverified" in status.detail


def test_status_reports_a_model_without_generate_content(llm: Any) -> None:
    status = model(llm.FakeGemini(model_info=_info(["embedContent"]))).status()
    assert not status.model_available and not status.ready


@pytest.mark.parametrize(
    ("failure", "reachable", "text"),
    [
        (api_error(401, "UNAUTHENTICATED"), True, "GEMINI_API_KEY"),
        (api_error(404, "NOT_FOUND"), True, "AEGIS_GEMINI_MODEL"),
        (api_error(429, "RESOURCE_EXHAUSTED"), True, "rate limit"),
        (httpx.ConnectError("refused"), False, "not reachable"),
    ],
)
def test_status_failures(llm: Any, failure: Exception, reachable: bool, text: str) -> None:
    status = model(llm.FakeGemini(model_info=failure)).status()
    assert (status.configured, status.reachable, status.ready) == (True, reachable, False)
    assert text in status.detail


# ---------------------------------------------------------------- the real agent over Gemini
def test_the_investigation_agent_runs_on_gemini(llm: Any, tools: AnalystTools, kit: Any) -> None:
    def final(contents: list[types.Content], config: Any) -> Any:
        assert llm.parts_of(contents)[-1] == ("user", "text", FINALIZE_REQUEST)
        evidence = llm.parts_of(contents)[-2][2]
        incident = next(i for i in kit.ids_in([evidence]) if "-I" in i)
        finding = {"title": "t", "explanation": "e", "severity": "HIGH", "evidence_ids": [incident]}
        return llm.gemini_reply(llm.text(kit.answer([finding], answer="From Gemini.")))

    fake = llm.FakeGemini(
        llm.gemini_reply(llm.function_call("search_incidents", {"limit": 3}, "g1", SIGNATURE)),
        llm.gemini_reply(llm.text("I have what I need.")),
        final,
    )
    response, _ = InvestigationAgent(model(fake), tools).ask(
        kit.DEMO, "What were the most serious incidents?"
    )
    assert response.answer == "From Gemini." and response.removed_citations == []
    assert response.findings and response.findings[0].evidence
    assert [t.tool for t in response.tool_trace] == ["get_mission_summary", "search_incidents"]
    round_two = llm.parts_of(fake.requests[1]["contents"])
    assert ("user", "response", ("g1", "search_incidents")) in round_two
    result = fake.requests[1]["contents"][-1].parts[0].function_response.response
    assert json.dumps(result).count("AEGIS-DEMO-001-I") >= 1  # the real tool output went back


def test_the_final_request_after_tool_rounds_and_ready_asks_for_the_answer(
    llm: Any, tools: AnalystTools, kit: Any
) -> None:
    """F1/D1, as on Groq: after the tool rounds and READY, the structured request ends with an
    explicit final-answer request after the evidence transcript."""
    fake = llm.FakeGemini(
        llm.gemini_reply(llm.function_call("search_incidents", {"limit": 3}, "g1", SIGNATURE)),
        llm.gemini_reply(llm.text("READY")),
        llm.gemini_reply(llm.text(kit.answer([], answer="Answered."))),
    )
    response, _ = InvestigationAgent(model(fake), tools).ask(kit.DEMO, "Anything serious?")
    assert response.answer == "Answered."

    final = fake.requests[2]
    assert final["config"].tools is None and final["config"].response_json_schema
    parts = llm.parts_of(final["contents"])
    assert parts[-1] == ("user", "text", FINALIZE_REQUEST)
    assert parts[-2][:2] == ("user", "text") and parts[-2][2].startswith(EVIDENCE_HEADER)
    assert [text for _, _, text in parts].count(FINALIZE_REQUEST) == 1
    assert ("model", "text", "READY") not in parts  # the READY reply itself is not sent
