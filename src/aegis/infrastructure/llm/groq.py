"""Groq chat completions adapter (``POST {base}/chat/completions``, OpenAI-compatible) for GPT-OSS.

Standard library HTTP only (``urllib``): no SDK, no new dependency. The API key is sent as a
bearer token and is never logged, never put in an exception message, and never shown.

Protocol notes (Groq documentation):

* Tool calls arrive as ``{"id", "type": "function", "function": {"name", "arguments": "<JSON>"}}``;
  each tool result is sent back as ``{"role": "tool", "tool_call_id": <that id>, ...}``.
* GPT-OSS returns its reasoning in a separate ``message.reasoning`` field. It is kept on the
  assistant ``ChatMessage`` and sent back with that message on later tool rounds; it is never
  returned to the agent's answer, the API or the dashboard.
* Structured Outputs cannot be combined with tool use on Groq, so a request with a
  ``response_format`` (the agent's final answer) is sent without tools and without
  ``tool_choice``. Its history is flattened first (``_final_answer_messages``): every tool call
  and its full result become a plain-text evidence transcript, and no assistant ``tool_calls``,
  ``tool`` messages or reasoning are sent. With the tool-call protocol still in the history,
  GPT-OSS tends to call another tool, which Groq rejects with HTTP 400 "Tool choice is none,
  but model called a tool". The caller's message list is never modified.

Failures are explicit: ``LLMUnavailableError`` (no key, rejected key, rate limit, timeout,
unreachable, HTTP error) or ``LLMResponseError`` (a reply AEGIS cannot use). Nothing is fabricated.
"""

from __future__ import annotations

import json
import logging
import socket
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from typing import Any

from aegis.core.analyst_diagnostics import event
from aegis.core.exceptions import (
    LLMResponseError,
    LLMStructuredOutputError,
    LLMTemporarilyUnavailableError,
    LLMTimeoutError,
    LLMUnavailableError,
)
from aegis.core.investigation_budget import output_limit, provider_timeout, transport_retry
from aegis.domain.llm import ChatMessage, ChatReply, ModelStatus, ToolCall
from aegis.infrastructure.llm.transcript import EVIDENCE_HEADER as EVIDENCE_HEADER
from aegis.infrastructure.llm.transcript import FINALIZE_REQUEST as FINALIZE_REQUEST
from aegis.infrastructure.llm.transcript import final_answer_messages as _final_answer_messages

log = logging.getLogger(__name__)

PROVIDER = "groq"
DEFAULT_BASE_URL = "https://api.groq.com/openai/v1"
DEFAULT_MODEL = "openai/gpt-oss-20b"
STATUS_TIMEOUT_SECONDS = 5
# GPT-OSS reasons before it answers, and its reasoning tokens count against
# max_completion_tokens. "low" keeps tool rounds short; the headroom is added on top of the
# caller's limit so a 256-token tool round is not used up by reasoning alone.
REASONING_EFFORT = "low"
REASONING_HEADROOM_TOKENS = 512
# One retry after a 429 when Groq asks for a short wait; longer waits fail fast instead. With an
# automatic fallback provider the factory sets this to 0: the router switches instead of waiting.
MAX_RATE_LIMIT_WAIT_SECONDS = 10.0
# Models for which Groq documents native tool calling and the reasoning_effort parameter.
GPT_OSS_PREFIX = "openai/gpt-oss-"
USER_AGENT = "aegis-analyst"
MISSING_KEY = "GROQ_API_KEY is not set: the Groq provider needs an API key (AEGIS_LLM_PROVIDER=groq)."


class _Refused(LLMUnavailableError):
    """Groq answered with an HTTP error status (the endpoint itself was reachable)."""


class _RefusedForNow(_Refused, LLMTemporarilyUnavailableError):
    """Groq answered 429, 413 (tokens-per-minute limit) or 5xx: worth retrying later or elsewhere."""


