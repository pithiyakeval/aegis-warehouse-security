"""Central, environment-based configuration.

Settings are read from process environment variables (see ``.env.example``).
Nothing here reads files or secrets implicitly, and nothing is machine-specific.
"""
from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from urllib.parse import urlsplit

from aegis.core.exceptions import ConfigurationError

IN_MEMORY_DATABASE = ":memory:"
_LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
LLM_PROVIDERS = ("ollama", "groq", "gemini", "none")
LLM_FALLBACKS = ("gemini", "groq", "none")
DATABASE_BACKENDS = ("sqlite", "turso")
_LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1")
MIN_API_KEY_CHARS = 32


@dataclass(frozen=True)
class Settings:
    environment: str = "development"
    log_level: str = "INFO"
    # ":memory:" keeps observations in RAM only. A file path stores OBSERVATIONS
    # on disk; incidents and notifications are still in memory (see docs).
    database_path: str = IN_MEMORY_DATABASE
    # Where the mission, analysis, evidence and review stores live: "sqlite" (database_path)
    # or "turso" (the hosted database below). None = not chosen: Turso when both Turso
    # settings are present, else SQLite (the behaviour before the setting existed).
    database_backend: str | None = None
    # Hosted Turso store. The URL never carries the token; the token is never shown.
    turso_database_url: str | None = None
    turso_auth_token: str | None = field(default=None, repr=False)
    visit_gap_minutes: int = 30
    incident_close_after_minutes: int = 10
    hazard_close_after_minutes: int = 60
    # Telemetry further than this from a frame is not used for it (marked MISSING).
    telemetry_tolerance_seconds: int = 10
    # REST API (aegis-api). Localhost only by default; no CORS origins unless listed.
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    api_cors_origins: tuple[str, ...] = ()
    # API authentication (``Authorization: Bearer <key>``). Unset: no authentication, which is
    # accepted only for a loopback-bound API; AEGIS_ENV=production with a non-loopback host
    # refuses to start without AEGIS_API_KEY. The operator key may do everything; the optional
    # read key may only read (GET). Never logged or shown.
    api_key: str | None = field(default=None, repr=False)
    api_read_key: str | None = field(default=None, repr=False)
    # Requests per minute per key (per client address for unauthenticated attempts); the analyst
    # route has its own, lower limit because every question spends language-model tokens.
    # Enforced when authentication is enabled (a deployed API).
    api_rate_limit_per_minute: int = 120
    api_analyst_rate_limit_per_minute: int = 6
    # LLM analyst agent. "ollama" = an Ollama-compatible /api/chat endpoint (local by default;
    # a remotely reachable one for cloud deployments); "groq" = Groq's hosted OpenAI-compatible
    # chat completions API (GPT-OSS); "gemini" = Google's Gemini API; "none" = the analyst is
    # disabled. For "groq" and "gemini", llm_fallback names the cloud provider used automatically
    # when the selected one is rate limited, out of quota or temporarily down ("none": no fallback).
    llm_provider: str = "ollama"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "ministral-3:3b"
    # Optional bearer token for a remote Ollama-compatible endpoint. Never logged or shown.
    ollama_api_key: str | None = field(default=None, repr=False)
    # Groq (AEGIS_LLM_PROVIDER=groq). The key comes from GROQ_API_KEY; never logged or shown.
    groq_api_key: str | None = field(default=None, repr=False)
    groq_model: str = "openai/gpt-oss-20b"
    groq_base_url: str = "https://api.groq.com/openai/v1"
    # Gemini (AEGIS_LLM_PROVIDER=gemini, or the fallback). The key comes from GEMINI_API_KEY.
    gemini_api_key: str | None = field(default=None, repr=False)
    gemini_model: str = "gemini-3.8-flash"
    llm_fallback: str = "gemini"
    # Shared by every provider.
    llm_timeout_seconds: int = 90
    llm_max_tokens: int = 1200
    llm_temperature: float = 0.2
    llm_context_tokens: int = 16384
    analyst_profile: str = "standard"

    def __post_init__(self) -> None:
        if self.analyst_profile not in ("standard", "compact-v1"):
            raise ConfigurationError("Unknown analyst profile")
        if self.analyst_profile == "compact-v1" and self.llm_fallback != "none":
            raise ConfigurationError("Compact qualification requires AEGIS_LLM_FALLBACK=none")
        if self.database_backend is not None and self.database_backend not in DATABASE_BACKENDS:
            raise ConfigurationError(f"AEGIS_DATABASE_BACKEND must be one of {', '.join(DATABASE_BACKENDS)}, "
                                     f"got {self.database_backend!r}")
        if bool(self.turso_database_url) != bool(self.turso_auth_token):
            raise ConfigurationError("TURSO_DATABASE_URL and TURSO_AUTH_TOKEN must be configured together")
        if self.ollama_api_key:
            _secure_url({}, "AEGIS_OLLAMA_BASE_URL", self.ollama_base_url)
        if self.turso_database_url:
            _check_turso_url(self.turso_database_url)
        if self.database_backend == "turso" and not self.turso_database_url:
            raise ConfigurationError(
                "AEGIS_DATABASE_BACKEND=turso needs TURSO_DATABASE_URL and TURSO_AUTH_TOKEN")
        for name, key in (("AEGIS_API_KEY", self.api_key), ("AEGIS_API_READ_KEY", self.api_read_key)):
            if key is not None and (len(key) < MIN_API_KEY_CHARS or any(c.isspace() for c in key)):
                raise ConfigurationError(f"{name} must be at least {MIN_API_KEY_CHARS} characters without "
                                         "spaces (generate one with: python -c \"import secrets; "
                                         "print(secrets.token_urlsafe(32))\")")
        if self.api_read_key is not None and self.api_key is None:
            raise ConfigurationError("AEGIS_API_READ_KEY needs AEGIS_API_KEY (the operator key) as well")
        if self.api_read_key is not None and self.api_read_key == self.api_key:
            raise ConfigurationError("AEGIS_API_READ_KEY must differ from AEGIS_API_KEY")

    @property
    def telemetry_tolerance(self) -> timedelta:
        return timedelta(seconds=self.telemetry_tolerance_seconds)

    @property
    def uses_turso(self) -> bool:
        """True if the stores use the hosted Turso database (validated: both credentials are set)."""
        if self.database_backend is not None:
            return self.database_backend == "turso"
        return bool(self.turso_database_url and self.turso_auth_token)

    @property
    def database_backend_name(self) -> str:
        """The backend in effect, chosen or inferred: "turso" or "sqlite"."""
        return "turso" if self.uses_turso else "sqlite"

    @property
    def api_auth_enabled(self) -> bool:
        """True when the REST API requires a key (``AEGIS_API_KEY`` is set)."""
        return self.api_key is not None

    @property
    def is_persistent(self) -> bool:
        if self.uses_turso:
            return True
        return self.database_path != IN_MEMORY_DATABASE

    @property
    def llm_model(self) -> str:
        """The model name of the selected provider (for status displays)."""
        models = {"groq": self.groq_model, "gemini": self.gemini_model}
        return models.get(self.llm_provider, self.ollama_model)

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
        backend = (env.get("AEGIS_DATABASE_BACKEND") or "").strip().lower() or None
        turso_url = (env.get("TURSO_DATABASE_URL") or "").strip() or None
        turso_token = (env.get("TURSO_AUTH_TOKEN") or "").strip() or None
        return cls(              # __post_init__ validates the database backend and the Turso pair
            environment=env.get("AEGIS_ENV", defaults.environment).strip() or defaults.environment,
            log_level=log_level,
            database_path=database_path,
            database_backend=backend,
            turso_database_url=turso_url,
            turso_auth_token=turso_token,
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
            api_key=(env.get("AEGIS_API_KEY") or "").strip() or None,
            api_read_key=(env.get("AEGIS_API_READ_KEY") or "").strip() or None,
            api_rate_limit_per_minute=_positive_int(env, "AEGIS_API_RATE_LIMIT_PER_MINUTE",
                                                    defaults.api_rate_limit_per_minute),
            api_analyst_rate_limit_per_minute=_positive_int(env, "AEGIS_API_ANALYST_RATE_LIMIT_PER_MINUTE",
                                                            defaults.api_analyst_rate_limit_per_minute),
            llm_provider=_choice(env, "AEGIS_LLM_PROVIDER", defaults.llm_provider, LLM_PROVIDERS),
            ollama_base_url=_url(env, "AEGIS_OLLAMA_BASE_URL", defaults.ollama_base_url),
            ollama_model=(env.get("AEGIS_OLLAMA_MODEL") or "").strip() or defaults.ollama_model,
            ollama_api_key=(env.get("AEGIS_OLLAMA_API_KEY") or "").strip() or None,
            groq_api_key=(env.get("GROQ_API_KEY") or "").strip() or None,
            groq_model=(env.get("AEGIS_GROQ_MODEL") or "").strip() or defaults.groq_model,
            groq_base_url=_secure_url(env, "AEGIS_GROQ_BASE_URL", defaults.groq_base_url),
            gemini_api_key=(env.get("GEMINI_API_KEY") or "").strip() or None,
            gemini_model=(env.get("AEGIS_GEMINI_MODEL") or "").strip() or defaults.gemini_model,
            llm_fallback=_choice(env, "AEGIS_LLM_FALLBACK", defaults.llm_fallback, LLM_FALLBACKS),
            llm_timeout_seconds=_positive_int(env, "AEGIS_LLM_TIMEOUT_SECONDS", defaults.llm_timeout_seconds),
            llm_max_tokens=_positive_int(env, "AEGIS_LLM_MAX_TOKENS", defaults.llm_max_tokens),
            analyst_profile=_choice(env, "AEGIS_ANALYST_PROFILE", "standard", ("standard", "compact-v1")),
            llm_temperature=_temperature(env, "AEGIS_LLM_TEMPERATURE", defaults.llm_temperature),
            llm_context_tokens=_positive_int(env, "AEGIS_LLM_CONTEXT_TOKENS", defaults.llm_context_tokens),
        )


