"""Centralised error handling: every failure becomes ``{"error": {code, message, details}}``.

Codes are stable and documented (docs/API.md). Messages come from AEGIS exceptions,
which are written to be operator-safe, or are fixed strings. No SQL, file path, stack
trace or request input is ever echoed. Unexpected errors are logged server-side with
the request ID, and the client receives a generic message plus that ID.
"""
from __future__ import annotations

import logging
import math
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from aegis.core.exceptions import (
    AegisError,
    AmbiguousEvidenceIdError,
    ConcurrentUpdateError,
    ConflictingRecordError,
    DatabaseSchemaError,
    DatabaseUnavailableError,
    DataIntegrityError,
    DuplicateRecordError,
    EvidenceNotFoundError,
    InvalidFrameError,
    InvalidInputError,
    InvalidStateTransitionError,
    InvalidTelemetryError,
    InvestigationInterruptedError,
    InvestigationNotFoundError,
    LLMResponseError,
    LLMTemporarilyUnavailableError,
    LLMUnavailableError,
    MissionNotFoundError,
    MissionNotReadyError,
    ProtectedRecordError,
    RecordNotFoundError,
    SessionScopedEvidenceError,
)

log = logging.getLogger(__name__)

REQUEST_ID_HEADER = "X-Request-ID"


class ApiError(Exception):
    """An HTTP-level failure raised by the API itself (e.g. a frame lookup that found nothing)."""

    def __init__(self, status: int, code: str, message: str, details: Any = None) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.details = status, code, message, details


# Most specific first: the first matching class wins.
AEGIS_ERRORS: tuple[tuple[type[AegisError], int, str], ...] = (
    (MissionNotFoundError, 404, "MISSION_NOT_FOUND"),
    (InvestigationNotFoundError, 404, "INVESTIGATION_NOT_FOUND"),
    (EvidenceNotFoundError, 404, "EVIDENCE_NOT_FOUND"),
    (RecordNotFoundError, 404, "RECORD_NOT_FOUND"),
    (SessionScopedEvidenceError, 404, "SESSION_SCOPED_EVIDENCE"),
    (AmbiguousEvidenceIdError, 409, "AMBIGUOUS_EVIDENCE_ID"),
    (MissionNotReadyError, 409, "MISSION_NOT_READY"),
    (InvalidStateTransitionError, 409, "INVALID_STATE_TRANSITION"),
    (InvalidFrameError, 409, "INVALID_FRAME"),
    (ConflictingRecordError, 409, "CONFLICTING_RECORD"),
    (DuplicateRecordError, 409, "DUPLICATE_RECORD"),
    (ConcurrentUpdateError, 409, "CONCURRENT_UPDATE"),
    (ProtectedRecordError, 409, "PROTECTED_RECORD"),
    (InvalidTelemetryError, 422, "INVALID_TELEMETRY"),
    (InvalidInputError, 422, "INVALID_INPUT"),
    (LLMUnavailableError, 503, "LLM_UNAVAILABLE"),
    (LLMResponseError, 502, "LLM_BAD_RESPONSE"),
    (DatabaseUnavailableError, 503, "DATABASE_UNAVAILABLE"),
    (DatabaseSchemaError, 503, "DATABASE_UNAVAILABLE"),
    (DataIntegrityError, 500, "DATA_INTEGRITY_ERROR"),
)


def error_body(code: str, message: str, details: Any = None) -> dict[str, Any]:
    return {"error": {"code": code, "message": message, "details": details}}


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _respond(request: Request, status: int, code: str, message: str, details: Any = None,
             retry_after: float | None = None) -> JSONResponse:
    response = JSONResponse(error_body(code, message, details), status_code=status)
    if rid := _request_id(request):
        response.headers[REQUEST_ID_HEADER] = rid
    if status in (429, 503):
        # The provider's own wait when it gave one (bounded), else a short default.
        wait = 5 if retry_after is None else min(900, max(1, math.ceil(retry_after)))
        response.headers["Retry-After"] = str(wait)
    return response