class GroqChatModel:
    def __init__(
        self,
        api_key: str | None,
        model: str = DEFAULT_MODEL,
        *,
        base_url: str = DEFAULT_BASE_URL,
        timeout_seconds: float = 90,
        max_tokens: int = 1200,
        temperature: float = 0.2,
        reasoning_effort: str | None = REASONING_EFFORT,
        rate_limit_wait_seconds: float = MAX_RATE_LIMIT_WAIT_SECONDS,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._api_key = api_key or None
        self._model = model
        self._base = base_url.rstrip("/")
        self._timeout = timeout_seconds
        self._max_tokens = max_tokens
        self._temperature = temperature
        self._reasoning_effort = reasoning_effort
        self._max_wait = rate_limit_wait_seconds
        self._sleep = sleep

    def __repr__(self) -> str:  # never the key
        return f"GroqChatModel(model={self._model!r}, endpoint={self._base!r})"

    @property
    def name(self) -> str:
        return self._model

    @property
    def endpoint(self) -> str:
        return self._base

    @property
    def configured(self) -> bool:
        """An API key is set (says nothing about whether Groq accepts it)."""
        return self._api_key is not None

    @property
    def _is_gpt_oss(self) -> bool:
        return self._model.startswith(GPT_OSS_PREFIX)

    # ------------------------------------------------------------------ HTTP
    def _request(
        self,
        path: str,
        body: dict[str, Any] | None,
        timeout: float,
        *,
        retry: bool = True,
        structured: bool = False,
    ) -> dict[str, Any]:
        if not self._api_key:
            raise LLMUnavailableError(MISSING_KEY)
        for attempt in (1, 2):
            try:
                return self._send(path, body, timeout)
            except urllib.error.HTTPError as exc:
                detail, error_code, generation = self._error_detail(exc)
                if generation is not None:
                    # Which phase failed and what the rejected output looked like, never its text.
                    log.warning(
                        "groq could not generate the requested output",
                        extra={
                            "http_status": exc.code,
                            "error_code": error_code,
                            "phase": "final_answer" if structured else "tool_round",
                            "failed_generation_shape": generation[0],
                            "failed_generation_chars": generation[1],
                        },
                    )
                wait = _retry_after(exc)
                retryable = exc.code == 429 and retry and attempt == 1
                if retryable and wait is not None and wait <= self._max_wait:
                    log.warning("groq rate limited; retrying once", extra={"wait_seconds": wait})
                    transport_retry(wait)
                    event("retry", stage="groq_429", attempt=2, wait_seconds=wait)
                    self._sleep(wait)
                    continue
                raise self._http_error(exc.code, detail, wait, error_code, structured) from None
        raise AssertionError("unreachable")  # pragma: no cover

    def _send(self, path: str, body: dict[str, Any] | None, timeout: float) -> dict[str, Any]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        }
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
        except urllib.error.HTTPError:
            raise
        except TimeoutError:
            raise self._timed_out(timeout, phase) from None
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError | socket.timeout):
                raise self._timed_out(timeout, "provider_connection") from None
            raise LLMTemporarilyUnavailableError(
                f"Groq ({self._base}) is not reachable ({exc.reason})."
            ) from None
        except OSError as exc:
            raise LLMTemporarilyUnavailableError(f"Groq ({self._base}) is not reachable ({exc}).") from None
        try:
            parsed = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise LLMResponseError(f"Groq ({self._base}) returned a body that is not JSON.") from None
        if not isinstance(parsed, dict):
            raise LLMResponseError("Groq returned JSON that is not an object.")
        return parsed

    def _timed_out(self, timeout: float, phase: str) -> LLMUnavailableError:
        return LLMTimeoutError(
            f"The Groq model '{self._model}' did not answer within {timeout:.0f} s "
            "(AEGIS_LLM_TIMEOUT_SECONDS).",
            phase=phase,
        )

    def _http_error(
        self,
        code: int,
        detail: str,
        wait: float | None,
        error_code: str | None = None,
        structured: bool = False,
    ) -> LLMUnavailableError | LLMResponseError:
        if code in (400, 422):
            if structured:  # e.g. "json_validate_failed": no valid JSON for the requested schema
                return LLMStructuredOutputError(
                    f"Groq could not produce the structured answer for '{self._model}' "
                    f"(HTTP {code}): {detail}",
                    code=error_code,
                )
            # e.g. "tool_use_failed": the model produced a tool call Groq could not parse.
            return LLMResponseError(f"Groq rejected the request for '{self._model}' (HTTP {code}): {detail}")
        if code == 401:
            return _Refused(f"Groq rejected the API key (HTTP 401): check GROQ_API_KEY. {detail}")
        if code == 403:
            return _Refused(
                f"Groq refused access (HTTP 403): check GROQ_API_KEY and that it may use "
                f"'{self._model}'. {detail}"
            )
        if code == 404:
            return _Refused(
                f"The model '{self._model}' is not available on Groq ({detail}). Check AEGIS_GROQ_MODEL."
            )
        if code == 413:
            # On Groq a request over the tokens-per-minute limit is answered 413: a quota, not a bug.
            return _RefusedForNow(
                f"The request is too large for the Groq model's limits (HTTP 413): {detail}",
                retry_after=wait,
                rate_limited=True,
            )
        if code == 429:
            after = f" Retry after {wait:.0f} s." if wait is not None else ""
            return _RefusedForNow(
                f"Groq rate limit reached for '{self._model}' (HTTP 429): {detail}.{after}",
                retry_after=wait,
                rate_limited=True,
            )
        if code >= 500:
            return _RefusedForNow(
                f"Groq is temporarily unavailable (HTTP {code}): {detail}", retry_after=wait
            )
        return _Refused(f"Groq returned HTTP {code}: {detail}")

    def _error_detail(self, exc: urllib.error.HTTPError) -> tuple[str, str | None, tuple[str, int] | None]:
        """Groq's error message and code, and the shape and length of its ``failed_generation``
        if it sent one. Never the ``failed_generation`` text itself (raw model output)."""
        code: str | None = None
        generation: tuple[str, int] | None = None
        try:
            body = json.loads(exc.read() or b"{}")
            error = body.get("error") if isinstance(body, dict) else None
            message = error.get("message") if isinstance(error, dict) else error
            if isinstance(error, dict) and isinstance(error.get("code"), str):
                code = error["code"]
            if isinstance(error, dict) and "failed_generation" in error:
                generation = _generation_shape(error["failed_generation"])
            text = str(message or exc.reason)
        except (json.JSONDecodeError, UnicodeDecodeError, OSError, AttributeError):
            text = str(exc.reason)
        if self._api_key:
            text = text.replace(self._api_key, "[redacted]")
        return text[:300], code, generation

    # ------------------------------------------------------------------ chat
    def chat(
        self,
        messages: Sequence[ChatMessage],
        tools: Sequence[dict[str, Any]] = (),
        response_format: dict[str, Any] | None = None,
        max_tokens: int | None = None,
    ) -> ChatReply:
        limit = min(max_tokens, self._max_tokens) if max_tokens else self._max_tokens
        finalizing = response_format is not None
        body: dict[str, Any] = {
            "model": self._model,
            "messages": _wire_messages(_final_answer_messages(messages) if finalizing else messages),
            "temperature": self._temperature,
            "max_completion_tokens": output_limit(
                limit + (REASONING_HEADROOM_TOKENS if self._is_gpt_oss else 0)
            ),
            "stream": False,
        }
        if self._is_gpt_oss and self._reasoning_effort:
            body["reasoning_effort"] = self._reasoning_effort
        if response_format is not None:
            # Groq: Structured Outputs and tool use cannot be combined. The answer round gets no
            # tools and no tool_choice, over a history without tool-call protocol messages.
            # Best-effort (strict: false): the agent's schema has optional fields, and the agent
            # validates the result itself.
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "aegis_answer", "strict": False, "schema": response_format},
            }
        elif tools:
            body["tools"] = list(tools)
            body["tool_choice"] = "auto"
        started = time.perf_counter()
        reply = self._request("/chat/completions", body, self._timeout, structured=finalizing)
        elapsed = time.perf_counter() - started
        if "error" in reply:
            raise LLMUnavailableError(
                f"The Groq model '{self._model}' returned an error: {str(reply['error'])[:300]}"
            )
        choices = reply.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise LLMResponseError("The Groq reply has no choices.")
        message = choices[0].get("message")
        if not isinstance(message, dict):
            raise LLMResponseError("The Groq reply has no message.")
        raw_calls = message.get("tool_calls") or ()
        if not isinstance(raw_calls, list | tuple):
            raise LLMResponseError("The Groq reply has tool calls that are not a list.")
        calls = tuple(_parse_tool_call(c) for c in raw_calls)
        content = message.get("content")
        reasoning = message.get("reasoning")
        raw_usage = reply.get("usage")
        usage: dict[str, Any] = raw_usage if isinstance(raw_usage, dict) else {}
        details = usage.get("completion_tokens_details")
        prompt_tokens = _count(usage.get("prompt_tokens"))
        output_tokens = _count(usage.get("completion_tokens"))
        log.info(
            "llm chat",
            extra={
                "provider": PROVIDER,
                "model": self._model,
                "seconds": round(elapsed, 2),
                "tool_calls": len(calls),
                "prompt_tokens": prompt_tokens,
                "output_tokens": output_tokens,
                "reasoning_tokens": _count(details.get("reasoning_tokens"))
                if isinstance(details, dict)
                else None,
            },
        )
        finish = choices[0].get("finish_reason")
        return ChatReply(
            message=ChatMessage(
                role="assistant",
                content=content if isinstance(content, str) else "",
                tool_calls=calls,
                reasoning=reasoning if isinstance(reasoning, str) and reasoning else None,
                provider=PROVIDER,
            ),
            model=str(reply.get("model") or self._model),
            done_reason=str(finish) if finish is not None else None,
            prompt_tokens=prompt_tokens,
            output_tokens=output_tokens,
            duration_seconds=elapsed,
            provider=PROVIDER,
        )

    # ------------------------------------------------------------------ status
    def status(self) -> ModelStatus:
        """Key set? Groq reachable and the key accepted? Model offered to this key? Never raises."""

        def result(
            configured: bool, reachable: bool, available: bool, tools: bool | None, detail: str
        ) -> ModelStatus:
            return ModelStatus(
                provider=PROVIDER,
                model=self._model,
                endpoint=self._base,
                configured=configured,
                reachable=reachable,
                model_available=available,
                supports_tools=tools,
                detail=detail,
            )

        if not self._api_key:
            return result(False, False, False, False, MISSING_KEY)
        try:
            listing = self._request("/models", None, STATUS_TIMEOUT_SECONDS, retry=False)
        except _Refused as exc:  # Groq answered, but refused (bad key, rate limit, outage)
            return result(True, True, False, False, str(exc))
        except (LLMUnavailableError, LLMResponseError) as exc:
            return result(True, False, False, False, str(exc))
        entries = [e for e in listing.get("data") or () if isinstance(e, dict)]
        models = {str(e.get("id")): e for e in entries}
        entry = models.get(self._model)
        if entry is None:
            offered = ", ".join(sorted(models)[:12]) or "none"
            return result(
                True,
                True,
                False,
                False,
                f"Model '{self._model}' is not offered by Groq to this key. Offered: {offered}.",
            )
        if entry.get("active") is False:
            return result(
                True, True, False, False, f"Model '{self._model}' is listed by Groq but not active."
            )
        if self._is_gpt_oss:
            return result(
                True,
                True,
                True,
                True,
                f"Model '{self._model}' is available on Groq (key accepted); Groq documents native tool "
                "calling for it.",
            )
        return result(
            True,
            True,
            True,
            None,
            f"Model '{self._model}' is available on Groq (key accepted); tool calling is unverified for it.",
        )


