"""Individual credentials and explicit grants. No caller-supplied roles or inferred ownership."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
from dataclasses import dataclass
from typing import Literal

from fastapi import Request

from aegis.core.exceptions import ConfigurationError
from aegis.domain.values import IDENTIFIER_PATTERN
from aegis.interfaces.api.errors import ApiError


@dataclass(frozen=True)
class User:
    subject: str
    role: Literal["reader", "operator"]
    owns: frozenset[str]
    operates: frozenset[str]
    reads: frozenset[str]

    @property
    def missions(self) -> frozenset[str]:
        return self.owns | self.operates | self.reads


class Directory:
    def __init__(self, raw: str) -> None:
        self._users: dict[str, tuple[bytes, User]] = {}
        owners: set[str] = set()
        digests: set[bytes] = set()
        try:
            records = json.loads(raw)
            if not isinstance(records, list) or not records:
                raise ValueError
            for record in records:
                if not isinstance(record, dict) or set(record) != {
                    "subject", "sha256", "role", "owns", "operates", "reads"
                }:
                    raise ValueError
                subject, role = record["subject"], record["role"]
                if not re.fullmatch(IDENTIFIER_PATTERN, subject) or subject in self._users:
                    raise ValueError
                if role not in ("reader", "operator") or not re.fullmatch("[a-f0-9]{64}", record["sha256"]):
                    raise ValueError
                digest = bytes.fromhex(record["sha256"])
                if digest in digests:
                    raise ValueError
                digests.add(digest)
                for key in ("owns", "operates", "reads"):
                    ids = record[key]
                    if not isinstance(ids, list) or not all(re.fullmatch(IDENTIFIER_PATTERN, m) for m in ids):
                        raise ValueError
                user = User(subject, role, *(frozenset(record[k]) for k in ("owns", "operates", "reads")))
                if len(user.missions) > 100 or owners & user.owns:
                    raise ValueError
                if role == "reader" and (user.owns or user.operates):
                    raise ValueError
                owners.update(user.owns)
                self._users[subject] = (digest, user)
            if any(not user.missions <= owners for _, user in self._users.values()):
                raise ValueError
        except (TypeError, ValueError, RecursionError):
            raise ConfigurationError("Invalid AEGIS_IDENTITIES configuration.") from None

    def may_execute(self, subject: str, mission: str) -> bool:
        entry = self._users.get(subject)
        if not entry:
            return False
        user = entry[1]
        return user.role == "operator" and mission in user.owns | user.operates

    def authenticate(self, header: str) -> User | None:
        if not header.startswith("Basic ") or len(header) > 256:
            return None
        try:
            raw = base64.b64decode(header[6:], validate=True).decode("ascii")
        except ValueError:
            return None
        subject, _, token = raw.partition(":")
        if not re.fullmatch("[A-Za-z0-9_-]{43}", token):
            return None
        entry = self._users.get(subject)
        valid = hmac.compare_digest(hashlib.sha256(token.encode()).digest(), entry[0] if entry else bytes(32))
        return entry[1] if valid and entry else None


def forbid() -> None:
    raise ApiError(403, "FORBIDDEN", "Access denied.")


def scope(request: Request) -> frozenset[str] | None:
    user: User | None = request.state.user
    if user is None and not request.app.state.isolated_demo:
        forbid()
    return user.missions if user else None


def check_record(request: Request, mission: str | None) -> None:
    allowed = scope(request)
    if allowed is not None and mission not in allowed:
        raise ApiError(404, "NOT_FOUND", "Record not found.")


def check_owner(request: Request, mission: str) -> None:
    user: User | None = request.state.user
    if not request.app.state.isolated_demo and (user is None or mission not in user.owns):
        forbid()


# Match FastAPI's resolved route templates, never a caller-controlled prefix.
READ = {
    "/missions", "/missions/{mission_id}", "/missions/{mission_id}/frames",
    "/missions/{mission_id}/frames/search", "/missions/{mission_id}/telemetry",
    "/missions/{mission_id}/timeline", "/missions/{mission_id}/correlations",
    "/missions/{mission_id}/analysis", "/missions/{mission_id}/incidents",
    "/missions/{mission_id}/events", "/incidents", "/incidents/{incident_id}",
    "/incidents/{incident_id}/review", "/frames/{frame_id}", "/frames/{frame_id}/evidence",
    "/evidence", "/evidence/{evidence_id}", "/system/status",
}
ANALYST = {
    "/missions/{mission_id}/analyst/jobs",
    "/missions/{mission_id}/analyst/jobs/{investigation_id}/cancel",
    "/missions/{mission_id}/analyst/questions",
    "/missions/{mission_id}/analyst/investigations/{investigation_id}/resume",
}
WRITE = {"/missions/{mission_id}/" + op for op in ("start", "complete", "fail", "correlate", "analysis")}


def authorize(request: Request) -> None:
    route = request.scope["route"].path.removeprefix("/api/v1")
    if route in ("/health", "/health/live") or request.app.state.isolated_demo:
        return
    user: User | None = request.state.user
    if user is None:
        raise ApiError(401, "UNAUTHORIZED", "Authentication required.")
    mission = request.path_params.get("mission_id")
    if request.method == "GET" and route in READ:
        if mission is not None and mission not in user.missions:
            forbid()
        return
    if user.role != "operator" or request.state.principal.role != "operator":
        forbid()
    if mission in user.owns | user.operates:
        if request.method == "GET" and route in {
            "/missions/{mission_id}/analyst/jobs",
            "/missions/{mission_id}/analyst/jobs/{investigation_id}",
            "/missions/{mission_id}/analyst/investigations",
            "/missions/{mission_id}/analyst/investigations/{investigation_id}",
        }:
            return
        if (request.method == "DELETE"
                and route == "/missions/{mission_id}/analyst/conversations/{conversation_id}"):
            return
    if request.method == "GET" and route == "/analyst/status" and (user.owns or user.operates):
        return
    if request.method == "POST":
        if route in ANALYST and mission in user.owns | user.operates:
            return
        if route in WRITE and mission in user.owns:
            return
        if route in ("/missions", "/simulations/missions") and user.owns:
            return  # body-dependent ID checked in each handler before any write
    forbid()
