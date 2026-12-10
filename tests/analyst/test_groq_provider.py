"""Groq provider: configuration, factory selection, the GPT-OSS adapter's wire format, the
tool-call / reasoning round trip, usage, status and failures.

Every request goes to a fake ``urlopen``: no network, no Groq account, no API usage.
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
from aegis.bootstrap.container import build_chat_model
from aegis.core.config import Settings
from aegis.core.exceptions import ConfigurationError, LLMResponseError, LLMUnavailableError
from aegis.domain.llm import ChatMessage, ToolCall
from aegis.infrastructure.llm import groq
from aegis.infrastructure.llm.groq import GroqChatModel
from aegis.infrastructure.llm.ollama import OllamaChatModel

KEY = "gsk_test_not_a_real_key_0123456789"
BASE = "https://api.groq.com/openai/v1"
GPT_OSS = "openai/gpt-oss-20b"
SECRET_REASONING = "internal chain of thought: weigh incident levels before answering"


# ---------------------------------------------------------------- configuration
def test_groq_defaults() -> None:
    s = Settings()
    assert (s.groq_model, s.groq_base_url, s.groq_api_key) == (GPT_OSS, BASE, None)
    assert s.llm_provider == "ollama"  # Ollama stays the default provider


def test_groq_settings_are_read_from_the_environment() -> None:
    s = Settings.from_env(
        {
            "AEGIS_LLM_PROVIDER": "Groq",
            "GROQ_API_KEY": f"  {KEY}  ",
            "AEGIS_GROQ_MODEL": "openai/gpt-oss-120b",
            "AEGIS_GROQ_BASE_URL": "https://gateway.example.org/openai/v1/",
            "AEGIS_LLM_TIMEOUT_SECONDS": "30",
            "AEGIS_LLM_MAX_TOKENS": "900",
            "AEGIS_LLM_TEMPERATURE": "0.5",
        }
    )
    assert s.llm_provider == "groq" and s.groq_api_key == KEY
    assert s.groq_model == "openai/gpt-oss-120b" and s.llm_model == "openai/gpt-oss-120b"
    assert s.groq_base_url == "https://gateway.example.org/openai/v1"
    assert (s.llm_timeout_seconds, s.llm_max_tokens, s.llm_temperature) == (30, 900, 0.5)
    assert KEY not in repr(s)  # never in logs or tracebacks


def test_an_empty_groq_key_counts_as_not_set() -> None:
    assert Settings.from_env({"GROQ_API_KEY": "   "}).groq_api_key is None
    assert Settings.from_env({}).groq_api_key is None


def test_llm_model_follows_the_provider() -> None:
    assert Settings().llm_model == "ministral-3:3b"
    assert Settings(llm_provider="groq").llm_model == GPT_OSS


@pytest.mark.parametrize(
    "url",
    [
        "api.groq.com/openai/v1",
        "ftp://api.groq.com/openai/v1",
        "http://api.groq.com/openai/v1",  # would send the key in clear text
    ],
)
def test_invalid_groq_base_urls_fail_loudly(url: str) -> None:
    with pytest.raises(ConfigurationError, match="AEGIS_GROQ_BASE_URL"):
        Settings.from_env({"AEGIS_GROQ_BASE_URL": url})


@pytest.mark.parametrize(
    "url", ["http://localhost:8080/v1", "http://127.0.0.1:8080/v1", "http://[::1]:8080/v1"]
)
def test_plain_http_is_allowed_only_to_this_machine(url: str) -> None:
    assert Settings.from_env({"AEGIS_GROQ_BASE_URL": url}).groq_base_url == url


# ---------------------------------------------------------------- factory
def test_the_groq_provider_is_built_from_settings() -> None:
    """Without a fallback provider (AEGIS_LLM_FALLBACK=none) the plain Groq adapter is used."""
    model = build_chat_model(
        Settings(
            llm_provider="groq",
            groq_api_key=KEY,
            groq_model="openai/gpt-oss-120b",
            groq_base_url=BASE,
            llm_fallback="none",
        )
    )
    assert isinstance(model, GroqChatModel)
    assert model.name == "openai/gpt-oss-120b" and model.endpoint == BASE
    assert KEY not in repr(model)


def test_the_factory_still_builds_ollama_and_honours_none() -> None:
    assert isinstance(build_chat_model(Settings(llm_provider="ollama")), OllamaChatModel)
    with pytest.raises(LLMUnavailableError, match="AEGIS_LLM_PROVIDER=none"):
        build_chat_model(Settings(llm_provider="none"))


def test_groq_without_a_key_is_built_but_reports_not_configured(http: Any) -> None:
    fake = http()
    model = build_chat_model(Settings(llm_provider="groq"))
    status = model.status()
    assert (status.provider, status.configured, status.ready) == ("groq", False, False)
    assert "GROQ_API_KEY" in status.detail
    assert fake.requests == []  # nothing is sent without a key


# ---------------------------------------------------------------- the fake wire
class FakeHTTP:
    """Records each request and answers with the next scripted body (or raises it).

    A callable reply is given the request body and returns the reply, like a real server would.
    """

    def __init__(self, *replies: Any) -> None:
        self.replies = list(replies)
        self.requests: list[dict[str, Any]] = []

    def __call__(self, request: Any, timeout: float) -> Any:
        self.requests.append(
            {
                "url": request.full_url,
                "method": request.get_method(),
                "body": json.loads(request.data) if request.data else None,
                "headers": dict(request.header_items()),
                "timeout": timeout,
            }
        )
        reply = self.replies.pop(0)
        if callable(reply) and not isinstance(reply, BaseException):
            reply = reply(self.requests[-1]["body"])
        if isinstance(reply, BaseException):
            raise reply
        return io.BytesIO(reply if isinstance(reply, bytes) else json.dumps(reply).encode())


@pytest.fixture
def http(monkeypatch: pytest.MonkeyPatch) -> Any:
    def install(*replies: Any) -> FakeHTTP:
        fake = FakeHTTP(*replies)
        monkeypatch.setattr(groq.urllib.request, "urlopen", fake)
        return fake

    return install


class Sleeps(list[float]):
    def __call__(self, seconds: float) -> None:
        self.append(seconds)


def model(name: str = GPT_OSS, key: str | None = KEY, **kw: Any) -> GroqChatModel:
    return GroqChatModel(
        key, name, base_url=BASE + "/", timeout_seconds=90, max_tokens=1200, temperature=0.2, **kw
    )


def completion(
    content: str | None = "",
    tool_calls: list[dict[str, Any]] | None = None,
    reasoning: str | None = None,
    finish: str = "stop",
    usage: dict[str, Any] | None = None,
) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls is not None:
        message["tool_calls"] = tool_calls
    if reasoning is not None:
        message["reasoning"] = reasoning
    return {
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "model": GPT_OSS,
        "choices": [{"index": 0, "message": message, "finish_reason": finish}],
        "usage": usage
        if usage is not None
        else {
            "prompt_tokens": 812,
            "completion_tokens": 64,
            "total_tokens": 876,
            "completion_tokens_details": {"reasoning_tokens": 40},
        },
    }


def call(call_id: str, name: str, arguments: str) -> dict[str, Any]:
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": arguments}}


def http_error(code: int, body: bytes = b"", retry_after: str | None = None) -> urllib.error.HTTPError:
    headers = email.message.Message()
    if retry_after is not None:
        headers["retry-after"] = retry_after
    return urllib.error.HTTPError(f"{BASE}/chat/completions", code, "error", headers, io.BytesIO(body))


def groq_error(message: str, code: str = "x") -> bytes:
    return json.dumps({"error": {"message": message, "type": "invalid_request_error", "code": code}}).encode()


USER = [ChatMessage(role="system", content="rules"), ChatMessage(role="user", content="What happened?")]


# ---------------------------------------------------------------- chat: text
def test_a_text_reply_is_parsed_with_usage_and_duration(http: Any) -> None:
    fake = http(completion("Nothing unusual.", usage={"prompt_tokens": 120, "completion_tokens": 9}))
    reply = model().chat(USER)
    assert reply.message.role == "assistant" and reply.message.content == "Nothing unusual."
    assert reply.message.tool_calls == () and reply.message.reasoning is None
    assert (reply.model, reply.done_reason) == (GPT_OSS, "stop")
    assert (reply.prompt_tokens, reply.output_tokens) == (120, 9)
    assert reply.duration_seconds >= 0
    request = fake.requests[0]
    assert (request["method"], request["url"], request["timeout"]) == ("POST", f"{BASE}/chat/completions", 90)
    assert request["headers"]["Authorization"] == f"Bearer {KEY}"
    assert request["headers"]["Content-type"] == "application/json"
    body = request["body"]
    assert body["model"] == GPT_OSS and body["stream"] is False and body["temperature"] == 0.2
    assert body["messages"] == [
        {"role": "system", "content": "rules"},
        {"role": "user", "content": "What happened?"},
    ]
    assert "tools" not in body and "response_format" not in body


def test_missing_usage_is_reported_as_unknown_not_zero(http: Any) -> None:
    http(completion("ok", usage={}))
    reply = model().chat(USER)
    assert (reply.prompt_tokens, reply.output_tokens) == (None, None)


def test_a_length_cut_is_reported(http: Any) -> None:
    http(completion('{"answer": "trunc', finish="length"))
    assert model().chat(USER).done_reason == "length"


# ---------------------------------------------------------------- chat: tools
def test_all_nine_analyst_tools_are_sent_in_openai_format(http: Any) -> None:
    fake = http(completion("ok"))
    specs = AnalystTools.specs()
    model().chat(USER, specs)
    body = fake.requests[0]["body"]
    assert len(body["tools"]) == 9 and body["tool_choice"] == "auto"
    assert body["tools"] == json.loads(json.dumps(specs))
    assert {t["type"] for t in body["tools"]} == {"function"}
    assert {t["function"]["name"] for t in body["tools"]} == {
        "search_frames", "get_frame_details", "get_mission_details", "search_telemetry",
        "get_mission_timeline", "get_correlated_evidence", "search_incidents",
        "get_incident_details", "get_mission_summary",
    }  # fmt: skip


def test_a_tool_call_reply_keeps_its_id_arguments_and_reasoning(http: Any) -> None:
    http(
        completion(
            None,
            [call("call_7f3a", "get_incident_details", '{"incident_id": "AEGIS-DEMO-001-I001"}')],
            reasoning=SECRET_REASONING,
            finish="tool_calls",
        )
    )
    reply = model().chat(USER, AnalystTools.specs())
    assert reply.message.content == "" and reply.done_reason == "tool_calls"
    assert reply.message.tool_calls == (
        ToolCall(
            name="get_incident_details", arguments={"incident_id": "AEGIS-DEMO-001-I001"}, call_id="call_7f3a"
        ),
    )
    assert reply.message.reasoning == SECRET_REASONING
    assert SECRET_REASONING not in repr(reply.message)  # kept for the protocol, not for display or logs


@pytest.mark.parametrize(("arguments", "parsed"), [("", {}), ("{}", {}), ('{"limit": 5}', {"limit": 5})])
def test_json_string_arguments_are_parsed(http: Any, arguments: str, parsed: dict[str, Any]) -> None:
    http(completion(None, [call("c1", "search_incidents", arguments)]))
    assert model().chat(USER).message.tool_calls[0].arguments == parsed


@pytest.mark.parametrize(
    ("tool_calls", "message"),
    [
        ([call("c1", "search_incidents", "{limit: 5")], "not JSON for 'search_incidents'"),
        ([call("c1", "search_incidents", "[1, 2]")], "not an object"),
        ([{"id": "c1", "type": "function"}], "malformed tool call"),
        ([call("c1", "", "{}")], "without a function name"),
        ({"id": "c1"}, "not a list"),
    ],
)
def test_malformed_tool_calls_are_rejected(http: Any, tool_calls: Any, message: str) -> None:
    reply = completion(None)
    reply["choices"][0]["message"]["tool_calls"] = tool_calls
    http(reply)
    with pytest.raises(LLMResponseError, match=message):
        model().chat(USER)


def test_tool_results_go_back_paired_with_their_call_ids_and_reasoning(http: Any) -> None:
    fake = http(completion("done"))
    history = [
        *USER,
        ChatMessage(
            role="assistant",
            tool_calls=(ToolCall(name="search_incidents", arguments={"limit": 5}, call_id="call_1"),),
            reasoning=SECRET_REASONING,
        ),
        ChatMessage(role="tool", tool_name="search_incidents", tool_call_id="call_1", content='{"ok": true}'),
    ]
    model().chat(history, AnalystTools.specs())
    sent = fake.requests[0]["body"]["messages"]
    assert sent[2] == {
        "role": "assistant",
        "tool_calls": [
            {
                "id": "call_1",
                "type": "function",
                "function": {"name": "search_incidents", "arguments": '{"limit": 5}'},
            }
        ],
        "reasoning": SECRET_REASONING,  # GPT-OSS: its reasoning goes back with its tool call
    }
    assert sent[3] == {
        "role": "tool",
        "tool_call_id": "call_1",
        "name": "search_incidents",
        "content": '{"ok": true}',
    }


def test_tool_results_without_recorded_ids_are_paired_by_name_then_order(http: Any) -> None:
    fake = http(completion("done"))
    history = [
        *USER,
        ChatMessage(
            role="assistant",
            content="Checking.",
            tool_calls=(
                ToolCall(name="search_incidents", call_id="a"),
                ToolCall(name="search_frames"),  # no id from the model: one is assigned
            ),
        ),
        ChatMessage(role="tool", tool_name="search_frames", content="frames"),
        ChatMessage(role="tool", tool_name="search_incidents", content="incidents"),
    ]
    model().chat(history)
    sent = fake.requests[0]["body"]["messages"]
    assigned = sent[2]["tool_calls"][1]["id"]
    assert sent[2]["content"] == "Checking." and "reasoning" not in sent[2]
    assert assigned and assigned != "a"
    assert [(m["name"], m["tool_call_id"]) for m in sent[3:]] == [
        ("search_frames", assigned),
        ("search_incidents", "a"),
    ]


def test_a_tool_result_that_answers_no_call_is_refused_before_sending(http: Any) -> None:
    fake = http()
    with pytest.raises(LLMResponseError, match="does not answer any tool call"):
        model().chat([*USER, ChatMessage(role="tool", tool_name="search_frames", content="x")])
    assert fake.requests == []


def test_multiple_rounds_carry_every_call_id_and_reasoning(http: Any) -> None:
    """Two tool rounds then a text reply, through the same adapter, history growing each round."""
    fake = http(
        completion(
            None, [call("call_A", "search_incidents", "{}")], reasoning="first thoughts", finish="tool_calls"
        ),
        completion(
            None, [call("call_B", "get_frame_details", '{"frame_id": "F1"}')], reasoning="second thoughts"
        ),
        completion("All checked."),
    )
    m = model()
    history = list(USER)
    for _ in range(2):
        reply = m.chat(history, AnalystTools.specs(), max_tokens=256)
        history.append(reply.message)
        for c in reply.message.tool_calls:
            history.append(ChatMessage(role="tool", tool_name=c.name, tool_call_id=c.call_id, content="{}"))
    assert m.chat(history, AnalystTools.specs()).message.content == "All checked."
    last = fake.requests[2]["body"]["messages"]
    assert [
        (x["role"], x.get("tool_call_id") or [c["id"] for c in x.get("tool_calls", [])]) for x in last[2:]
    ] == [
        ("assistant", ["call_A"]),
        ("tool", "call_A"),
        ("assistant", ["call_B"]),
        ("tool", "call_B"),
    ]
    assert [x.get("reasoning") for x in last if x["role"] == "assistant"] == [
        "first thoughts",
        "second thoughts",
    ]


# ---------------------------------------------------------------- chat: limits and structured output
def test_token_limits_add_reasoning_headroom_and_never_exceed_the_configured_limit(http: Any) -> None:
    fake = http(completion("a"), completion("b"), completion("c"))
    m = model()
    m.chat(USER, max_tokens=256)
    m.chat(USER, max_tokens=50_000)
    m.chat(USER)
    sent = [r["body"]["max_completion_tokens"] for r in fake.requests]
    headroom = groq.REASONING_HEADROOM_TOKENS
    assert sent == [256 + headroom, 1200 + headroom, 1200 + headroom]
    assert {r["body"]["reasoning_effort"] for r in fake.requests} == {"low"}


def test_non_gpt_oss_models_get_no_reasoning_parameters(http: Any) -> None:
    fake = http(completion("a"))
    model("llama-3.3-70b-versatile").chat(USER, max_tokens=256)
    body = fake.requests[0]["body"]
    assert "reasoning_effort" not in body and body["max_completion_tokens"] == 256


def test_structured_answer_requests_use_json_schema_without_tools(http: Any) -> None:
    fake = http(completion('{"answer": "x"}'))
    schema = {"type": "object", "properties": {"answer": {"type": "string"}}}
    reply = model().chat(USER, AnalystTools.specs(), response_format=schema)
    body = fake.requests[0]["body"]
    assert body["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "aegis_answer", "strict": False, "schema": schema},
    }
    assert "tools" not in body and "tool_choice" not in body  # Groq cannot combine the two
    assert reply.message.content == '{"answer": "x"}'


# ---------------------------------------------------------------- failures
def test_a_missing_key_fails_without_sending_anything(http: Any) -> None:
    fake = http()
    with pytest.raises(LLMUnavailableError, match="GROQ_API_KEY is not set"):
        model(key=None).chat(USER)
    assert fake.requests == []


@pytest.mark.parametrize(
    ("failure", "error", "message"),
    [
        (http_error(401, groq_error("Invalid API Key")), LLMUnavailableError, "check GROQ_API_KEY"),
        (http_error(403, groq_error("Forbidden")), LLMUnavailableError, "HTTP 403"),
        (http_error(404, groq_error("model does not exist")), LLMUnavailableError, "AEGIS_GROQ_MODEL"),
        (http_error(413, groq_error("Request too large")), LLMUnavailableError, "too large"),
        (http_error(429, groq_error("Rate limit reached"), "45"), LLMUnavailableError, "Retry after 45 s"),
        (http_error(429, groq_error("Rate limit reached")), LLMUnavailableError, "rate limit"),
        (http_error(500, b"oops"), LLMUnavailableError, "temporarily unavailable \\(HTTP 500\\)"),
        (http_error(503, groq_error("over capacity")), LLMUnavailableError, "over capacity"),
        (
            http_error(400, groq_error("Failed to call a function", "tool_use_failed")),
            LLMResponseError,
            "HTTP 400",
        ),
        (TimeoutError("timed out"), LLMUnavailableError, "did not answer within 90 s"),
        (urllib.error.URLError(TimeoutError("timed out")), LLMUnavailableError, "did not answer within 90 s"),
        (
            urllib.error.URLError(ConnectionRefusedError(10061, "refused")),
            LLMUnavailableError,
            "not reachable",
        ),
        (b"<html>bad gateway</html>", LLMResponseError, "not JSON"),
        (b"[1, 2]", LLMResponseError, "not an object"),
        ({"error": {"message": "internal"}}, LLMUnavailableError, "returned an error"),
        ({"id": "x", "choices": []}, LLMResponseError, "no choices"),
        ({"id": "x", "choices": [{"index": 0}]}, LLMResponseError, "no message"),
    ],
)
def test_failures_are_explicit_never_a_fake_answer(
    http: Any, failure: Any, error: type[Exception], message: str
) -> None:
    http(failure)
    with pytest.raises(error, match=message) as caught:
        model(sleep=Sleeps()).chat(USER)
    assert KEY not in str(caught.value)


def test_a_short_rate_limit_wait_is_retried_once(http: Any) -> None:
    fake = http(http_error(429, groq_error("Rate limit reached"), "2"), completion("ok"))
    sleeps = Sleeps()
    assert model(sleep=sleeps).chat(USER).message.content == "ok"
    assert sleeps == [2.0] and len(fake.requests) == 2


def test_a_second_rate_limit_is_not_retried_again(http: Any) -> None:
    fake = http(http_error(429, b"", "1"), http_error(429, b"", "1"))
    sleeps = Sleeps()
    with pytest.raises(LLMUnavailableError, match="HTTP 429"):
        model(sleep=sleeps).chat(USER)
    assert sleeps == [1.0] and len(fake.requests) == 2


def test_an_echoed_key_is_redacted_from_error_details(http: Any) -> None:
    http(http_error(401, groq_error(f"Invalid API Key {KEY}")))
    with pytest.raises(LLMUnavailableError) as caught:
        model().chat(USER)
    assert KEY not in str(caught.value) and "[redacted]" in str(caught.value)


def test_neither_the_key_nor_the_reasoning_is_logged(http: Any, caplog: pytest.LogCaptureFixture) -> None:
    http(
        completion(None, [call("c1", "search_incidents", "{}")], reasoning=SECRET_REASONING),
        http_error(429, b"", "1"),
        http_error(401, b""),
    )
    caplog.set_level(logging.DEBUG)
    m = model(sleep=Sleeps())
    m.chat(USER)
    with pytest.raises(LLMUnavailableError):
        m.chat(USER)
    logged = " ".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    assert "llm chat" in logged and "reasoning_tokens" in logged
    assert KEY not in logged and SECRET_REASONING not in logged


# ---------------------------------------------------------------- status
MODELS = {
    "object": "list",
    "data": [
        {"id": GPT_OSS, "object": "model", "active": True},
        {"id": "openai/gpt-oss-120b", "object": "model", "active": True},
        {"id": "llama-3.3-70b-versatile", "object": "model", "active": True},
        {"id": "retired-model", "object": "model", "active": False},
    ],
}


def test_status_is_ready_when_the_key_is_accepted_and_the_model_offered(http: Any) -> None:
    fake = http(MODELS)
    status = model().status()
    assert status.ready and (status.provider, status.model, status.endpoint) == ("groq", GPT_OSS, BASE)
    assert status.supports_tools is True and "tool calling" in status.detail
    request = fake.requests[0]
    assert (request["method"], request["url"]) == ("GET", f"{BASE}/models")
    assert request["timeout"] == groq.STATUS_TIMEOUT_SECONDS
    assert request["headers"]["Authorization"] == f"Bearer {KEY}"
    assert KEY not in status.model_dump_json()


def test_status_reports_a_model_not_offered(http: Any) -> None:
    http(MODELS)
    status = model("openai/gpt-oss-999b").status()
    assert (status.reachable, status.model_available, status.ready) == (True, False, False)
    assert "not offered" in status.detail and GPT_OSS in status.detail


def test_status_reports_an_inactive_model(http: Any) -> None:
    http(MODELS)
    status = model("retired-model").status()
    assert not status.model_available and "not active" in status.detail


def test_status_leaves_tool_support_unverified_for_other_models(http: Any) -> None:
    http(MODELS)
    status = model("llama-3.3-70b-versatile").status()
    assert status.supports_tools is None and status.ready and "unverified" in status.detail


def test_status_reports_a_rejected_key_as_reachable_but_not_ready(http: Any) -> None:
    http(http_error(401, groq_error("Invalid API Key")))
    status = model().status()
    assert (status.configured, status.reachable, status.model_available, status.ready) == (
        True,
        True,
        False,
        False,
    )
    assert "GROQ_API_KEY" in status.detail


def test_status_does_not_wait_on_a_rate_limit(http: Any) -> None:
    http(http_error(429, b"", "2"))
    sleeps = Sleeps()
    status = model(sleep=sleeps).status()
    assert not status.ready and "429" in status.detail and sleeps == []


def test_status_reports_an_unreachable_endpoint(http: Any) -> None:
    http(urllib.error.URLError(ConnectionRefusedError(10061, "refused")))
    status = model().status()
    assert (status.configured, status.reachable, status.ready) == (True, False, False)
    assert "not reachable" in status.detail


def test_status_never_raises_on_a_malformed_listing(http: Any) -> None:
    http(b"not json")
    status = model().status()
    assert not status.ready and "not JSON" in status.detail


# ---------------------------------------------------------------- the real agent over the Groq wire
def test_the_investigation_agent_round_trips_ids_and_reasoning_and_hides_reasoning(
    http: Any, tools: AnalystTools, kit: Any
) -> None:
    """InvestigationAgent + GroqChatModel against a faked Groq: the tool result is paired with
    the model's call id, GPT-OSS reasoning goes back on the next round, and none of it reaches
    the answer users see."""
    fake = http(
        completion(None, [call("call_inc", "search_incidents", '{"limit": 3}')], reasoning=SECRET_REASONING),
        completion("I have what I need."),
        completion(kit.answer()),
    )
    agent = InvestigationAgent(model(), tools)
    response, conversation = agent.ask(kit.DEMO, "What were the most serious incidents?")
    assert response.tools_used.count("search_incidents") == 1

    round_two = fake.requests[1]["body"]
    assistant = next(m for m in round_two["messages"] if m.get("tool_calls"))
    assert assistant["tool_calls"][0]["id"] == "call_inc"
    assert assistant["reasoning"] == SECRET_REASONING
    results = [m for m in round_two["messages"] if m["role"] == "tool"]
    assert [(m["tool_call_id"], m["name"]) for m in results] == [("call_inc", "search_incidents")]
    assert "AEGIS-DEMO-001" in results[0]["content"]  # the real tool output, not a placeholder

    final = fake.requests[2]["body"]
    assert "response_format" in final and "tools" not in final and "tool_choice" not in final
    assert all(
        "reasoning" not in m and "tool_calls" not in m and m["role"] != "tool" for m in final["messages"]
    )
    assert SECRET_REASONING not in json.dumps(final)  # not even flattened into the transcript
    assert results[0]["content"] in final["messages"][-2]["content"]  # the evidence itself is kept
    assert final["messages"][-1] == {"role": "user", "content": groq.FINALIZE_REQUEST}

    shown = response.model_dump_json() + conversation.model_dump_json()
    assert SECRET_REASONING not in shown and "reasoning" not in json.loads(response.model_dump_json())


# ---------------------------------------------------------------- regression: final answer after tool rounds
TOOL_CHOICE_NONE = "Tool choice is none, but model called a tool"


def groq_like(answer: str) -> Any:
    """Groq's observed behaviour on a structured-answer request without tools: when the history
    still holds the tool-call protocol, GPT-OSS calls another tool and Groq answers HTTP 400."""

    def reply(body: dict[str, Any]) -> Any:
        assert "tools" not in body and "tool_choice" not in body
        protocol = [m for m in body["messages"] if m["role"] == "tool" or "tool_calls" in m]
        if protocol:
            return http_error(400, groq_error(TOOL_CHOICE_NONE, "tool_use_failed"))
        return completion(answer)

    return reply


def investigation(kit: Any, final: Any) -> tuple[Any, ...]:
    return (
        completion(None, [call("call_inc", "search_incidents", '{"limit": 3}')], reasoning=SECRET_REASONING),
        completion(None, [call("call_sum", "get_mission_details", "")], reasoning="more private thoughts"),
        completion("I have what I need."),
        final,
    )


def test_old_payload_reproduces_the_production_400(
    http: Any, tools: AnalystTools, kit: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sending the investigation history unchanged (the previous behaviour) fails exactly as in
    production. This proves the simulator reproduces the bug the next test guards against.

    The 400 on the structured-answer request is an ``LLMStructuredOutputError``. Since the
    finalization recovery (tests/analyst/test_structured_finalization.py), the agent no longer
    crashes on it. It retries once, and with no finalizer configured it reports a clear
    "no answer" carrying Groq's error code."""
    monkeypatch.setattr(groq, "_final_answer_messages", list)
    fake = http(*investigation(kit, groq_like(kit.answer())), groq_like(kit.answer()))  # + the one retry
    response, _ = InvestigationAgent(model(), tools).ask(kit.DEMO, "What were the most serious incidents?")
    assert len(fake.requests) == 5  # 3 investigation rounds, the final answer, one retry
    assert response.findings == [] and "did not return a valid structured answer" in response.answer
    notice = next(n for n in response.notices if n.startswith("No language model produced"))
    assert "error code tool_use_failed; simpler retry: error code tool_use_failed" in notice