# ---------------------------------------------------------------------- wire format
def _wire_messages(messages: Sequence[ChatMessage]) -> list[dict[str, Any]]:
    """ChatMessages in Groq's (OpenAI) shape, every tool result paired with its tool call id."""
    wire: list[dict[str, Any]] = []
    pending: list[tuple[str, str]] = []  # (id, name) of the last assistant turn's unanswered calls
    for index, m in enumerate(messages):
        item: dict[str, Any]
        if m.role == "tool":
            item = {"role": "tool", "tool_call_id": _answered_call(m, pending), "content": m.content}
            if m.tool_name:
                item["name"] = m.tool_name
        elif m.role == "assistant" and m.tool_calls:
            pending = []
            calls = []
            for position, call in enumerate(m.tool_calls):
                call_id = call.call_id or f"call_{index}_{position}"
                pending.append((call_id, call.name))
                calls.append(
                    {
                        "id": call_id,
                        "type": "function",
                        "function": {"name": call.name, "arguments": json.dumps(call.arguments)},
                    }
                )
            item = {"role": "assistant", "tool_calls": calls}
            if m.content:
                item["content"] = m.content
        else:
            item = {"role": m.role, "content": m.content}
        if m.role == "assistant" and m.reasoning and m.provider in (None, PROVIDER):
            item["reasoning"] = m.reasoning  # GPT-OSS: its own reasoning goes back with its tool calls
        wire.append(item)
    return wire


