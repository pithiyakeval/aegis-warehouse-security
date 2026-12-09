"""Fixtures for the AI analyst tests.

The evidence is real: an in-memory SQLite database holding the simulated demo mission,
analysed by the deterministic pipeline, read through the real tools and services. Only
the language model is replaced, by ``ScriptedModel``: it plays back a script of tool calls
and builds its final answer from the TEXT of the tool results it was sent, exactly as a
real model must (it has no other access to the evidence).
"""

from __future__ import annotations

import email.message
import io
import json
import re
import urllib.error
from collections.abc import Callable, Iterator, Sequence
from typing import Any

import pytest
from google.genai import types

from aegis.application.analyst import AnalystTools, InvestigationAgent
from aegis.bootstrap.container import (
    VideoIntelligence,
    build_analyst_tools,
    build_mission_analysis,
    build_video_intelligence,
)
from aegis.domain.llm import ChatMessage, ChatReply, ModelStatus, ToolCall

DEMO = "AEGIS-DEMO-001"
ID_PATTERN = re.compile(r"AEGIS-DEMO-001(?:-[FTI]\d{3,9}(?:-[HDN]\d{2,3})?)?")

Calls = list[tuple[str, dict[str, Any]]]
Step = str | Calls | Callable[[Sequence[ChatMessage]], "str | Calls"]
Final = str | Callable[[Sequence[ChatMessage]], str]


def tool_texts(messages: Sequence[ChatMessage]) -> list[str]:
    return [m.content for m in messages if m.role == "tool"]


def ids_in(texts: Sequence[str]) -> list[str]:
    return list(dict.fromkeys(i for t in texts for i in ID_PATTERN.findall(t)))


def tool_json(messages: Sequence[ChatMessage], name: str) -> list[dict[str, Any]]:
    """The parsed results the model received from one tool."""
    return [json.loads(m.content) for m in messages if m.role == "tool" and m.tool_name == name]


def answer(findings: list[dict[str, Any]] | None = None, **fields: Any) -> str:
    body: dict[str, Any] = {
        "answer": "An answer.",
        "summary": "A summary.",
        "findings": findings or [],
        "recommendations": [],
        "limitations": [],
        "confidence": 0.8,
    }
    body.update(fields)
    return json.dumps(body)


class ScriptedModel:
    """A deterministic stand-in for the language model (implements the ``ChatModel`` port)."""

    name = "scripted-test-model"

    def __init__(
        self, steps: Sequence[Step] = (), final: Final | Sequence[Final] = "", ready: bool = True
    ) -> None:
        self.steps = list(steps)
        self.finals = list(final) if isinstance(final, list | tuple) else [final]
        self.calls: list[dict[str, Any]] = []
        self.ready = ready

    def status(self) -> ModelStatus:
        return ModelStatus(
            provider="ollama",
            model=self.name,
            endpoint="http://scripted",
            configured=True,
            reachable=self.ready,
            model_available=self.ready,
            supports_tools=self.ready,
            detail="scripted test model" if self.ready else "scripted: offline",
        )

    def chat(
        self,
        messages: Sequence[ChatMessage],
        tools: Sequence[dict[str, Any]] = (),
        response_format: dict[str, Any] | None = None,
        max_tokens: int | None = None,
    ) -> ChatReply:
        self.calls.append(
            {
                "messages": list(messages),
                "tools": list(tools),
                "response_format": response_format,
                "max_tokens": max_tokens,
            }
        )
        if response_format is not None:
            final = self.finals.pop(0) if len(self.finals) > 1 else self.finals[0]
            content = final(messages) if callable(final) else final
            return ChatReply(message=ChatMessage(role="assistant", content=content), model=self.name)
        step = self.steps.pop(0) if self.steps else "READY"
        if callable(step):  # decides from what it was sent, like a real model
            step = step(messages)
        if isinstance(step, str):
            message = ChatMessage(role="assistant", content=step)
        else:
            message = ChatMessage(
                role="assistant", tool_calls=tuple(ToolCall(name=n, arguments=a) for n, a in step)
            )
        return ChatReply(message=message, model=self.name, done_reason="stop")


@pytest.fixture(scope="module")
def store() -> Iterator[VideoIntelligence]:
    """The demo mission, analysed (incidents, rule hits, detections exist). Read-only in these tests."""
    vi = build_video_intelligence(database_path=":memory:")
    vi.load_demo_mission()
    build_mission_analysis(vi).analyse(DEMO)
    yield vi
    vi.close()


@pytest.fixture
def unanalysed() -> Iterator[VideoIntelligence]:
    vi = build_video_intelligence(database_path=":memory:")
    vi.load_demo_mission()
    yield vi
    vi.close()


@pytest.fixture(scope="module")
def tools(store: VideoIntelligence) -> AnalystTools:
    return build_analyst_tools(store)


@pytest.fixture
def make_agent(tools: AnalystTools) -> Callable[..., tuple[InvestigationAgent, ScriptedModel]]:
    def make(
        steps: Sequence[Step] = (), final: Final | Sequence[Final] = "", **limits: int
    ) -> tuple[InvestigationAgent, ScriptedModel]:
        model = ScriptedModel(steps, final)
        return InvestigationAgent(model, tools, **limits), model

    return make


