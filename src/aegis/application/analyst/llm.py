"""The chat-model port the analyst agent depends on.

The application layer knows only this contract; the message types are in
``aegis.domain.llm``. The Ollama and Groq adapters live in ``infrastructure/llm``; tests use a
scripted fake. No LLM SDK is imported here.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Protocol

from aegis.domain.llm import ChatMessage, ChatReply, ModelStatus


class ChatModel(Protocol):
    """A chat model with native function calling.

    ``chat`` raises ``LLMUnavailableError`` when the model cannot be reached or used
    and ``LLMResponseError`` when its reply cannot be parsed. It never fabricates a reply.
    """

    @property
    def name(self) -> str: ...

    def chat(
        self,
        messages: Sequence[ChatMessage],
        tools: Sequence[dict[str, Any]] = (),
        response_format: dict[str, Any] | None = None,
        max_tokens: int | None = None,
    ) -> ChatReply: ...

    def status(self) -> ModelStatus: ...
