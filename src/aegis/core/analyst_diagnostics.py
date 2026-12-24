"""Scoped Analyst diagnostics. Only pass fixed labels, generated IDs and counters."""

from __future__ import annotations

import logging
import time
from asyncio import CancelledError
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from aegis.core.exceptions import LLMStructuredOutputError, LLMTemporarilyUnavailableError, LLMTimeoutError

log = logging.getLogger(__name__)
_fields: ContextVar[dict[str, Any] | None] = ContextVar("analyst_fields", default=None)


@contextmanager
def fields(**values: Any) -> Iterator[None]:
    token = _fields.set({**(_fields.get() or {}), **values})
    try:
        yield
    finally:
        _fields.reset(token)


def event(name: str, **values: Any) -> None:
    log.info("analyst lifecycle", extra={**(_fields.get() or {}), "event": name, **values})


@contextmanager
def operation(kind: str, **values: Any) -> Iterator[dict[str, Any]]:
    """Report failures without exception messages or tracebacks containing provider data."""
    started = time.monotonic()
    outcome: dict[str, Any] = {}
    with fields(**values):
        event(f"{kind}_started")
        try:
            yield outcome
        except CancelledError:
            event(f"{kind}_cancelled", duration_ms=int((time.monotonic() - started) * 1000))
            raise
        except Exception as exc:
            if kind != "investigation" and isinstance(exc, LLMTimeoutError | TimeoutError):
                phase = (
                    exc.phase if isinstance(exc, LLMTimeoutError) else "tool" if kind == "tool" else "unknown"
                )
                event("timeout", source=kind, phase=phase)
            if isinstance(exc, LLMStructuredOutputError):
                event("invalid_structured_output", source=kind)
            if (
                kind in ("model", "provider")
                and isinstance(exc, LLMTemporarilyUnavailableError)
                and exc.rate_limited
            ):
                outcome["rate_limit_hint"] = True
            event(
                f"{kind}_failed",
                error_type=type(exc).__name__,
                duration_ms=int((time.monotonic() - started) * 1000),
                **outcome,
            )
            raise
        else:
            result = "failed" if outcome.pop("failed", False) else "completed"
            event(f"{kind}_{result}", duration_ms=int((time.monotonic() - started) * 1000), **outcome)
