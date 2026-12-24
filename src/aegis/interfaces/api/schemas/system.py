"""Response of ``GET /system/status``: what AEGIS is configured to do, without any secret."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from aegis.application.system_status import AnalystConfiguration, ComponentStatus, ProviderConfiguration

Credential = Literal["set", "not_set", "optional"]


class ApiInfo(BaseModel):
    name: str = "AEGIS API"
    api_version: str
    app_version: str
    environment: str = Field(description="AEGIS_ENV, e.g. development or production.")
    log_level: str


class DatabaseInfo(BaseModel):
    status: Literal["available", "unavailable"] = Field(description="The database answered a query just now.")
    backend: Literal["sqlite", "turso"]
    persistent: bool = Field(description="False: an in-memory database, lost on restart.")
    schema_version: int | None = Field(description="Read from the database; null when it is unavailable.")
    expected_schema_version: int = Field(description="The schema version this build expects.")


class AccessInfo(BaseModel):
    authentication: bool = Field(description="Every route but health needs a key (AEGIS_API_KEY is set).")
    read_key_configured: bool = Field(
        description="A read-only key (GET/HEAD) is configured. Never its value.")
    caller_role: Literal["operator", "reader"] | None = Field(
        description="The role of the key that made this request; null when authentication is off.")
    loopback_bound: bool = Field(description="The API listens on a loopback address only.")
    cors_origins: int = Field(
        description="How many browser origins may call the API (the origins are not listed).")
    rate_limit_per_minute: int = Field(description="Requests per key in a sliding 60 s window.")
    analyst_rate_limit_per_minute: int
    failed_auth_limit_per_minute: int = Field(
        description="Failed authentication attempts per client address.")
    rate_limit_scope: str


class ProviderInfo(BaseModel):
    provider: str
    model: str
    credential: Credential = Field(
        description="Whether its API key is set (optional for Ollama). Never the key.")

    @classmethod
    def of(cls, p: ProviderConfiguration) -> ProviderInfo:
        return cls(provider=p.provider, model=p.model, credential=p.credential.value)


class AnalystInfo(BaseModel):
    provider: str = Field(description="ollama, groq, gemini, or none (the analyst is disabled).")
    model: str
    enabled: bool
    routes_available: bool = Field(
        description="The analyst routes are mounted (with a key, or on a loopback API).")
    credential: Credential
    fallback: ProviderInfo | None = Field(
        description="The automatic fallback provider (groq / gemini), if any.")
    timeout_seconds: int
    probed: Literal[False] = Field(
        default=False,
        description="Always false: configuration only. GET /analyst/status probes the provider.")
    status_requires: str = Field(description="Who may call GET /analyst/status, which probes the provider.")

    @classmethod
    def of(cls, a: AnalystConfiguration, routes_available: bool, status_requires: str) -> AnalystInfo:
        return cls(provider=a.provider, model=a.model, enabled=a.enabled, routes_available=routes_available,
                   credential=a.credential.value,
                   fallback=ProviderInfo.of(a.fallback) if a.fallback else None,
                   timeout_seconds=a.timeout_seconds, status_requires=status_requires)


class ComponentInfo(BaseModel):
    name: str
    state: str = Field(description="e.g. CONNECTED, OFFLINE, NOT CONFIGURED, ERROR.")
    detail: str
    probed: bool = Field(
        description="True: checked during this request. False: a declared fact of this build.")

    @classmethod
    def of(cls, c: ComponentStatus) -> ComponentInfo:
        return cls(name=c.name, state=c.state.value, detail=c.detail, probed=c.probed)


class SystemStatusResponse(BaseModel):
    """Configuration and component status. Contains no key, token, URL, path or host."""

    checked_at: datetime = Field(description="UTC.")
    api: ApiInfo
    database: DatabaseInfo
    access: AccessInfo
    analyst: AnalystInfo
    components: list[ComponentInfo]
    limitations: list[str]