def test_final_answer_after_tool_rounds_sends_evidence_as_text_not_tool_protocol(
    http: Any, tools: AnalystTools, kit: Any
) -> None:
    fake = http(*investigation(kit, groq_like(kit.answer(answer="Final, from the evidence."))))
    response, _ = InvestigationAgent(model(), tools).ask(kit.DEMO, "What were the most serious incidents?")
    assert (
        response.answer == "Final, from the evidence." and response.tools_used.count("search_incidents") == 1
    )

    last_tool_round = fake.requests[2]["body"]["messages"]  # the investigation history, protocol intact
    tool_results = [m["content"] for m in last_tool_round if m["role"] == "tool"]
    assert len(tool_results) == 2 and [m["tool_call_id"] for m in last_tool_round if m["role"] == "tool"] == [
        "call_inc",
        "call_sum",
    ]

    final = fake.requests[3]["body"]
    assert set(final) == {
        "model",
        "messages",
        "temperature",
        "max_completion_tokens",
        "stream",
        "reasoning_effort",
        "response_format",
    }  # fmt: skip  -- no tools, no tool_choice
    assert final["response_format"]["type"] == "json_schema"
    sent = final["messages"]
    # rules, question + context, evidence, then the explicit request for the answer
    assert [m["role"] for m in sent] == ["system", "user", "user", "user"]
    assert sent[3]["content"] == groq.FINALIZE_REQUEST
    assert all(set(m) == {"role", "content"} for m in sent)  # no tool_calls / tool_call_id / name / reasoning
    evidence = sent[2]["content"]
    assert evidence.startswith(groq.EVIDENCE_HEADER)
    for result in tool_results:  # every retrieved result, verbatim, in order
        assert result in evidence
    assert evidence.index(tool_results[0]) < evidence.index(tool_results[1])
    assert set(kit.ids_in(tool_results)) <= set(kit.ids_in([evidence]))
    assert 'Tool: search_incidents\nArguments: {"limit": 3}' in evidence
    assert "Tool: get_mission_details\nArguments: {}" in evidence
    dumped = json.dumps(final)
    assert SECRET_REASONING not in dumped and "more private thoughts" not in dumped


