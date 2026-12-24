"""Automatic provider fallback behind the ``ChatModel`` port (default: Groq, then Gemini).

Each ``chat`` call goes to the first provider in priority order that has a key and is not
cooling down. If that provider is rate limited, out of quota, overloaded, down or too slow
(``LLMTemporarilyUnavailableError``), it is put on a cooldown and the SAME request goes to the
next provider. The agent keeps the whole investigation (messages, completed tool results,
evidence, remaining tool budget), so a switch in the middle of an investigation repeats no tool:
the next provider simply continues from the same history. Each adapter converts the shared
history to its own protocol and sends provider-specific metadata (Groq reasoning, Gemini thought
signatures) only back to the provider that produced it.

Never a fallback: a rejected or missing key, a missing model (``LLMUnavailableError``), or a
reply the model got wrong (``LLMResponseError``). Those are configuration or model problems that
another provider would only hide. Nothing waits on a long Retry-After: the router switches, and
if no provider is usable it fails at once with the time to wait.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from aegis.core.analyst_diagnostics import event, operation
from aegis.core.exceptions import LLMTemporarilyUnavailableError, LLMTimeoutError, LLMUnavailableError
from aegis.core.investigation_budget import transport_retry
from aegis.domain.llm import ChatMessage, ChatReply, ModelStatus

log = logging.getLogger(__name__)

DEFAULT_COOLDOWN_SECONDS = 60.0  # when the provider gives no Retry-After
MIN_COOLDOWN_SECONDS = 5.0
MAX_COOLDOWN_SECONDS = 15 * 60.0


class ChatModel(Protocol):
    """Structural copy of ``aegis.application.analyst.llm.ChatModel`` (infrastructure may not
    import the application layer); every adapter satisfies both."""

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


@dataclass(frozen=True)
class Provider:
    key: str  # "groq", "gemini"
    label: str  # "Groq", "Gemini"
    model: ChatModel
    configured: bool  # its API key is set
    key_env: str  # the variable that holds the key, for messages (never the key)


@dataclass
class ProviderHealth:
    """Cooldowns per provider, shared by every router in the process (thread-safe)."""

    clock: Callable[[], float] = time.monotonic
    _until: dict[str, float] = field(default_factory=dict)
    _reason: dict[str, str] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def remaining(self, key: str) -> float:
        with self._lock:
            return max(0.0, self._until.get(key, 0.0) - self.clock())

    def reason(self, key: str) -> str | None:
        with self._lock:
            return self._reason.get(key) if self._until.get(key, 0.0) > self.clock() else None

    def cool(self, key: str, seconds: float, reason: str) -> None:
        with self._lock:
            self._until[key] = self.clock() + seconds
            self._reason[key] = reason

    def recover(self, key: str) -> None:
        with self._lock:
            self._until.pop(key, None)
            self._reason.pop(key, None)


SHARED_HEALTH = ProviderHealth()


class FallbackChatModel:
    """A ``ChatModel`` over providers in priority order with automatic, bounded fallback."""

    def __init__(self, providers: Sequence[Provider], *, health: ProviderHealth | None = None) -> None:
        if not providers:
            raise ValueError("at least one provider is required")
        self._providers = tuple(providers)
        self._health = health if health is not None else SHARED_HEALTH
        self._last: Provider | None = None

    # ------------------------------------------------------------------ port
    @property
    def name(self) -> str:
        """The model of the provider that answered last (else the one that would be tried first)."""
        return (self._last or self._first_usable() or self._providers[0]).model.name

    @property
    def providers(self) -> tuple[Provider, ...]:
        return self._providers

    @property
    def fallback_model(self) -> ChatModel | None:
        """The first configured provider after the primary, for callers that want to address it
        directly (it is not cooled or tracked when used that way)."""
        return next((p.model for p in self._providers[1:] if p.configured), None)

    def chat(
        self,
        messages: Sequence[ChatMessage],
        tools: Sequence[dict[str, Any]] = (),
        response_format: dict[str, Any] | None = None,
        max_tokens: int | None = None,
    ) -> ChatReply:
        problems: list[str] = []
        switched: list[str] = []  # why earlier providers were passed over, for the notice
        failed_now = False  # a provider failed during THIS request (always worth a notice)
        for provider in self._providers:
            if not provider.configured:
                problems.append(f"{provider.label}: not configured ({provider.key_env} is not set)")
                continue
            wait = self._health.remaining(provider.key)
            if wait > 0:
                problems.append(
                    f"{provider.label}: {self._health.reason(provider.key)} (retry in {wait:.0f} s)"
                )
                switched.append(f"{provider.label} is cooling down ({wait:.0f} s left)")
                continue
            try:
                if failed_now:
                    transport_retry()
                    event("retry", stage="provider_fallback", provider=provider.key)
                with operation("provider", provider=provider.key):
                    reply = provider.model.chat(messages, tools, response_format, max_tokens)
            except LLMTemporarilyUnavailableError as exc:
                cooldown = _cooldown(exc.retry_after)
                why = (
                    "rate limit reached"
                    if exc.rate_limited
                    else "did not answer in time"
                    if isinstance(exc, LLMTimeoutError)
                    else "temporarily unavailable"
                )
                self._health.cool(provider.key, cooldown, why)
                log.warning(
                    "llm provider unavailable; trying the next one",
                    extra={"provider": provider.key, "reason": why, "cooldown_seconds": round(cooldown)},
                )
                problems.append(f"{provider.label}: {exc}")
                switched.append(f"{provider.label} {why}")
                failed_now = True
                continue
            # A rejected key, a missing model or a bad reply propagates: never hidden by a switch.
            self._health.recover(provider.key)
            # One notice per switch: not again on every later round that stays on the fallback.
            changed = failed_now or (self._last is not None and self._last is not provider)
            first_answer = self._last is None
            self._last = provider
            notice = None
            if switched and (changed or first_answer):
                text = f"{'; '.join(switched)}. Continuing investigation with {provider.label}."
                notice = text[0].upper() + text[1:]
            return reply.model_copy(update={"provider": provider.key, "notice": notice})
        # The aggregate retry hint may reflect a timeout cooldown, even without a quota error.
        event("providers_exhausted")
        raise self._exhausted(problems)

    def status(self) -> ModelStatus:
        """The active provider's status, with the next provider as ``fallback``. Never raises."""
        statuses = [(p, self._status_of(p)) for p in self._providers]
        usable = [(p, s) for p, s in statuses if s.ready and self._health.remaining(p.key) == 0]
        active, active_status = usable[0] if usable else statuses[0]
        others = [s for p, s in statuses if p is not active]
        notice = None
        if active is not self._providers[0]:
            first = self._providers[0]
            wait = self._health.remaining(first.key)
            why = (
                f"is cooling down after: {self._health.reason(first.key)} ({wait:.0f} s left)"
                if wait
                else "is not available"
            )
            notice = f"{first.label} {why}; {active.label} is active."
        elif not usable:
            notice = "No provider is ready."
        return active_status.model_copy(update={"fallback": others[0] if others else None, "notice": notice})

    # ------------------------------------------------------------------ helpers
    def _first_usable(self) -> Provider | None:
        return next((p for p in self._providers if p.configured and self._health.remaining(p.key) == 0), None)

    def _status_of(self, provider: Provider) -> ModelStatus:
        try:
            return provider.model.status()
        except Exception as exc:  # status must never take the page down
            log.warning(
                "llm status probe failed", extra={"provider": provider.key, "error_type": type(exc).__name__}
            )
            return ModelStatus(
                provider=provider.key,
                model=provider.model.name,
                endpoint="",
                configured=provider.configured,
                reachable=False,
                model_available=False,
                supports_tools=None,
                detail=f"Status check failed ({type(exc).__name__}).",
            )

    def _exhausted(self, problems: list[str]) -> LLMUnavailableError:
        waits = [self._health.remaining(p.key) for p in self._providers if p.configured]
        waits = [w for w in waits if w > 0]
        hint = f"Try again in about {min(waits):.0f} s" if waits else "Check the provider keys and quotas"
        message = (
            "No cloud language model is available. "
            + "; ".join(problems)
            + f". {hint}, or select a local model with AEGIS_LLM_PROVIDER=ollama."
        )
        if waits:
            return LLMTemporarilyUnavailableError(message, retry_after=min(waits), rate_limited=True)
        return LLMUnavailableError(message)


def _cooldown(retry_after: float | None) -> float:
    seconds = DEFAULT_COOLDOWN_SECONDS if retry_after is None else retry_after
    return min(MAX_COOLDOWN_SECONDS, max(MIN_COOLDOWN_SECONDS, seconds))
