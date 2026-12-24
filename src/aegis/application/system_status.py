"""System status: what each part of AEGIS is doing, stated precisely.

Two kinds of status, never mixed up:

- PROBED: computed now from data or a live check (e.g. the mission store answered
  a query). ``probe()`` runs the check; a failure becomes an ERROR status with a
  readable reason and is logged with its traceback - it is never swallowed.
- DECLARED: a fact about this build that cannot be probed (e.g. "no LLM provider
  exists in this build"). Shown as such, never as a live check.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from aegis.core.config import Settings
from aegis.core.exceptions import AegisError
from aegis.domain.video import MissionStatus, VideoMission

log = logging.getLogger(__name__)


class ComponentState(StrEnum):
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    PENDING = "PENDING"                # created, not started
    SIMULATED = "SIMULATED"            # works, on scripted / generated data
    CONNECTED = "CONNECTED"
    OFFLINE = "OFFLINE"                # no connection exists
    NOT_CONFIGURED = "NOT CONFIGURED"
    ERROR = "ERROR"


@dataclass(frozen=True)
class ComponentStatus:
    name: str
    state: ComponentState
    detail: str
    probed: bool                       # True: computed now; False: declared fact about this build


def declared(name: str, state: ComponentState, detail: str) -> ComponentStatus:
    return ComponentStatus(name, state, detail, probed=False)


def probe(name: str, check: Callable[[], tuple[ComponentState, str]]) -> ComponentStatus:
    """Run `check`; report its state, or ERROR with the reason if it fails."""
    try:
        state, detail = check()
    except AegisError as exc:
        log.warning("status probe failed", extra={"component": name, "error": str(exc)})
        return ComponentStatus(name, ComponentState.ERROR, str(exc), probed=True)
    except Exception as exc:  # a probe must report, not crash the page; logged with traceback
        log.exception("status probe raised", extra={"component": name})
        reason = f"Unexpected {type(exc).__name__}: {exc}. Details are in the log."
        return ComponentStatus(name, ComponentState.ERROR, reason, probed=True)
    return ComponentStatus(name, state, detail, probed=True)


def mission_state(mission: VideoMission) -> ComponentState:
    return {
        MissionStatus.CREATED: ComponentState.PENDING,
        MissionStatus.PROCESSING: ComponentState.RUNNING,
        MissionStatus.COMPLETED: ComponentState.COMPLETED,
        MissionStatus.FAILED: ComponentState.FAILED,
    }[mission.status]


# ---------------------------------------------------------------- declared facts of this build
DRONE_LINK = declared("Drone link", ComponentState.OFFLINE,
                      "No drone telemetry or control connection exists in this build.")
VISION = declared("Video / computer vision", ComponentState.OFFLINE,
                  "Frames are stored text descriptions. No video decoder or vision model is connected.")
ALERT_DELIVERY = declared("External alert delivery", ComponentState.OFFLINE,
                          "Notifications are recorded only; no SMS, e-mail or pager is sent.")
DECLARED_INTEGRATIONS = (DRONE_LINK, VISION, ALERT_DELIVERY)


# ---------------------------------------------------------------- language-model configuration
class CredentialState(StrEnum):
    """Whether a provider's credential is set. Never the credential itself."""

    SET = "set"
    NOT_SET = "not_set"
    OPTIONAL = "optional"              # Ollama: a key is accepted but not required


@dataclass(frozen=True)
class ProviderConfiguration:
    provider: str
    model: str
    credential: CredentialState


@dataclass(frozen=True)
class AnalystConfiguration:
    """The analyst's configured provider chain, read from settings. Configured is not reachable:
    nothing here calls a provider (``/analyst/status`` probes, operator only)."""

    provider: str                      # ollama | groq | gemini | none
    model: str
    enabled: bool
    credential: CredentialState
    fallback: ProviderConfiguration | None
    timeout_seconds: int


_CLOUD_PROVIDERS = ("groq", "gemini")


def _credential(settings: Settings, provider: str) -> CredentialState:
    if provider == "groq":
        return CredentialState.SET if settings.groq_api_key else CredentialState.NOT_SET
    if provider == "gemini":
        return CredentialState.SET if settings.gemini_api_key else CredentialState.NOT_SET
    if provider == "ollama":
        return CredentialState.SET if settings.ollama_api_key else CredentialState.OPTIONAL
    return CredentialState.NOT_SET


def _model_of(settings: Settings, provider: str) -> str:
    return {"groq": settings.groq_model, "gemini": settings.gemini_model}.get(provider, settings.ollama_model)


def analyst_configuration(settings: Settings) -> AnalystConfiguration:
    """The provider chain ``build_chat_model`` would build, described without building it."""
    provider = settings.llm_provider
    if provider == "none":
        return AnalystConfiguration("none", "", enabled=False, credential=CredentialState.NOT_SET,
                                    fallback=None, timeout_seconds=settings.llm_timeout_seconds)
    fallback = None
    if provider in _CLOUD_PROVIDERS and settings.llm_fallback not in ("none", provider):
        name = settings.llm_fallback
        fallback = ProviderConfiguration(name, _model_of(settings, name), _credential(settings, name))
    return AnalystConfiguration(provider, _model_of(settings, provider), enabled=True,
                                credential=_credential(settings, provider), fallback=fallback,
                                timeout_seconds=settings.llm_timeout_seconds)
