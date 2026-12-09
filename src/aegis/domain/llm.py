"""Value types of a chat exchange with a language model (messages, tool calls, status).

Provider-neutral: no SDK or HTTP code. The port that uses them is
``aegis.application.analyst.llm.ChatModel``; adapters live in ``infrastructure/llm``.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Role = Literal["system", "user", "assistant", "tool"]


class ToolCall(BaseModel):
    """A structured function call requested by the model (native tool calling)."""

    model_config = ConfigDict(frozen=True)

    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    call_id: str | None = None
    # Opaque provider token that must accompany this call when it is sent back (Gemini's base64
    # thought signature). Only the provider that issued it reads it; never shown or logged.
    signature: str | None = Field(default=None, repr=False)


class ChatMessage(BaseModel):
    model_config = ConfigDict(frozen=True)

    role: Role
    content: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    tool_name: str | None = None  # for role="tool": which tool produced this result
    # For role="tool": the ``ToolCall.call_id`` this result answers (OpenAI-style providers pair on it).
    tool_call_id: str | None = None
    # For role="assistant": the model's separate reasoning text, when a provider returns one (Groq
    # GPT-OSS). Kept only so it can be sent back on later tool rounds; never shown to users or logged.
    reasoning: str | None = Field(default=None, repr=False)
    # For role="assistant": the provider that generated it ("groq", "gemini", ...). Adapters send
    # provider-specific metadata (reasoning, signatures) only back to the provider that made it.
    provider: str | None = None


class ChatReply(BaseModel):
    message: ChatMessage
    model: str
    done_reason: str | None = None  # "stop", "length" (output limit reached), ...
    prompt_tokens: int | None = None
    output_tokens: int | None = None
    duration_seconds: float = 0.0
    provider: str | None = None  # which provider answered (set by adapters and the fallback router)
    notice: str | None = None  # operator-facing note, e.g. that the router switched provider


class ModelStatus(BaseModel):
    """What is actually known about the configured model. Never assumed."""

    provider: str
    model: str
    endpoint: str
    configured: bool
    reachable: bool
    model_available: bool
    supports_tools: bool | None  # None: the endpoint does not say (e.g. no /api/show)
    detail: str
    # With automatic fallback: the other provider in the chain (this status is the active one).
    fallback: ModelStatus | None = None
    notice: str | None = None  # e.g. "Groq is cooling down after a rate limit; Gemini is active."

    @property
    def ready(self) -> bool:
        known_ok = self.configured and self.reachable and self.model_available
        return known_ok and self.supports_tools is not False