def _answered_call(m: ChatMessage, pending: list[tuple[str, str]]) -> str:
    if m.tool_call_id:
        pending[:] = [p for p in pending if p[0] != m.tool_call_id]
        return m.tool_call_id
    for position, (_, name) in enumerate(pending):  # no id recorded: pair by tool name, in order
        if name == m.tool_name:
            return pending.pop(position)[0]
    if pending:
        return pending.pop(0)[0]
    raise LLMResponseError(
        "A tool result does not answer any tool call; the conversation cannot be sent to Groq."
    )


def _parse_tool_call(raw: Any) -> ToolCall:
    if not isinstance(raw, dict) or not isinstance(raw.get("function"), dict):
        raise LLMResponseError("Groq returned a malformed tool call.")
    function = raw["function"]
    name = function.get("name")
    if not isinstance(name, str) or not name:
        raise LLMResponseError("Groq returned a tool call without a function name.")
    arguments = function.get("arguments") or {}
    if isinstance(arguments, str):  # the OpenAI format: a JSON string
        try:
            arguments = json.loads(arguments) if arguments.strip() else {}
        except json.JSONDecodeError:
            raise LLMResponseError(f"Groq sent tool arguments that are not JSON for '{name}'.") from None
    if not isinstance(arguments, dict):
        raise LLMResponseError(f"Groq sent tool arguments for '{name}' that are not an object.")
    call_id = raw.get("id")
    return ToolCall(name=name, arguments=arguments, call_id=str(call_id) if call_id else None)


def _generation_shape(value: Any) -> tuple[str, int]:
    """What Groq's rejected output looked like, for diagnosis: (shape, length). Never its text.

    ``tool_call``: the model called a tool where an answer was required; ``invalid_json``: it
    started JSON but did not finish it (often cut off); ``json``: valid JSON that did not match
    the schema; ``text``: prose; ``empty``: nothing.
    """
    if not isinstance(value, str) or not value.strip():
        return "empty", 0
    stripped = value.strip()
    try:
        parsed = json.loads(stripped)
    except json.JSONDecodeError:
        return ("invalid_json" if stripped[:1] in "{[" else "text"), len(value)
    if (
        isinstance(parsed, dict)
        and isinstance(parsed.get("name"), str)
        and ("arguments" in parsed or "parameters" in parsed)
    ):
        return "tool_call", len(value)
    return "json", len(value)


def _retry_after(exc: urllib.error.HTTPError) -> float | None:
    headers = exc.headers
    raw = headers.get("retry-after") if headers is not None else None
    try:
        return max(0.0, float(raw)) if raw is not None else None
    except ValueError:
        return None


def _count(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None
