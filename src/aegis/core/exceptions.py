"""Exception hierarchy shared by every AEGIS layer.

Callers can catch ``AegisError`` for "anything AEGIS refused to do" and the
subclasses for specific, user-explainable failures. Messages are safe to show
to an operator: they never contain secrets or stack traces.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any


class AegisError(Exception):
    """Base class for all expected AEGIS failures."""


class ConfigurationError(AegisError):
    """A setting is missing or has an invalid value."""


class InvalidObservationError(AegisError):
    """An observation was rejected before it reached memory or the rules."""


class InvalidFrameError(AegisError):
    """A video frame does not fit its mission (wrong mission, out of sequence, mission not running)."""


class InvalidStateTransitionError(AegisError):
    """A lifecycle change that the domain does not allow (e.g. COMPLETED -> PROCESSING)."""

    def __init__(self, entity: str, current: str, target: str) -> None:
        self.entity, self.current, self.target = entity, current, target
        super().__init__(f"{entity} cannot move from {current} to {target}.")


class InvalidTelemetryError(AegisError):
    """A telemetry record does not belong to the mission or drone it was submitted for."""


class InvalidInputError(AegisError):
    """Operator input was rejected (empty, too long, or otherwise invalid). Nothing was written."""


class RecordNotFoundError(AegisError):
    """A referenced record (e.g. a mission) does not exist."""


class MissionNotFoundError(RecordNotFoundError):
    """The mission ID does not exist."""

    def __init__(self, mission_id: str) -> None:
        self.mission_id = mission_id
        super().__init__(f"Mission {mission_id} does not exist.")


class EvidenceNotFoundError(RecordNotFoundError):
    """No stored evidence has this ID (or the ID is not a valid evidence ID)."""


class AmbiguousEvidenceIdError(AegisError):
    """An evidence ID names more than one stored record. It is never resolved by guessing.

    ``candidates`` lists every matching reading as (kind, mission ID or None).
    """

    def __init__(self, message: str, candidates: tuple[tuple[str, str | None], ...]) -> None:
        super().__init__(message)
        self.candidates = candidates


class SessionScopedEvidenceError(AegisError):
    """The ID names a dashboard-session record (OBS-n, INC-n), which is never persisted evidence."""


class MissionNotReadyError(AegisError):
    """The mission cannot be analysed yet (still running, or telemetry not correlated).

    Nothing was written.
    """


class LLMUnavailableError(AegisError):
    """The configured language model cannot be used: not configured, unreachable, timed out,
    or the model is missing. Nothing was generated; AEGIS never substitutes a fake answer."""


class LLMTemporarilyUnavailableError(LLMUnavailableError):
    """The provider is rate limited, out of quota, overloaded, down or slow: the same request may
    succeed later or on another provider. Never raised for a rejected key, a missing model or a
    malformed reply. ``retry_after`` is the provider's suggested wait in seconds, if it gave one."""

    def __init__(self, message: str, *, retry_after: float | None = None, rate_limited: bool = False) -> None:
        super().__init__(message)
        self.retry_after = retry_after
        self.rate_limited = rate_limited  # True: a rate limit or quota (HTTP 429/413); False: an outage


class LLMTimeoutError(LLMTemporarilyUnavailableError):
    """The model did not answer within ``AEGIS_LLM_TIMEOUT_SECONDS``. Temporary, never a
    configuration problem: the endpoint and model were found, the reply was too slow. Kept as
    its own type so callers can say so instead of reporting a missing model or a rejected key."""

    def __init__(self, message: str, *, phase: str = "provider_transport", **kwargs: Any) -> None:
        super().__init__(message, **kwargs)
        self.phase = phase


class InvestigationInterruptedError(LLMTemporarilyUnavailableError):
    """No language model was available part-way through an investigation that had already
    retrieved evidence. The work is not discarded: ``partial`` is the investigation so far (tool
    trace and retrieved stored evidence, no interpretation), and when ``resumable`` the agent kept
    it under ``investigation_id`` so the final answer can be written later WITHOUT re-running any
    tool. Still a ``LLMTemporarilyUnavailableError``: callers that only know that type see the same
    failure as before (HTTP 503)."""

    def __init__(
        self,
        message: str,
        *,
        investigation_id: str,
        resumable: bool,
        partial: dict[str, Any] | None = None,
        retry_after: float | None = None,
        rate_limited: bool = False,
    ) -> None:
        super().__init__(message, retry_after=retry_after, rate_limited=rate_limited)
        self.investigation_id = investigation_id
        self.resumable = resumable
        self.partial = partial


class InvestigationNotFoundError(AegisError):
    """No saved investigation has this ID for this mission (never saved, expired, already
    resumed, or the process restarted). Ask the question again."""


class StoredInvestigationNotFoundError(InvestigationNotFoundError):
    """No stored (answered) investigation has this ID. Same HTTP mapping (404
    ``INVESTIGATION_NOT_FOUND``) as an investigation that is no longer kept for resumption."""


class LLMResponseError(AegisError):
    """The language model answered, but not in a form AEGIS can use (invalid JSON, wrong shape)."""


class LLMStructuredOutputError(LLMResponseError):
    """The provider could not produce the requested structured (JSON-schema) output, e.g. Groq's
    HTTP 400 ``json_validate_failed``. Raised only for requests that asked for a response format.
    ``code`` is the provider's error code; the model's raw failed output is never kept."""

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


class DuplicateRecordError(AegisError):
    """A record with this identity is already stored. Nothing was written."""


class ConflictingRecordError(DuplicateRecordError):
    """A replayed record has the same identity as a stored one but different content.

    The stored record is kept unchanged; AEGIS never silently overwrites evidence.
    """


class ConcurrentUpdateError(AegisError):
    """The record changed after it was read (another session updated it first)."""


class ProtectedRecordError(AegisError):
    """The operation is only allowed on simulated demo data, and this record is not."""


class DataIntegrityError(AegisError):
    """A stored record failed validation when it was read back (corrupt or tampered data)."""


class DatabaseUnavailableError(AegisError):
    """The database could not be reached or is locked. Nothing was changed."""


class DatabaseSchemaError(AegisError):
    """The database schema is newer than this version of AEGIS understands."""


class ObservationOutOfOrderError(InvalidObservationError):
    """Observations must arrive in time order (visit and dwell tracking rely on it)."""

    def __init__(self, timestamp: datetime, last_timestamp: datetime) -> None:
        self.timestamp = timestamp
        self.last_timestamp = last_timestamp
        super().__init__(f"Frames must arrive in time order. Last frame was {last_timestamp:%d %b %H:%M}.")
