"""Central, environment-based configuration.

Settings are read from process environment variables (see ``.env.example``).
Nothing here reads files or secrets implicitly, and nothing is machine-specific.
"""
from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta

from aegis.core.exceptions import ConfigurationError

IN_MEMORY_DATABASE = ":memory:"
_LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")


@dataclass(frozen=True)
class Settings:
    environment: str = "development"
    log_level: str = "INFO"
    # ":memory:" keeps observations in RAM only. A file path stores OBSERVATIONS
    # on disk; incidents and notifications are still in memory (see docs).
    database_path: str = IN_MEMORY_DATABASE
    visit_gap_minutes: int = 30
    incident_close_after_minutes: int = 10
    hazard_close_after_minutes: int = 60
    # Telemetry further than this from a frame is not used for it (marked MISSING).
    telemetry_tolerance_seconds: int = 10
    # REST API (aegis-api). Localhost only by default; no CORS origins unless listed.
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    api_cors_origins: tuple[str, ...] = ()

    @property
    def telemetry_tolerance(self) -> timedelta:
        return timedelta(seconds=self.telemetry_tolerance_seconds)

    @property
    def is_persistent(self) -> bool:
        return self.database_path != IN_MEMORY_DATABASE

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if env is None else env
        defaults = cls()
        log_level = env.get("AEGIS_LOG_LEVEL", defaults.log_level).strip().upper()
        if log_level not in _LOG_LEVELS:
            raise ConfigurationError(
                f"AEGIS_LOG_LEVEL must be one of {', '.join(_LOG_LEVELS)}, got {log_level!r}")
        database_path = env.get("AEGIS_DATABASE_PATH", defaults.database_path).strip()
        if not database_path:
            raise ConfigurationError("AEGIS_DATABASE_PATH must not be empty")
        return cls(
            environment=env.get("AEGIS_ENV", defaults.environment).strip() or defaults.environment,
            log_level=log_level,
            database_path=database_path,
            visit_gap_minutes=_positive_int(env, "AEGIS_VISIT_GAP_MINUTES",
                                            defaults.visit_gap_minutes),
            incident_close_after_minutes=_positive_int(
                env, "AEGIS_INCIDENT_CLOSE_AFTER_MINUTES", defaults.incident_close_after_minutes),
            hazard_close_after_minutes=_positive_int(
                env, "AEGIS_HAZARD_CLOSE_AFTER_MINUTES", defaults.hazard_close_after_minutes),
            telemetry_tolerance_seconds=_positive_int(
                env, "AEGIS_TELEMETRY_TOLERANCE_SECONDS", defaults.telemetry_tolerance_seconds),
            api_host=env.get("AEGIS_API_HOST", defaults.api_host).strip() or defaults.api_host,
            api_port=_port(env, "AEGIS_API_PORT", defaults.api_port),
            api_cors_origins=_origins(env.get("AEGIS_API_CORS_ORIGINS", "")),
        )


def _port(env: Mapping[str, str], name: str, default: int) -> int:
    value = _positive_int(env, name, default)
    if value > 65535:
        raise ConfigurationError(f"{name} must be a TCP port (1-65535), got {value}")
    return value


def _origins(raw: str) -> tuple[str, ...]:
    """Comma-separated exact origins. A wildcard is refused: list the origins you trust."""
    origins = tuple(o.strip().rstrip("/") for o in raw.split(",") if o.strip())
    for origin in origins:
        if origin == "*":
            raise ConfigurationError("AEGIS_API_CORS_ORIGINS must list exact origins; '*' is not allowed")
        if not origin.startswith(("http://", "https://")):
            raise ConfigurationError(
                f"AEGIS_API_CORS_ORIGINS entries must start with http:// or https://, got {origin!r}")
    return origins


def _positive_int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ConfigurationError(f"{name} must be a whole number, got {raw!r}") from None
    if value <= 0:
        raise ConfigurationError(f"{name} must be greater than zero, got {value}")
    return value