def _check_turso_url(url: str) -> None:
    """libsql://host[/path] only. A token in the URL (``?authToken=``, user info) would be shown and
    logged wherever the URL is, so it is refused: the token belongs in TURSO_AUTH_TOKEN."""
    if not url.startswith("libsql://"):
        raise ConfigurationError("TURSO_DATABASE_URL must start with libsql://")
    parts = urlsplit(url)
    if parts.query or parts.fragment or parts.username or parts.password or not parts.hostname:
        raise ConfigurationError("TURSO_DATABASE_URL must be libsql://<host> only, without a token or "
                                 "query; put the token in TURSO_AUTH_TOKEN")


def _choice(env: Mapping[str, str], name: str, default: str, allowed: tuple[str, ...]) -> str:
    value = (env.get(name) or default).strip().lower()
    if value not in allowed:
        raise ConfigurationError(f"{name} must be one of {', '.join(allowed)}, got {value!r}")
    return value


def _url(env: Mapping[str, str], name: str, default: str) -> str:
    value = (env.get(name) or default).strip().rstrip("/")
    if not value.startswith(("http://", "https://")):
        raise ConfigurationError(f"{name} must start with http:// or https://, got {value!r}")
    return value


def _secure_url(env: Mapping[str, str], name: str, default: str) -> str:
    """A URL that will carry an API key: https, except to this machine (a local test server)."""
    value = _url(env, name, default)
    if value.startswith("http://") and urlsplit(value).hostname not in _LOOPBACK_HOSTS:
        raise ConfigurationError(f"{name} must use https:// (it carries an API key), got {value!r}")
    return value


def _temperature(env: Mapping[str, str], name: str, default: float) -> float:
    raw = env.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw)
    except ValueError:
        raise ConfigurationError(f"{name} must be a number, got {raw!r}") from None
    if not 0.0 <= value <= 2.0:
        raise ConfigurationError(f"{name} must be between 0 and 2, got {value}")
    return value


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
