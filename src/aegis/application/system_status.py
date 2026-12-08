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
