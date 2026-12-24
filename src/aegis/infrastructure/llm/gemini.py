"""Google Gemini adapter (``generateContent`` through the official ``google-genai`` SDK) with
native function calling.

* The nine AEGIS tools are sent as native ``FunctionDeclaration``s (their JSON schemas as
  ``parameters_json_schema``); the model's ``functionCall`` parts become ``ToolCall``s, and each
  tool result goes back as a ``functionResponse`` part with the call's ``id`` and ``name``. The
  results of one model turn's (parallel) calls go back together, in the order of the calls.
* Gemini 3 attaches a thought signature to the first function call of each step and requires it
  back in that exact part. It is kept on the ``ToolCall`` (base64) and returned. A call Gemini
  did not make (e.g. Groq's, after a provider switch mid-investigation) has none; Google's
  documented placeholder is sent instead. Groq's reasoning text is never sent to Gemini.
* The structured final answer uses ``response_json_schema`` with no tools, over the same
  plain-text evidence transcript as Groq (``transcript.final_answer_messages``).
* Automatic function calling and the SDK's own retries are off: AEGIS executes the tools, and
  a rate limit is reported at once so the fallback router can decide.

The API key is given to the SDK client only; it is never logged or put in a message.
Failures are explicit: ``LLMUnavailableError`` (no key, rejected key, missing model),
``LLMTemporarilyUnavailableError`` (rate limit, quota, outage, timeout, unreachable) or
``LLMResponseError`` (a reply AEGIS cannot use). Nothing is fabricated.
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import re
import time
import uuid
from collections.abc import Sequence
from typing import Any

from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import ValidationError

from aegis.core.exceptions import (
    LLMResponseError,
    LLMStructuredOutputError,
    LLMTemporarilyUnavailableError,
    LLMTimeoutError,
    LLMUnavailableError,
)
from aegis.core.investigation_budget import output_limit, provider_timeout
from aegis.domain.llm import ChatMessage, ChatReply, ModelStatus, ToolCall
from aegis.infrastructure.llm.transcript import final_answer_messages, take_call

log = logging.getLogger(__name__)

PROVIDER = "gemini"
DEFAULT_MODEL = "gemini-3.8-flash"
ENDPOINT = "https://generativelanguage.googleapis.com"
STATUS_TIMEOUT_SECONDS = 5
# Gemini 3 thinks before it answers; thinking tokens count against max_output_tokens. "low" keeps
# tool rounds short ("minimal" is refused by gemini-3.8-flash), and the headroom is added on top
# of the caller's limit so a 256-token tool round is not used up by thinking alone.
THINKING_LEVEL = types.ThinkingLevel.LOW
THINKING_HEADROOM_TOKENS = 512
# Google's documented placeholder for a function call that Gemini did not generate.
SKIP_SIGNATURE = b"skip_thought_signature_validator"
# Families for which Google documents native function calling.
FUNCTION_CALLING_FAMILIES = ("gemini-2.5", "gemini-3", "gemini-4")
# Families that still accept sampling parameters (Gemini 3 and later deprecated temperature).
SAMPLING_FAMILIES = ("gemini-1", "gemini-2")
MISSING_KEY = "GEMINI_API_KEY is not set: the Gemini provider needs an API key."
_AUTH_REASONS = {"API_KEY_INVALID", "API_KEY_EXPIRED", "API_KEY_SERVICE_BLOCKED"}
_TRANSPORT_MODULES = ("httpx", "httpx2", "httpcore", "httpcore2", "aiohttp", "requests", "urllib3", "google")


class _Refused(LLMUnavailableError):
    """Gemini answered with an error status (the endpoint itself was reachable)."""


class _RefusedForNow(_Refused, LLMTemporarilyUnavailableError):
    """Gemini answered 429 (rate limit or quota) or 5xx: worth retrying later or elsewhere."""


class GeminiChatModel:
    def __init__(
        self,
        api_key: str | None,
        model: str = DEFAULT_MODEL,
        *,
        timeout_seconds: float = 90,
        max_tokens: int = 1200,
        temperature: float = 0.2,
        client: Any = None,
    ) -> None:
        self._api_key = api_key or None
        self._model = model
        self._timeout = timeout_seconds
        self._max_tokens = max_tokens
        self._temperature = temperature
        self._client = client  # injected in tests; otherwise created on first use

    def __repr__(self) -> str:  # never the key
        return f"GeminiChatModel(model={self._model!r})"

    @property
    def name(self) -> str:
        return self._model

    @property
    def endpoint(self) -> str:
        return ENDPOINT

    @property
    def configured(self) -> bool:
        """An API key is set (says nothing about whether Google accepts it)."""
        return self._api_key is not None

    @property
    def _family(self) -> str:
        return self._model.removeprefix("models/")

    def _sdk(self) -> Any:
        if not self._api_key:
            raise LLMUnavailableError(MISSING_KEY)
        if self._client is None:
            self._client = genai.Client(
                api_key=self._api_key,
                vertexai=False,
                http_options=types.HttpOptions(
                    timeout=int(self._timeout * 1000),
                    retry_options=types.HttpRetryOptions(attempts=1),  # no hidden waits or retries
                ),
            )
        return self._client

    # ------------------------------------------------------------------ chat
    def chat(
        self,
        messages: Sequence[ChatMessage],
        tools: Sequence[dict[str, Any]] = (),
        response_format: dict[str, Any] | None = None,
        max_tokens: int | None = None,
    ) -> ChatReply:
        client = self._sdk()
        finalizing = response_format is not None
        system, contents = to_contents(final_answer_messages(messages) if finalizing else messages)
        limit = min(max_tokens, self._max_tokens) if max_tokens else self._max_tokens
        thinking = self._family.startswith(("gemini-3", "gemini-4"))
        config: dict[str, Any] = {
            "max_output_tokens": output_limit(limit + (THINKING_HEADROOM_TOKENS if thinking else 0)),
            "automatic_function_calling": types.AutomaticFunctionCallingConfig(disable=True),
        }
        timeout = provider_timeout(self._timeout)
        if timeout < self._timeout:
            config["http_options"] = types.HttpOptions(timeout=max(1, int(timeout * 1000)))
        if system:
            config["system_instruction"] = system
        if self._family.startswith(SAMPLING_FAMILIES):
            config["temperature"] = self._temperature
        if thinking:
            config["thinking_config"] = types.ThinkingConfig(thinking_level=THINKING_LEVEL)
        if response_format is not None:
            # The final answer: JSON for the agent's schema, no tools (the evidence is in the text).
            config["response_mime_type"] = "application/json"
            config["response_json_schema"] = response_format
        elif tools:
            config["tools"] = [types.Tool(function_declarations=[declaration(t) for t in tools])]
            config["tool_config"] = types.ToolConfig(
                function_calling_config=types.FunctionCallingConfig(mode=types.FunctionCallingConfigMode.AUTO)
            )
        started = time.perf_counter()
        response = self._call(
            lambda: client.models.generate_content(
                model=self._model, contents=contents, config=types.GenerateContentConfig(**config)
            ),
            structured=finalizing,
            timeout=timeout,
        )
        return self._reply(response, time.perf_counter() - started)

    def _call(self, request: Any, *, structured: bool, timeout: float) -> Any:
        """Run one SDK request, mapping every failure to an AEGIS LLM error."""
        try:
            return request()
        except genai_errors.APIError as exc:
            raise self._api_error(exc, structured=structured) from None
        except ValidationError:
            raise LLMResponseError(
                "Gemini returned a reply that does not match its documented shape."
            ) from None
        except Exception as exc:  # the SDK's HTTP clients (httpx / httpx2) raise their own types
            if not _is_transport_error(exc):
                raise
            if isinstance(exc, TimeoutError) or "timeout" in type(exc).__name__.lower():
                phase = {
                    "ConnectTimeout": "provider_connection",
                    "ReadTimeout": "provider_response",
                    "GenerationTimeout": "model_generation",
                }.get(type(exc).__name__, "provider_transport")
                raise LLMTimeoutError(
                    f"The Gemini model '{self._model}' did not answer within {timeout:.0f} s "
                    "(AEGIS_LLM_TIMEOUT_SECONDS).",
                    phase=phase,
                ) from None
            raise LLMTemporarilyUnavailableError(f"Gemini is not reachable ({type(exc).__name__}).") from None

    def _reply(self, response: Any, elapsed: float) -> ChatReply:
        if not isinstance(response, types.GenerateContentResponse):
            raise LLMResponseError("Gemini returned an unexpected reply.")
        candidates = response.candidates or []
        if not candidates:
            feedback = response.prompt_feedback
            blocked = feedback.block_reason if feedback is not None else None
            reason = f" (blocked: {_enum_name(blocked)})" if blocked else ""
            raise LLMResponseError(f"Gemini returned no answer{reason}.")
        candidate = candidates[0]
        finish = _enum_name(candidate.finish_reason)
        if finish in ("MALFORMED_FUNCTION_CALL", "UNEXPECTED_TOOL_CALL", "MISSING_THOUGHT_SIGNATURE"):
            raise LLMResponseError(f"Gemini could not produce a valid function call ({finish}).")
        parts = candidate.content.parts if candidate.content and candidate.content.parts else []
        texts: list[str] = []
        calls: list[ToolCall] = []
        for part in parts:
            if part.function_call is not None:
                calls.append(_parse_call(part))
            elif part.text and not part.thought:  # thought summaries are never used
                texts.append(part.text)
        if not texts and not calls and finish not in (None, "STOP", "MAX_TOKENS"):
            raise LLMResponseError(f"Gemini stopped without an answer ({finish}).")
        usage = response.usage_metadata
        prompt_tokens = usage.prompt_token_count if usage else None
        answer_tokens = usage.candidates_token_count if usage else None
        thought_tokens = usage.thoughts_token_count if usage else None
        output_tokens = (
            (answer_tokens or 0) + (thought_tokens or 0)
            if answer_tokens is not None or thought_tokens is not None
            else None
        )
        log.info(
            "llm chat",
            extra={
                "provider": PROVIDER,
                "model": self._model,
                "seconds": round(elapsed, 2),
                "tool_calls": len(calls),
                "prompt_tokens": prompt_tokens,
                "output_tokens": output_tokens,
                "reasoning_tokens": thought_tokens,
            },
        )
        done = {"STOP": "stop", "MAX_TOKENS": "length"}.get(finish or "", finish.lower() if finish else None)
        return ChatReply(
            message=ChatMessage(
                role="assistant", content="".join(texts), tool_calls=tuple(calls), provider=PROVIDER
            ),
            model=str(response.model_version or self._model),
            done_reason=done,
            prompt_tokens=prompt_tokens,
            output_tokens=output_tokens,
            duration_seconds=elapsed,
            provider=PROVIDER,
        )

    def _api_error(
        self, exc: genai_errors.APIError, *, structured: bool = False
    ) -> LLMUnavailableError | LLMResponseError:
        code = int(exc.code or 0)
        status = str(exc.status or "")
        detail = self._redact(str(exc.message or status or "no detail"))[:300]
        reason = _error_reason(exc.details)
        if (
            code in (401, 403)
            or reason in _AUTH_REASONS
            or status in ("UNAUTHENTICATED", "PERMISSION_DENIED")
        ):
            return _Refused(f"Gemini rejected the API key (HTTP {code}): check GEMINI_API_KEY. {detail}")
        if code == 404:
            return _Refused(
                f"The model '{self._model}' is not available on Gemini ({detail}). Check AEGIS_GEMINI_MODEL."
            )
        if code == 429:
            wait = _retry_delay(exc.details)
            after = f" Retry after {wait:.0f} s." if wait is not None else ""
            return _RefusedForNow(
                f"Gemini rate limit or quota reached for '{self._model}' (HTTP 429): {detail}.{after}",
                retry_after=wait,
                rate_limited=True,
            )
        if code == 408 or code >= 500:
            return _RefusedForNow(f"Gemini is temporarily unavailable (HTTP {code}): {detail}")
        if status == "FAILED_PRECONDITION":  # e.g. the API is not available in this region / plan
            return _Refused(f"Gemini cannot serve this request (HTTP {code}, {status}): {detail}")
        if code in (400, 422) and structured:
            return LLMStructuredOutputError(
                f"Gemini could not produce the structured answer for '{self._model}' (HTTP {code}): {detail}",
                code=status or None,
            )
        if code in (400, 422):
            return LLMResponseError(
                f"Gemini rejected the request for '{self._model}' (HTTP {code}): {detail}"
            )
        return _Refused(f"Gemini returned HTTP {code}: {detail}")

    def _redact(self, text: str) -> str:
        return text.replace(self._api_key, "[redacted]") if self._api_key else text

    # ------------------------------------------------------------------ status
    def status(self) -> ModelStatus:
        """Key set? Gemini reachable and the key accepted? Model offered? Never raises."""

        def result(
            configured: bool, reachable: bool, available: bool, tools: bool | None, detail: str
        ) -> ModelStatus:
            return ModelStatus(
                provider=PROVIDER,
                model=self._model,
                endpoint=ENDPOINT,
                configured=configured,
                reachable=reachable,
                model_available=available,
                supports_tools=tools,
                detail=detail,
            )

        if not self._api_key:
            return result(False, False, False, False, MISSING_KEY)
        try:
            client = self._sdk()
            info = self._call(
                lambda: client.models.get(
                    model=self._model,
                    config=types.GetModelConfig(
                        http_options=types.HttpOptions(timeout=STATUS_TIMEOUT_SECONDS * 1000)
                    ),
                ),
                structured=False,
                timeout=STATUS_TIMEOUT_SECONDS,
            )
        except _Refused as exc:  # Gemini answered, but refused (bad key, missing model, quota)
            return result(True, True, False, False, str(exc))
        except (LLMUnavailableError, LLMResponseError) as exc:
            return result(True, False, False, False, str(exc))
        actions = list(getattr(info, "supported_actions", None) or [])
        if actions and "generateContent" not in actions:
            return result(
                True, True, False, False, f"Model '{self._model}' does not support generateContent."
            )
        if self._family.startswith(FUNCTION_CALLING_FAMILIES):
            return result(
                True,
                True,
                True,
                True,
                f"Model '{self._model}' is available on Gemini (key accepted); Google documents native "
                "function calling for it.",
            )
        return result(
            True,
            True,
            True,
            None,
            f"Model '{self._model}' is available on Gemini (key accepted); "
            "function calling is unverified for it.",
        )


# ---------------------------------------------------------------------- request conversion
def declaration(spec: dict[str, Any]) -> types.FunctionDeclaration:
    """An AEGIS tool spec (OpenAI-style ``{"type": "function", "function": {...}}``) as a native
    Gemini function declaration. The JSON schema is passed through unchanged."""
    function = spec["function"]
    return types.FunctionDeclaration(
        name=function["name"],
        description=function.get("description") or "",
        parameters_json_schema=function.get("parameters") or {"type": "object", "properties": {}},
    )


def to_contents(messages: Sequence[ChatMessage]) -> tuple[str, list[types.Content]]:
    """System instruction and Gemini contents for a conversation.

    Assistant messages become ``model`` turns (text, then function calls with their signatures).
    Each run of tool results becomes ONE ``user`` turn of ``functionResponse`` parts, ordered as
    the calls of the preceding model turn, each with that call's id and name. Reasoning from
    another provider is never included.
    """
    system: list[str] = []
    contents: list[types.Content] = []
    last_calls: tuple[ToolCall, ...] = ()
    index = 0
    while index < len(messages):
        m = messages[index]
        if m.role == "tool":
            run: list[ChatMessage] = []
            while index < len(messages) and messages[index].role == "tool":
                run.append(messages[index])
                index += 1
            contents.append(_responses(run, last_calls))
            last_calls = ()
            continue
        index += 1
        if m.role == "system":
            if m.content:
                system.append(m.content)
        elif m.role == "assistant":
            turn = _model_turn(m)
            if turn.parts:
                contents.append(turn)
            last_calls = m.tool_calls
        elif m.content:
            contents.append(types.Content(role="user", parts=[types.Part(text=m.content)]))
            last_calls = ()
    return "\n\n".join(system), contents


def _model_turn(m: ChatMessage) -> types.Content:
    parts: list[types.Part] = []
    if m.content:
        parts.append(types.Part(text=m.content))
    own = m.provider in (None, PROVIDER)
    for position, call in enumerate(m.tool_calls):
        signature = _decode_signature(call.signature) if own else None
        if signature is None and position == 0:
            signature = SKIP_SIGNATURE  # a call Gemini did not sign (another provider made it)
        parts.append(
            types.Part(
                function_call=types.FunctionCall(id=call.call_id, name=call.name, args=dict(call.arguments)),
                thought_signature=signature,
            )
        )
    return types.Content(role="model", parts=parts)


def _responses(run: list[ChatMessage], calls: tuple[ToolCall, ...]) -> types.Content:
    open_calls = list(calls)
    answered: dict[int, ChatMessage] = {}
    for result in run:
        call = take_call(result, open_calls)
        if call is None:
            raise LLMResponseError(
                "A tool result does not answer any function call; the conversation cannot be sent to Gemini."
            )
        answered[next(i for i, c in enumerate(calls) if c is call)] = result
    parts: list[types.Part] = []
    for position, call in enumerate(calls):  # the order of the calls, every call answered
        result_message = answered.get(position)
        response = (
            _response_object(result_message.content)
            if result_message is not None
            else {"error": "No result was returned for this call."}
        )
        parts.append(
            types.Part(
                function_response=types.FunctionResponse(id=call.call_id, name=call.name, response=response)
            )
        )
    return types.Content(role="user", parts=parts)


def _response_object(content: str) -> dict[str, Any]:
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError:
        return {"output": content}
    return parsed if isinstance(parsed, dict) else {"output": parsed}


# ---------------------------------------------------------------------- reply parsing
def _parse_call(part: types.Part) -> ToolCall:
    call = part.function_call
    if call is None or not call.name:
        raise LLMResponseError("Gemini returned a function call without a name.")
    arguments = call.args if call.args is not None else {}
    if not isinstance(arguments, dict):
        raise LLMResponseError(f"Gemini sent arguments for '{call.name}' that are not an object.")
    signature = base64.b64encode(part.thought_signature).decode("ascii") if part.thought_signature else None
    return ToolCall(
        name=call.name,
        arguments=dict(arguments),
        # Gemini may omit ids; one is assigned so the agent can pair the result with this call.
        call_id=call.id or f"gemini-{uuid.uuid4().hex[:16]}",
        signature=signature,
    )


def _decode_signature(value: str | None) -> bytes | None:
    if not value:
        return None
    try:
        return base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        return None


def _enum_name(value: Any) -> str | None:
    if value is None:
        return None
    name = getattr(value, "name", None) or getattr(value, "value", None) or value
    return str(name)


def _error_body(details: Any) -> dict[str, Any]:
    error = details.get("error") if isinstance(details, dict) else None
    return error if isinstance(error, dict) else {}


def _error_reason(details: Any) -> str | None:
    for item in _error_body(details).get("details") or ():
        if isinstance(item, dict) and isinstance(item.get("reason"), str):
            return str(item["reason"])
    return None


def _retry_delay(details: Any) -> float | None:
    """Seconds from a ``google.rpc.RetryInfo`` detail ("31s", "1.5s"), if Gemini sent one."""
    for item in _error_body(details).get("details") or ():
        if isinstance(item, dict) and str(item.get("@type", "")).endswith("RetryInfo"):
            match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)s\s*", str(item.get("retryDelay", "")))
            if match:
                return float(match.group(1))
    return None


def _is_transport_error(exc: Exception) -> bool:
    if isinstance(exc, OSError | TimeoutError | ConnectionError):
        return True
    return type(exc).__module__.split(".")[0] in _TRANSPORT_MODULES
