"""One admission ledger per investigation, shared by discovery, finalization and transport retries."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from threading import Lock
from typing import Any, NoReturn

from aegis.core.analyst_diagnostics import event


@dataclass(frozen=True)
class Limits:
    rounds: int = 4
    models: int = 8
    tools: int = 8  # requested by the model
    prior: int = 60
    retries: int = 3  # corrective drafts, simpler recovery and finalizer
    transport_retries: int = 8
    input_tokens: int = 8 * 16384
    output_tokens: int = 4 * (256 + 512) + 4 * (1200 + 512)
    final_input: int = 16384
    final_output: int = 1200
    timeout: float = 90
    elapsed: float = 900
    verification_seconds: float = 2


class Exhausted(Exception):
    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


class Budget:
    def __init__(self, limits: Limits, clock: Callable[[], float] = time.monotonic) -> None:
        self.limits = limits
        self.clock = clock
        self.start = clock()
        self.lock = Lock()
        self.used = dict.fromkeys(
            (
                "rounds",
                "models",
                "tools",
                "prior",
                "summary",
                "retries",
                "transport_retries",
                "input_tokens",
                "output_tokens",
            ),
            0,
        )
        self.unknown = {"input_tokens": 0, "output_tokens": 0}
        self.stops: list[str] = []
        self.active = False

    def note(self, reason: str) -> None:
        with self.lock:
            if reason not in self.stops:
                self.stops.append(reason)

    def stop(self, reason: str) -> NoReturn:
        # Called under the admission lock.
        if reason not in self.stops:
            self.stops.append(reason)
            event("budget_exhausted", reason=reason)
            if reason == "investigation_deadline":
                event("timeout", source="investigation", phase=reason)
        raise Exhausted(reason)

    def remaining(self) -> float:
        return self.limits.elapsed - (self.clock() - self.start)

    def _time(self, final: bool, verification: bool = False) -> float:
        left = self.remaining()
        if left <= 0:
            self.stop("investigation_deadline")
        if not verification:
            left -= self.limits.verification_seconds
            if not final:
                left -= self.limits.timeout
            if left <= 0:
                self.stop("verification_reserve" if final else "final_time_reserve")
        return left

    def check(self, *, final: bool = False, verification: bool = False) -> None:
        with self.lock:
            self._time(final, verification)

    def _charge(self, key: str, limit: int) -> None:
        if self.used[key] >= limit:
            self.stop(key)
        self.used[key] += 1

    def tool(self, kind: str) -> None:
        with self.lock:
            self._time(False)
            self._charge(kind, {"summary": 1, "tools": self.limits.tools, "prior": self.limits.prior}[kind])

    def model(self, *, final: bool, retry: bool = False) -> int:
        """Admit one logical invocation. Serialize unknown input usage until the reply arrives."""
        with self.lock:
            lim = self.limits
            self._time(final)
            if self.active:
                self.stop("model_in_flight")
            if self.used["models"] >= lim.models - int(not final):
                self.stop("models")
            if self.used["input_tokens"] >= lim.input_tokens - (0 if final else lim.final_input):
                self.stop("input_tokens")
            available = lim.output_tokens - self.used["output_tokens"] - (0 if final else lim.final_output)
            if available <= 0:
                self.stop("output_tokens")
            if not final:
                self._charge("rounds", lim.rounds)
            if retry:
                self._charge("retries", lim.retries)
            self.used["models"] += 1
            self.active = True
            return available

    def finish(self, input_tokens: int | None, output_tokens: int | None) -> None:
        with self.lock:
            for key, amount in (("input_tokens", input_tokens), ("output_tokens", output_tokens)):
                if amount is None or amount < 0:
                    self.unknown[key] += 1
                else:
                    self.used[key] += amount
            self.active = False

    def transport(self, final: bool, wait: float = 0) -> None:
        with self.lock:
            if wait >= self._time(final):
                self.stop("retry_wait")
            if not final and self.used["transport_retries"] >= self.limits.transport_retries - 1:
                self.stop("transport_retries")
            self._charge("transport_retries", self.limits.transport_retries)

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            warnings = [
                key
                for key in ("models", "tools", "input_tokens", "output_tokens")
                if self.used[key] >= 0.8 * getattr(self.limits, key)
            ]
            return {
                "limits": asdict(self.limits),
                "used": dict(self.used),
                "unknown_calls": dict(self.unknown),
                "stop_reasons": list(self.stops),
                "warnings": warnings,
                "elapsed_ms": int((self.clock() - self.start) * 1000),
            }


_current: ContextVar[tuple[Budget, bool, int] | None] = ContextVar("budget", default=None)


@contextmanager
def invocation(budget: Budget, final: bool, available: int) -> Iterator[None]:
    token = _current.set((budget, final, available))
    try:
        yield
    finally:
        _current.reset(token)


def provider_timeout(configured: float) -> float:
    context = _current.get()
    if context is None:
        return configured
    budget, final, _ = context
    with budget.lock:
        return min(configured, budget.limits.timeout, budget._time(final))


def output_limit(configured: int) -> int:
    context = _current.get()
    return min(context[2], configured) if context else configured


def transport_retry(wait: float = 0) -> None:
    context = _current.get()
    if context:
        context[0].transport(context[1], wait)