def test_citation_checks_still_apply_to_the_flattened_final_answer(
    http: Any, tools: AnalystTools, kit: Any
) -> None:
    fabricated = "AEGIS-DEMO-001-I999"
    fake = http(completion(None, [call("call_inc", "search_incidents", "{}")]), completion("Done."), None)
    retrieved: list[str] = []

    def final(body: dict[str, Any]) -> Any:
        incident = next(i for i in kit.ids_in([body["messages"][2]["content"]]) if "-I" in i)
        retrieved.append(incident)
        finding = {
            "title": "t",
            "explanation": "e",
            "severity": "HIGH",
            "evidence_ids": [incident, fabricated],
        }
        return groq_like(kit.answer([finding]))(body)

    fake.replies[-1] = final
    response, _ = InvestigationAgent(model(), tools).ask(kit.DEMO, "Anything serious?")
    assert response.findings[0].evidence_ids == retrieved
    assert response.removed_citations == [fabricated]


def test_an_invalid_final_answer_is_retried_over_the_same_flattened_history(
    http: Any, tools: AnalystTools, kit: Any
) -> None:
    fake = http(
        completion(None, [call("call_inc", "search_incidents", "{}")], reasoning=SECRET_REASONING),
        completion("Done."),
        groq_like('{"answer": "missing the required fields"}'),
        groq_like(kit.answer(answer="Second try.")),
    )
    response, _ = InvestigationAgent(model(), tools).ask(kit.DEMO, "Anything serious?")
    assert response.answer == "Second try."
    first, retry = fake.requests[2]["body"]["messages"], fake.requests[3]["body"]["messages"]
    assert first[-1] == {"role": "user", "content": groq.FINALIZE_REQUEST}  # the first request asked for it
    assert retry[: len(first) - 1] == first[:-1]  # same evidence transcript, then the correction
    assert retry[-2] == {"role": "assistant", "content": '{"answer": "missing the required fields"}'}
    assert retry[-1]["role"] == "user" and "could not be used" in retry[-1]["content"]
    assert groq.FINALIZE_REQUEST not in [m["content"] for m in retry]  # ends on the agent's own request


