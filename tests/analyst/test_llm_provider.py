"""LLM provider: configuration, the Ollama adapter's wire format, reply parsing and failures.

The adapter is exercised against a fake ``urlopen``; no network and no model are used.
"""

from __future__ import annotations

import io
import json
import urllib.error
from typing import Any

import pytest

from aegis.bootstrap.container import build_chat_model
from aegis.core.config import Settings
from aegis.core.exceptions import ConfigurationError, LLMResponseError, LLMUnavailableError
from aegis.domain.llm import ChatMessage, ToolCall
from aegis.infrastructure.llm import ollama
from aegis.infrastructure.llm.ollama import OllamaChatModel


# ---------------------------------------------------------------- configuration
def test_defaults_match_the_specified_local_setup() -> None:
    s = Settings()
    assert (s.llm_provider, s.ollama_base_url, s.ollama_model) == (
        "ollama",
        "http://localhost:11434",
        "ministral-3:3b",
    )
    assert (s.llm_timeout_seconds, s.llm_max_tokens, s.llm_temperature) == (90, 1200, 0.2)
    assert s.ollama_api_key is None


def test_llm_settings_are_read_from_the_environment() -> None:
    s = Settings.from_env(
        {
            "AEGIS_LLM_PROVIDER": "ollama",
            "AEGIS_OLLAMA_BASE_URL": "https://llm.example.org/",
            "AEGIS_OLLAMA_MODEL": "gemma3:4b",
            "AEGIS_OLLAMA_API_KEY": "secret-token",
            "AEGIS_LLM_TIMEOUT_SECONDS": "300",
            "AEGIS_LLM_MAX_TOKENS": "800",
            "AEGIS_LLM_TEMPERATURE": "0",
            "AEGIS_LLM_CONTEXT_TOKENS": "8192",
        }
    )
    assert s.ollama_base_url == "https://llm.example.org" and s.ollama_model == "gemma3:4b"
    assert (s.llm_timeout_seconds, s.llm_max_tokens, s.llm_temperature, s.llm_context_tokens) == (
        300,
        800,
        0,
        8192,
    )
    assert s.ollama_api_key == "secret-token"
    assert "secret-token" not in repr(s)  # the key never appears in logs or tracebacks


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({"AEGIS_LLM_PROVIDER": "openai"}, "AEGIS_LLM_PROVIDER"),
        ({"AEGIS_OLLAMA_BASE_URL": "localhost:11434"}, "AEGIS_OLLAMA_BASE_URL"),
        ({"AEGIS_OLLAMA_BASE_URL": "ftp://host"}, "AEGIS_OLLAMA_BASE_URL"),
        ({"AEGIS_LLM_TEMPERATURE": "3"}, "AEGIS_LLM_TEMPERATURE"),
        ({"AEGIS_LLM_TIMEOUT_SECONDS": "0"}, "AEGIS_LLM_TIMEOUT_SECONDS"),
        ({"AEGIS_LLM_MAX_TOKENS": "lots"}, "AEGIS_LLM_MAX_TOKENS"),
    ],
)
def test_invalid_llm_settings_fail_loudly(env: dict[str, str], message: str) -> None:
    with pytest.raises(ConfigurationError, match=message):
        Settings.from_env(env)


def test_provider_none_disables_the_analyst_with_a_clear_reason() -> None:
    with pytest.raises(LLMUnavailableError, match="AEGIS_LLM_PROVIDER=none"):
        build_chat_model(Settings(llm_provider="none"))


def test_the_ollama_provider_is_built_from_settings() -> None:
    model = build_chat_model(Settings(ollama_base_url="http://127.0.0.1:9/", ollama_model="ministral-3:3b"))
    assert isinstance(model, OllamaChatModel)
    assert model.name == "ministral-3:3b" and model.endpoint == "http://127.0.0.1:9"


# ---------------------------------------------------------------- the wire
class FakeHTTP:
    """Records each request and answers with the next scripted body (or raises it)."""

    def __init__(self, *replies: Any) -> None:
        self.replies = list(replies)
        self.requests: list[dict[str, Any]] = []

    def __call__(self, request: Any, timeout: float) -> Any:
        body = json.loads(request.data) if request.data else None
        self.requests.append(
            {
                "url": request.full_url,
                "method": request.get_method(),
                "body": body,
                "headers": dict(request.header_items()),
                "timeout": timeout,
            }
        )
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        raw = reply if isinstance(reply, bytes) else json.dumps(reply).encode()
        return io.BytesIO(raw)


@pytest.fixture
def http(monkeypatch: pytest.MonkeyPatch) -> Any:
    def install(*replies: Any) -> FakeHTTP:
        fake = FakeHTTP(*replies)
        monkeypatch.setattr(ollama.urllib.request, "urlopen", fake)
        return fake

    return install


def model(**kw: Any) -> OllamaChatModel:
    return OllamaChatModel(
        "http://localhost:11434/",
        "ministral-3:3b",
        timeout_seconds=90,
        max_tokens=1200,
        temperature=0.2,
        context_tokens=16384,
        **kw,
    )


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_incidents",
            "description": "d",
            "parameters": {"type": "object", "properties": {}},
        },
    }
]


