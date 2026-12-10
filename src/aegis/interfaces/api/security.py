"""API authentication, authorization, rate limiting and security headers.

Authentication: ``Authorization: Bearer <key>``. ``AEGIS_API_KEY`` is the OPERATOR key (every
operation); the optional ``AEGIS_API_READ_KEY`` may only read (GET/HEAD). Keys are compared in
constant time and never logged; logs and rate-limit buckets use a short SHA-256 fingerprint.

Without ``AEGIS_API_KEY`` the API is unauthenticated. That is allowed only for a loopback-bound
API in development: ``create_app`` refuses AEGIS_ENV=production on a non-loopback host without a
key, and the write/analyst routes stay localhost-only (D8) whenever there is no key.

Health and liveness (``/api/v1/health``, ``/api/v1/health/live``) are always public: a platform
health check carries no credentials, and they reveal nothing but up/down.

Authorization is per role, not per mission: AEGIS is single-tenant, so a valid key may read
every mission. Mission scoping inside an investigation is enforced by the analyst tools.

Rate limits (enforced when authentication is enabled): a sliding 60-second window per key
fingerprint, a lower one for analyst questions, and one per client address for failed
authentication attempts. Process-local: one Render instance is one limiter.
"""

from __future__ import annotations

import hashlib
import hmac
import math
import threading
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Literal

from fastapi import Request, Response
from fastapi.responses import JSONResponse

from aegis.core.config import Settings
from aegis.interfaces.api.errors import REQUEST_ID_HEADER, error_body

Role = Literal["operator", "reader"]
READ_METHODS = frozenset({"GET", "HEAD"})
PUBLIC_PATHS = frozenset({"/api/v1/health", "/api/v1/health/live"})
FAILED_AUTH_PER_MINUTE = 20
WINDOW_SECONDS = 60.0

# Sent on every response. The API serves JSON only; the interactive docs pages (/docs, /redoc)
# load Swagger/ReDoc assets, so the strict content policy is not applied to them.
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}
API_CSP = "default-src 'none'; frame-ancestors 'none'"
HSTS = "max-age=31536000; includeSubDomains"
DOC_PATHS = ("/docs", "/redoc", "/openapi.json")


@dataclass(frozen=True)
class Principal:
    role: Role
    key_id: str  # first 12 hex chars of the key's SHA-256: safe to log, useless to an attacker


def fingerprint(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]


class ApiKeys:
    """The configured keys. ``authenticate`` compares in constant time against every key."""

    def __init__(self, operator_key: str | None, read_key: str | None) -> None:
        self._keys: list[tuple[bytes, Principal]] = []
        if operator_key:
            self._keys.append(
                (operator_key.encode("utf-8"), Principal("operator", fingerprint(operator_key)))
            )
        if read_key:
            self._keys.append((read_key.encode("utf-8"), Principal("reader", fingerprint(read_key))))

    @property
    def enabled(self) -> bool:
        return bool(self._keys)

    def authenticate(self, authorization: str | None) -> Principal | None:
        if not authorization:
            return None
        scheme, _, token = authorization.strip().partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            return None
        given = token.strip().encode("utf-8")
        found: Principal | None = None
        for key, principal in self._keys:  # every key is compared: no early exit on a match
            if hmac.compare_digest(given, key):
                found = principal
        return found


@dataclass
class RateLimiter:
    """Sliding-window request counts per (bucket, identity). Thread-safe and process-local."""

    clock: Callable[[], float] = time.monotonic
    _hits: dict[tuple[str, str], deque[float]] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def check(self, bucket: str, identity: str, limit: int) -> float | None:
        """Record one request. None if allowed, else the seconds until the next one is."""
        now = self.clock()
        with self._lock:
            hits = self._hits.setdefault((bucket, identity), deque())
            while hits and hits[0] <= now - WINDOW_SECONDS:
                hits.popleft()
            if len(hits) >= limit:
                return max(1.0, hits[0] + WINDOW_SECONDS - now)
            hits.append(now)
            if len(self._hits) > 10_000:  # bound memory: drop identities with no recent requests
                for k in [k for k, v in self._hits.items() if not v or v[-1] <= now - WINDOW_SECONDS]:
                    del self._hits[k]
            return None


def _deny(
    request: Request, status: int, code: str, message: str, retry_after: float | None = None
) -> Response:
    response = JSONResponse(error_body(code, message), status_code=status)
    if rid := getattr(request.state, "request_id", None):
        response.headers[REQUEST_ID_HEADER] = rid
    if status == 401:
        response.headers["WWW-Authenticate"] = 'Bearer realm="aegis"'
    if retry_after is not None:
        response.headers["Retry-After"] = str(math.ceil(retry_after))
    return response


def is_analyst_question(request: Request) -> bool:
    path = request.url.path
    return request.method == "POST" and "/analyst/" in path


def security_middleware(
    settings: Settings, keys: ApiKeys, limiter: RateLimiter
) -> Callable[[Request, Callable[[Request], Awaitable[Response]]], Awaitable[Response]]:
    """The HTTP middleware enforcing the rules in the module docstring."""
    production = settings.environment == "production"

    async def middleware(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        response = await _guarded(request, call_next)
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        if not request.url.path.startswith(DOC_PATHS):
            response.headers.setdefault("Content-Security-Policy", API_CSP)
            response.headers.setdefault("Cache-Control", "no-store")
        if production:
            response.headers.setdefault("Strict-Transport-Security", HSTS)
        return response

    async def _guarded(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        path = request.url.path
        request.state.principal = None
        if (
            not keys.enabled
            or request.method == "OPTIONS"  # CORS preflight carries no credentials
            or path in PUBLIC_PATHS
            or not path.startswith("/api/")
        ):
            return await call_next(request)
        principal = keys.authenticate(request.headers.get("Authorization"))
        if principal is None:
            client = request.client.host if request.client else "unknown"
            wait = limiter.check("auth-failure", client, FAILED_AUTH_PER_MINUTE)
            if wait is not None:
                return _deny(request, 429, "RATE_LIMITED", "Too many failed authentication attempts.", wait)
            return _deny(request, 401, "UNAUTHORIZED", "A valid API key is required (Authorization: Bearer).")
        if principal.role == "reader" and request.method not in READ_METHODS:
            return _deny(
                request,
                403,
                "FORBIDDEN",
                "This API key may only read; this operation needs the operator key.",
            )
        wait = limiter.check("requests", principal.key_id, settings.api_rate_limit_per_minute)
        if wait is None and is_analyst_question(request):
            wait = limiter.check("analyst", principal.key_id, settings.api_analyst_rate_limit_per_minute)
        if wait is not None:
            return _deny(request, 429, "RATE_LIMITED", "Too many requests for this API key; slow down.", wait)
        request.state.principal = principal
        return await call_next(request)

    return middleware


def authenticated_operator(request: Request) -> bool:
    principal = getattr(request.state, "principal", None)
    return isinstance(principal, Principal) and principal.role == "operator"
