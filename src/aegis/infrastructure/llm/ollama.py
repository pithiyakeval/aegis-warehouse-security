"""Ollama native chat API adapter (``POST /api/chat``) with native function calling.

Standard library HTTP only (``urllib``): no SDK, no new dependency. Works with a local
Ollama (default ``http://localhost:11434``) or any remotely reachable Ollama-compatible
endpoint; an optional bearer token is sent for the latter and never logged.

Failures are explicit. Temporary (``LLMTemporarilyUnavailableError``): the endpoint is not
reachable or is overloaded (HTTP 502/503/504), or the model did not answer in time
(``LLMTimeoutError``). Permanent (``LLMUnavailableError``): the model is missing, the key is
refused, or another HTTP error. ``LLMResponseError``: a reply that is not valid Ollama JSON.
Nothing is ever fabricated in their place.
"""

from __future__ import annotations

import json
import logging
import socket
import time
import urllib.error
import urllib.request
from collections.abc import Sequence
from typing import Any

from aegis.core.exceptions import (
    LLMResponseError,
    LLMTemporarilyUnavailableError,
    LLMTimeoutError,
    LLMUnavailableError,
)
from aegis.core.investigation_budget import output_limit, provider_timeout
from aegis.domain.llm import ChatMessage, ChatReply, ModelStatus, ToolCall

log = logging.getLogger(__name__)

STATUS_TIMEOUT_SECONDS = 5
# Keep the model loaded between questions: reloading and re-reading the prompt is the
# slowest part on a CPU-only machine.
KEEP_ALIVE = "30m"