def test_the_final_answer_payload_for_a_given_history(http: Any) -> None:
    """The exact structured-answer request, and the caller's history left untouched."""
    fake = http(completion('{"answer": "x"}'))
    history = [
        ChatMessage(role="system", content="rules"),
        ChatMessage(role="user", content="Earlier question"),
        ChatMessage(role="assistant", content="Earlier answer", reasoning="old thoughts"),
        ChatMessage(role="user", content="What happened?"),
        ChatMessage(
            role="assistant",
            content="Let me check.",
            reasoning=SECRET_REASONING,
            tool_calls=(ToolCall(name="search_incidents", arguments={"limit": 2}, call_id="c1"),),
        ),
        ChatMessage(role="tool", tool_name="search_incidents", tool_call_id="c1", content='{"ids": ["I1"]}'),
        ChatMessage(
            role="assistant", tool_calls=(ToolCall(name="get_frame_details", arguments={"frame_id": "F7"}),)
        ),
        ChatMessage(role="tool", tool_name="get_frame_details", content='{"ok": false, "error": "budget"}'),
    ]
    before = [m.model_dump() for m in history]
    schema = {"type": "object", "properties": {"answer": {"type": "string"}}}
    model().chat(history, AnalystTools.specs(), response_format=schema, max_tokens=None)
    assert [m.model_dump() for m in history] == before  # the investigation history is not modified

    body = fake.requests[0]["body"]
    assert body == {
        "model": GPT_OSS,
        "messages": [
            {"role": "system", "content": "rules"},
            {"role": "user", "content": "Earlier question"},
            {"role": "assistant", "content": "Earlier answer"},
            {"role": "user", "content": "What happened?"},
            {"role": "assistant", "content": "Let me check."},
            {
                "role": "user",
                "content": groq.EVIDENCE_HEADER
                + '\n\nTool: search_incidents\nArguments: {"limit": 2}\nResult:\n{"ids": ["I1"]}'
                + '\n\nTool: get_frame_details\nArguments: {"frame_id": "F7"}\nResult:\n'
                + '{"ok": false, "error": "budget"}',
            },
            {"role": "user", "content": groq.FINALIZE_REQUEST},
        ],
        "temperature": 0.2,
        "max_completion_tokens": 1200 + groq.REASONING_HEADROOM_TOKENS,
        "stream": False,
        "reasoning_effort": "low",
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "aegis_answer", "strict": False, "schema": schema},
        },
    }