def test_chat_sends_the_native_chat_request(http: Any) -> None:
    fake = http(
        {"model": "ministral-3:3b", "message": {"role": "assistant", "content": "hi"}, "done_reason": "stop"}
    )
    msgs = [
        ChatMessage(role="system", content="s"),
        ChatMessage(role="user", content="q"),
        ChatMessage(
            role="assistant", tool_calls=(ToolCall(name="search_incidents", arguments={"limit": 3}),)
        ),
        ChatMessage(role="tool", tool_name="search_incidents", content="{}"),
    ]
    reply = model().chat(msgs, TOOLS, response_format={"type": "object"}, max_tokens=256)
    req = fake.requests[0]
    assert (
        req["url"] == "http://localhost:11434/api/chat" and req["method"] == "POST" and req["timeout"] == 90
    )
    body = req["body"]
    assert body["model"] == "ministral-3:3b" and body["stream"] is False
    assert body["options"] == {"temperature": 0.2, "num_predict": 256, "num_ctx": 16384}
    assert body["tools"] == TOOLS and body["format"] == {"type": "object"}
    assert body["messages"][2]["tool_calls"] == [
        {"function": {"name": "search_incidents", "arguments": {"limit": 3}}}
    ]
    assert body["messages"][3] == {"role": "tool", "content": "{}", "tool_name": "search_incidents"}
    assert "Authorization" not in req["headers"]
    assert reply.message.content == "hi" and reply.message.tool_calls == ()


def test_max_tokens_never_exceeds_the_configured_limit(http: Any) -> None:
    fake = http({"message": {"content": ""}}, {"message": {"content": ""}})
    model().chat([ChatMessage(role="user", content="q")], max_tokens=5000)
    model().chat([ChatMessage(role="user", content="q")])
    assert [r["body"]["options"]["num_predict"] for r in fake.requests] == [1200, 1200]
    assert all("tools" not in r["body"] and "format" not in r["body"] for r in fake.requests)


def test_api_key_is_sent_as_a_bearer_token(http: Any) -> None:
    fake = http({"message": {"content": ""}})
    model(api_key="k-123").chat([ChatMessage(role="user", content="q")])
    assert fake.requests[0]["headers"]["Authorization"] == "Bearer k-123"


@pytest.mark.parametrize("arguments", [{"incident_id": "X-I001"}, '{"incident_id": "X-I001"}'])
def test_tool_calls_are_parsed_from_objects_or_json_strings(http: Any, arguments: Any) -> None:
    http(
        {
            "message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"id": "c1", "function": {"name": "get_incident_details", "arguments": arguments}}
                ],
            }
        }
    )
    reply = model().chat([ChatMessage(role="user", content="q")], TOOLS)
    (call,) = reply.message.tool_calls
    assert call.name == "get_incident_details" and call.arguments == {"incident_id": "X-I001"}


def test_unparseable_tool_arguments_are_rejected(http: Any) -> None:
    http({"message": {"content": "", "tool_calls": [{"function": {"name": "t", "arguments": "{not json"}}]}})
    with pytest.raises(LLMResponseError):
        model().chat([ChatMessage(role="user", content="q")], TOOLS)


@pytest.mark.parametrize(
    ("failure", "error", "message"),
    [
        (
            urllib.error.URLError(ConnectionRefusedError(10061, "refused")),
            LLMUnavailableError,
            "not reachable",
        ),
        (TimeoutError("timed out"), LLMUnavailableError, "did not answer within 90 s"),
        (
            urllib.error.URLError(TimeoutError("timed out")),
            LLMUnavailableError,
            "did not answer within 90 s",
        ),
        (
            urllib.error.HTTPError("u", 404, "nf", {}, io.BytesIO(b'{"error":"model not found"}')),  # type: ignore[arg-type]
            LLMUnavailableError,
            "ollama pull ministral-3:3b",
        ),
        (
            urllib.error.HTTPError("u", 401, "no", {}, io.BytesIO(b"")),
            LLMUnavailableError,  # type: ignore[arg-type]
            "AEGIS_OLLAMA_API_KEY",
        ),
        (b"<html>proxy error</html>", LLMResponseError, "not JSON"),
        ({"error": "out of memory"}, LLMUnavailableError, "out of memory"),
        ({"done": True}, LLMResponseError, "no message"),
    ],
)
def test_failures_are_explicit_never_a_fake_answer(
    http: Any, failure: Any, error: type[Exception], message: str
) -> None:
    http(failure)
    with pytest.raises(error, match=message):
        model().chat([ChatMessage(role="user", content="q")])


# ---------------------------------------------------------------- availability
def test_status_ready_only_when_installed_and_tool_capable(http: Any) -> None:
    http({"models": [{"name": "ministral-3:3b"}]}, {"capabilities": ["completion", "vision", "tools"]})
    s = model().status()
    assert s.ready and s.reachable and s.model_available and s.supports_tools


def test_status_reports_a_missing_model(http: Any) -> None:
    http({"models": [{"name": "gemma3:4b"}]})
    s = model().status()
    assert s.reachable and not s.model_available and not s.ready
    assert "not installed" in s.detail and "gemma3:4b" in s.detail


def test_status_reports_a_model_without_tool_calling(http: Any) -> None:
    http({"models": [{"name": "ministral-3:3b"}]}, {"capabilities": ["completion", "vision"]})
    s = model().status()
    assert s.model_available and not s.supports_tools and not s.ready
    assert "tool calling" in s.detail


def test_status_when_the_endpoint_does_not_report_capabilities(http: Any) -> None:
    """A host without /api/show: tool support is UNKNOWN (None), never assumed true or false."""
    http(
        {"models": [{"name": "ministral-3:3b"}]}, urllib.error.HTTPError("u", 404, "nf", {}, io.BytesIO(b""))
    )  # type: ignore[arg-type]
    s = model().status()
    assert s.model_available and s.supports_tools is None and s.ready
    assert "unverified" in s.detail


def test_status_reports_an_unreachable_endpoint(http: Any) -> None:
    fake = http(urllib.error.URLError(ConnectionRefusedError(10061, "refused")))
    s = model().status()
    assert not s.reachable and not s.ready and "not reachable" in s.detail
    assert fake.requests[0]["timeout"] == ollama.STATUS_TIMEOUT_SECONDS
