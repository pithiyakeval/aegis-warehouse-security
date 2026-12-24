"""Offline release configuration check. Read resolved service environments on stdin."""
from __future__ import annotations

import json
import sys
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

from aegis.bootstrap.history import Jobs, Journal
from aegis.core.config import Settings
from aegis.interfaces.api.identity import Directory


def provider_configured(settings: Settings) -> bool:
    if settings.llm_provider == "none":
        return False
    if settings.llm_provider == "ollama":
        return True
    keys = {"groq": settings.groq_api_key, "gemini": settings.gemini_api_key, "none": True}
    return bool(keys[settings.llm_provider] and keys[settings.llm_fallback])


def validate(api: dict[str, str], web: dict[str, str], origin: str,
             worker: dict[str, str] | None = None) -> list[str]:
    issues: list[str] = []
    settings = Settings.from_env(api)
    Directory(api["AEGIS_IDENTITIES"])
    if not settings.api_key or not settings.api_read_key or not settings.is_persistent:
        issues.append("api_credentials_or_storage")
    if not provider_configured(settings):
        issues.append("analyst_provider")
    if not (1000 <= int(web.get("AEGIS_API_TIMEOUT_MS", "15000")) <= 60000
            and 10000 <= int(web.get("AEGIS_ANALYST_TIMEOUT_MS", "900000")) <= 1800000):
        issues.append("frontend_timeouts")
    if any(web.get(name) != value for name, value in (
        ("AEGIS_API_OPERATOR_KEY", settings.api_key), ("AEGIS_API_READ_KEY", settings.api_read_key),
    )):
        issues.append("frontend_credentials")
    parsed = urlsplit(origin)
    if (not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment
            or parsed.path not in ("", "/") or (parsed.scheme != "https" and not (
                parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1", "::1")))
            or web.get("AEGIS_API_BASE_URL", "").rstrip("/") != origin.rstrip("/")):
        issues.append("frontend_origin")
    if json.loads(web["AEGIS_IDENTITIES"]) != json.loads(api["AEGIS_IDENTITIES"]):
        issues.append("frontend_identities")
    # Offline preflight can qualify a Linux target from a Windows workstation.
    directory = api.get("AEGIS_HISTORY_PERSISTENT_DIR", "")
    path_type = PurePosixPath if directory.startswith("/") else Path
    root = path_type(directory)
    path = path_type(api.get("AEGIS_HISTORY_PATH", ""))
    if (api.get("AEGIS_HISTORY_MODE", "durable") != "durable" or not root.is_absolute()
            or not path.is_absolute() or path.parent != root
            or not 1 <= int(api.get("AEGIS_HISTORY_RETENTION_SECONDS", "86400")) <= 2**31 - 1):
        issues.append("journal_contract")
    if worker is not None:
        other = Settings.from_env(worker)
        if (not provider_configured(other) or not other.is_persistent
                or any(getattr(other, k) != getattr(settings, k) for k in (
                    "database_path", "turso_database_url", "uses_turso", "llm_provider", "llm_model",
                    "llm_timeout_seconds", "llm_context_tokens", "llm_max_tokens", "groq_base_url",
                    "groq_model", "gemini_model", "llm_fallback", "analyst_profile"))
                or json.loads(worker["AEGIS_IDENTITIES"]) != json.loads(api["AEGIS_IDENTITIES"])
                or any(worker.get(k) != api.get(k) for k in api.keys() | worker.keys()
                       if k.startswith(("AEGIS_HISTORY_", "AEGIS_LLM_", "AEGIS_OLLAMA_")))):
            issues.append("worker_configuration")
    return issues


def main() -> None:
    try:
        if sys.argv[1:] == ["--metrics"]:
            journal = Journal.configured(Settings.from_env())
            if not journal.path or not journal.path.is_file() or journal.readiness() != "durable":
                raise ValueError
            print(json.dumps(Jobs(journal).metrics()))
            return
        issues = validate(**json.load(sys.stdin))
    except Exception:
        issues = ["invalid_or_missing_configuration"]
    print(json.dumps({"issues": issues}))
    raise SystemExit(int(bool(issues)))


if __name__ == "__main__":
    main()