def test_tool_rounds_still_send_the_full_tool_protocol(http: Any) -> None:
    """Flattening applies only to the structured-answer request."""
    fake = http(completion("ok"))
    history = [
        *USER,
        ChatMessage(
            role="assistant",
            reasoning=SECRET_REASONING,
            tool_calls=(ToolCall(name="search_incidents", call_id="c1"),),
        ),
        ChatMessage(role="tool", tool_name="search_incidents", tool_call_id="c1", content="{}"),
    ]
    model().chat(history, AnalystTools.specs(), max_tokens=256)
    sent = fake.requests[0]["body"]["messages"]
    assert sent[2]["tool_calls"][0]["id"] == "c1" and sent[2]["reasoning"] == SECRET_REASONING
    assert sent[3]["role"] == "tool" and sent[3]["tool_call_id"] == "c1"
    assert fake.requests[0]["body"]["tool_choice"] == "auto"


def test_a_history_ending_with_assistant_text_gets_an_explicit_final_request(http: Any) -> None:
    """Groq treats a trailing assistant message as a prefix to continue; the answer request
    therefore always ends with a user message."""
    fake = http(completion('{"answer": "x"}'))
    history = [*USER, ChatMessage(role="assistant", content="Thinking aloud.", reasoning=SECRET_REASONING)]
    model().chat(history, response_format={"type": "object"})
    sent = fake.requests[0]["body"]["messages"]
    assert sent[-2:] == [
        {"role": "assistant", "content": "Thinking aloud."},
        {"role": "user", "content": groq.FINALIZE_REQUEST},
    ]
    assert SECRET_REASONING not in json.dumps(sent)


def test_the_final_request_after_tool_rounds_and_ready_asks_for_the_answer(
    http: Any, tools: AnalystTools, kit: Any
) -> None:
    """F1/D1: the agent does not append the READY reply, so the flattened history ends with the
    evidence block. The structured request must still end with an explicit final-answer request."""
    fake = http(*investigation(kit, groq_like(kit.answer(answer="Answered."))))
    response, _ = InvestigationAgent(model(), tools).ask(kit.DEMO, "What were the most serious incidents?")
    assert response.answer == "Answered."

    final = fake.requests[3]["body"]["messages"]
    assert final[-1] == {"role": "user", "content": groq.FINALIZE_REQUEST}
    assert final[-2]["role"] == "user" and final[-2]["content"].startswith(groq.EVIDENCE_HEADER)
    assert [m["content"] for m in final].count(groq.FINALIZE_REQUEST) == 1
    assert "I have what I need." not in json.dumps(final)  # the READY reply itself is not sent