@pytest.fixture
def kit() -> Any:
    """The helpers above, for test modules (conftest modules are not importable by name)."""
    from types import SimpleNamespace

    return SimpleNamespace(
        DEMO=DEMO,
        ScriptedModel=ScriptedModel,
        answer=answer,
        ids_in=ids_in,
        tool_texts=tool_texts,
        tool_json=tool_json,
    )


# ======================================================================== cloud LLM fakes
# A scripted ``urlopen`` for Groq and a scripted ``google-genai`` client for Gemini. No network.
GROQ_BASE = "https://api.groq.com/openai/v1"


# ---------------------------------------------------------------- Groq (HTTP)
class FakeHTTP:
    """Records each request and answers with the next scripted body, exception, or callable(body)."""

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


def groq_completion(
    content: str | None = "",
    tool_calls: list[dict[str, Any]] | None = None,
    reasoning: str | None = None,
    finish: str = "stop",
) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls is not None:
        message["tool_calls"] = tool_calls
    if reasoning is not None:
        message["reasoning"] = reasoning
    return {
        "model": "openai/gpt-oss-20b",
        "choices": [{"index": 0, "message": message, "finish_reason": finish}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 10},
    }


def groq_call(call_id: str, name: str, arguments: str) -> dict[str, Any]:
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": arguments}}


def http_error(code: int, message: str = "error", retry_after: str | None = None) -> urllib.error.HTTPError:
    headers = email.message.Message()
    if retry_after is not None:
        headers["retry-after"] = retry_after
    body = json.dumps({"error": {"message": message, "type": "x", "code": "x"}}).encode()
    return urllib.error.HTTPError(f"{GROQ_BASE}/chat/completions", code, "error", headers, io.BytesIO(body))


# ---------------------------------------------------------------- Gemini (SDK client)
class FakeGemini:
    """Stands in for ``genai.Client``: ``.models.generate_content`` and ``.models.get``.

    Each scripted reply is a ``GenerateContentResponse``, an exception to raise, or a callable
    ``(contents, config) -> reply`` that decides from what it was sent, like the real API.
    """

    def __init__(self, *replies: Any, model_info: Any = None) -> None:
        self.replies = list(replies)
        self.requests: list[dict[str, Any]] = []
        self.gets: list[dict[str, Any]] = []
        self.model_info = model_info
        self.models = self

    def generate_content(self, *, model: str, contents: Any, config: Any = None) -> Any:
        self.requests.append({"model": model, "contents": contents, "config": config})
        reply = self.replies.pop(0)
        if callable(reply) and not isinstance(reply, BaseException | types.GenerateContentResponse):
            reply = reply(contents, config)
        if isinstance(reply, BaseException):
            raise reply
        return reply

    def get(self, *, model: str, config: Any = None) -> Any:
        self.gets.append({"model": model, "config": config})
        if isinstance(self.model_info, BaseException):
            raise self.model_info
        return self.model_info


def gemini_reply(
    *parts: types.Part,
    finish: str | None = "STOP",
    usage: dict[str, int] | None = None,
    model_version: str = "gemini-3.8-flash",
) -> types.GenerateContentResponse:
    return types.GenerateContentResponse(
        candidates=[
            types.Candidate(content=types.Content(role="model", parts=list(parts)), finish_reason=finish)
        ],
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            **(usage if usage is not None else {"prompt_token_count": 900, "candidates_token_count": 30})
        ),
        model_version=model_version,
    )


def text(value: str) -> types.Part:
    return types.Part(text=value)


def function_call(
    name: str, args: dict[str, Any] | None = None, call_id: str | None = None, signature: bytes | None = None
) -> types.Part:
    return types.Part(
        function_call=types.FunctionCall(name=name, args=args or {}, id=call_id), thought_signature=signature
    )


def parts_of(contents: list[types.Content]) -> list[tuple[str, str, Any]]:
    """(role, kind, detail) for every part sent: a compact view of a Gemini request."""
    out: list[tuple[str, str, Any]] = []
    for content in contents:
        for part in content.parts or []:
            if part.function_call is not None:
                out.append((str(content.role), "call", (part.function_call.id, part.function_call.name)))
            elif part.function_response is not None:
                out.append(
                    (str(content.role), "response", (part.function_response.id, part.function_response.name))
                )
            else:
                out.append((str(content.role), "text", part.text))
    return out


@pytest.fixture
def llm() -> Any:
    """The cloud-LLM fakes above, for test modules (conftest modules are not importable by name)."""
    from types import SimpleNamespace

    return SimpleNamespace(
        GROQ_BASE=GROQ_BASE,
        FakeHTTP=FakeHTTP,
        groq_completion=groq_completion,
        groq_call=groq_call,
        http_error=http_error,
        FakeGemini=FakeGemini,
        gemini_reply=gemini_reply,
        text=text,
        function_call=function_call,
        parts_of=parts_of,
    )