class OllamaChatModel:
    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        timeout_seconds: float = 90,
        max_tokens: int = 1200,
        temperature: float = 0.2,
        context_tokens: int = 16384,
        api_key: str | None = None,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._model = model
        self._timeout = timeout_seconds
        self._max_tokens = max_tokens
        self._temperature = temperature
        self._context = context_tokens
        self._api_key = api_key

    @property
    def name(self) -> str:
        return self._model

    @property
    def endpoint(self) -> str:
        return self._base

    # ------------------------------------------------------------------ HTTP
    def _request(self, path: str, body: dict[str, Any] | None, timeout: float) -> dict[str, Any]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = urllib.request.Request(
            f"{self._base}{path}", data=data, headers=headers, method="POST" if body is not None else "GET"
        )
        if self._api_key:
            request.add_unredirected_header("Authorization", f"Bearer {self._api_key}")
        timeout = provider_timeout(timeout)
        phase = "provider_transport"
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                phase = "provider_response"
                raw = response.read()
        except urllib.error.HTTPError as exc:
            detail = _error_detail(exc)
            if exc.code == 404:
                raise LLMUnavailableError(
                    f"The model '{self._model}' is not available at {self._base} "
                    f"({detail}). Pull it with `ollama pull {self._model}`."
                ) from None
            if exc.code in (401, 403):
                raise LLMUnavailableError(
                    f"The LLM endpoint {self._base} refused the request (HTTP {exc.code}): "
                    "check AEGIS_OLLAMA_API_KEY."
                ) from None
            if exc.code in (502, 503, 504):  # overloaded or restarting: the same request may work later
                raise LLMTemporarilyUnavailableError(
                    f"The LLM endpoint {self._base} is temporarily unavailable (HTTP {exc.code}): {detail}"
                ) from None
            raise LLMUnavailableError(
                f"The LLM endpoint {self._base} returned HTTP {exc.code}: {detail}"
            ) from None
        except TimeoutError:
            raise self._timed_out(timeout, phase) from None
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError | socket.timeout):
                raise self._timed_out(timeout, "provider_connection") from None
            raise LLMTemporarilyUnavailableError(
                f"The LLM endpoint {self._base} is not reachable ({exc.reason}). Is Ollama running?"
            ) from None
        except OSError as exc:
            raise LLMTemporarilyUnavailableError(
                f"The LLM endpoint {self._base} is not reachable ({exc})."
            ) from None
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            raise LLMResponseError(
                f"The LLM endpoint {self._base} returned a body that is not JSON."
            ) from None
        if not isinstance(parsed, dict):
            raise LLMResponseError("The LLM endpoint returned JSON that is not an object.")
        return parsed

    def _timed_out(self, timeout: float, phase: str) -> LLMTimeoutError:
        return LLMTimeoutError(
            f"The model '{self._model}' did not answer within {timeout:.0f} s (AEGIS_LLM_TIMEOUT_SECONDS).",
            phase=phase,
        )

    # ------------------------------------------------------------------ chat
    def chat(
        self,
        messages: Sequence[ChatMessage],
        tools: Sequence[dict[str, Any]] = (),
        response_format: dict[str, Any] | None = None,
        max_tokens: int | None = None,
    ) -> ChatReply:
        body: dict[str, Any] = {
            "model": self._model,
            "messages": [_wire_message(m) for m in messages],
            "stream": False,
            "keep_alive": KEEP_ALIVE,
            "options": {
                "temperature": self._temperature,
                "num_predict": output_limit(
                    min(max_tokens, self._max_tokens) if max_tokens else self._max_tokens
                ),
                "num_ctx": self._context,
            },
        }
        if tools:
            body["tools"] = list(tools)
        if response_format is not None:
            body["format"] = response_format
        started = time.perf_counter()
        reply = self._request("/api/chat", body, self._timeout)
        elapsed = time.perf_counter() - started
        if "error" in reply:
            raise LLMUnavailableError(
                f"The model '{self._model}' returned an error: {str(reply['error'])[:300]}"
            )
        message = reply.get("message")
        if not isinstance(message, dict):
            raise LLMResponseError("The LLM reply has no message.")
        calls = tuple(_parse_tool_call(c) for c in message.get("tool_calls") or ())
        log.info(
            "llm chat",
            extra={
                "model": self._model,
                "seconds": round(elapsed, 2),
                "tool_calls": len(calls),
                "prompt_tokens": reply.get("prompt_eval_count"),
                "output_tokens": reply.get("eval_count"),
            },
        )
        return ChatReply(
            message=ChatMessage(
                role="assistant", content=str(message.get("content") or ""), tool_calls=calls
            ),
            model=str(reply.get("model") or self._model),
            done_reason=reply.get("done_reason"),
            prompt_tokens=reply.get("prompt_eval_count"),
            output_tokens=reply.get("eval_count"),
            duration_seconds=elapsed,
        )

    # ------------------------------------------------------------------ status
    def status(self) -> ModelStatus:
        """Probe the endpoint: reachable? model installed? does it declare tool support?"""

        def result(reachable: bool, available: bool, tools: bool | None, detail: str) -> ModelStatus:
            return ModelStatus(
                provider="ollama",
                model=self._model,
                endpoint=self._base,
                configured=True,
                reachable=reachable,
                model_available=available,
                supports_tools=tools,
                detail=detail,
            )

        try:
            tags = self._request("/api/tags", None, STATUS_TIMEOUT_SECONDS)
        except (LLMUnavailableError, LLMResponseError) as exc:
            return result(False, False, False, str(exc))
        names = {str(m.get("name")) for m in tags.get("models") or () if isinstance(m, dict)}
        if self._model not in names and f"{self._model}:latest" not in names:
            return result(
                True,
                False,
                False,
                f"Model '{self._model}' is not installed at {self._base}. "
                f"Installed: {', '.join(sorted(names)) or 'none'}.",
            )
        try:
            show = self._request("/api/show", {"model": self._model}, STATUS_TIMEOUT_SECONDS)
        except (LLMUnavailableError, LLMResponseError):
            # Some Ollama-compatible hosts do not serve /api/show: tool support is then UNKNOWN, not
            # assumed. The first question shows it (a model without tools makes no tool calls).
            return result(
                True,
                True,
                None,
                f"Model '{self._model}' is available; this endpoint does not report its capabilities, "
                "so tool calling is unverified.",
            )
        capabilities = [str(c) for c in show.get("capabilities") or ()]
        if "tools" not in capabilities:
            return result(
                True,
                True,
                False,
                f"Model '{self._model}' does not declare tool calling "
                f"(capabilities: {', '.join(capabilities) or 'none'}).",
            )
        return result(True, True, True, f"Model '{self._model}' is available with native tool calling.")


def _wire_message(m: ChatMessage) -> dict[str, Any]:
    wire: dict[str, Any] = {"role": m.role, "content": m.content}
    if m.tool_calls:
        wire["tool_calls"] = [{"function": {"name": c.name, "arguments": c.arguments}} for c in m.tool_calls]
    if m.tool_name:
        wire["tool_name"] = m.tool_name
    return wire


def _parse_tool_call(raw: Any) -> ToolCall:
    if not isinstance(raw, dict) or not isinstance(raw.get("function"), dict):
        raise LLMResponseError("The model returned a malformed tool call.")
    function = raw["function"]
    arguments = function.get("arguments") or {}
    if isinstance(arguments, str):  # some models send a JSON string
        try:
            arguments = json.loads(arguments) if arguments.strip() else {}
        except json.JSONDecodeError:
            raise LLMResponseError(
                f"The model sent tool arguments that are not JSON for '{function.get('name')}'."
            ) from None
    if not isinstance(arguments, dict):
        raise LLMResponseError("The model sent tool arguments that are not an object.")
    return ToolCall(
        name=str(function.get("name") or ""),
        arguments=arguments,
        call_id=str(raw["id"]) if raw.get("id") else None,
    )


def _error_detail(exc: urllib.error.HTTPError) -> str:
    try:
        body = json.loads(exc.read() or b"{}")
        return str(body.get("error") or exc.reason)[:300]
    except (json.JSONDecodeError, OSError, AttributeError):
        return str(exc.reason)[:300]