def _field_errors(errors: list[Any]) -> list[dict[str, str]]:
    """Field location and message only: the rejected input is never echoed back."""
    return [{"field": ".".join(str(p) for p in e.get("loc", ())) or "request",
             "message": str(e.get("msg", ""))} for e in errors]


def classify(exc: AegisError) -> tuple[int, str]:
    for kind, status, code in AEGIS_ERRORS:
        if isinstance(exc, kind):
            return status, code
    return 400, "REQUEST_REJECTED"


async def _api_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, ApiError)
    return _respond(request, exc.status, exc.code, exc.message, exc.details)


async def _aegis_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, AegisError)
    status, code = classify(exc)
    if status >= 500:
        log.error("request failed", extra={"code": code, "request_id": _request_id(request),
                                           "error_type": type(exc).__name__})
        # LLM messages are operator-safe (endpoint, model, timeout; never the API key or the prompt).
        message = (str(exc) if code in {"DATA_INTEGRITY_ERROR", "LLM_UNAVAILABLE", "LLM_BAD_RESPONSE"}
                   else "The database is unavailable or busy. Try again shortly.")
        if getattr(request.state, "user", None):
            message = "The requested service is unavailable."
        retry_after = exc.retry_after if isinstance(exc, LLMTemporarilyUnavailableError) else None
        details = None
        if isinstance(exc, InvestigationInterruptedError):
            # The investigation so far (stored evidence, tool trace; no interpretation) is returned,
            # and kept for resumption without re-running tools when ``resumable``.
            details = {"investigation_id": exc.investigation_id, "resumable": exc.resumable,
                       "partial_response": exc.partial}
            if getattr(request.state, "user", None):
                details["stored"] = getattr(request.state, "stored", False)
                details["session_only"] = getattr(request.state, "session_only", False)
                if details["session_only"]:
                    message = "Interrupted. Recovery is session-only and will be lost on restart."
                elif not details["stored"]:
                    message = "The investigation was interrupted and could not be saved."
        return _respond(request, status, code, message, details, retry_after)
    if isinstance(exc, AmbiguousEvidenceIdError) and getattr(request.state, "user", None):
        return _respond(request, 404, "NOT_FOUND", "Record not found.")
    if isinstance(exc, AmbiguousEvidenceIdError):          # list every reading; the client chooses
        candidates = [{"kind": kind, "mission_id": mission} for kind, mission in exc.candidates]
        return _respond(request, status, code, str(exc), {"candidates": candidates})
    return _respond(request, status, code, str(exc))


async def _request_validation(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    return _respond(request, 422, "VALIDATION_ERROR", "The request is invalid.",
                    _field_errors(list(exc.errors())))


async def _domain_validation(request: Request, exc: Exception) -> JSONResponse:
    """A domain model rejected the values (e.g. a lifecycle change producing an invalid mission)."""
    assert isinstance(exc, ValidationError)
    return _respond(request, 422, "VALIDATION_ERROR", "The request violates a domain rule.",
                    _field_errors(list(exc.errors())))


async def _http_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    if exc.status_code == 404:
        return _respond(request, 404, "NOT_FOUND", "The requested resource does not exist.")
    if exc.status_code == 405:
        return _respond(request, 405, "METHOD_NOT_ALLOWED", "This method is not allowed on this resource.")
    return _respond(request, exc.status_code, f"HTTP_{exc.status_code}",
                    "The request could not be processed.")


async def unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    log.error("unexpected error", extra={"request_id": _request_id(request),
                                         "error_type": type(exc).__name__})
    return _respond(request, 500, "INTERNAL_ERROR", "An unexpected error occurred.",
                    {"request_id": _request_id(request)})


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ApiError, _api_error)
    app.add_exception_handler(AegisError, _aegis_error)
    app.add_exception_handler(RequestValidationError, _request_validation)
    app.add_exception_handler(ValidationError, _domain_validation)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(Exception, unexpected_error)
