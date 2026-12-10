"""The deployment configuration is checked against the code it configures.

render.yaml, .env.example and the packaging metadata are plain text that nothing else reads
before a deploy. These tests fail when they drift from Settings, the console scripts or the
security rules (secrets never committed, production behind an API key, Turso as the database).
No network, no Render, no Turso: everything here is static or in-process.
"""

from __future__ import annotations

import os
import re
import tomllib
from pathlib import Path
from typing import Any

import pytest
import yaml  # PyYAML: installed with the dev extra (pre-commit depends on it)

from aegis.core.config import Settings
from aegis.core.exceptions import ConfigurationError

ROOT = Path(__file__).resolve().parents[2]
CONFIG_SOURCE = ROOT / "src" / "aegis" / "core" / "config.py"

SECRET_NAMES = {
    "TURSO_AUTH_TOKEN",
    "AEGIS_API_KEY",
    "AEGIS_API_READ_KEY",
    "GROQ_API_KEY",
    "GEMINI_API_KEY",
    "AEGIS_OLLAMA_API_KEY",
}
# Render sets these itself, or they configure the platform, not AEGIS.
PLATFORM_NAMES = {"PYTHON_VERSION", "PORT"}


def _blueprint() -> dict[str, Any]:
    data = yaml.safe_load((ROOT / "render.yaml").read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _api_service() -> dict[str, Any]:
    services = [s for s in _blueprint()["services"] if s.get("name") == "aegis-api"]
    assert len(services) == 1, "render.yaml must define exactly one aegis-api service"
    return services[0]


def _env_vars() -> dict[str, dict[str, Any]]:
    return {item["key"]: item for item in _api_service()["envVars"]}


def _names_read_by_settings() -> set[str]:
    """Every environment name Settings.from_env reads (literal names in config.py)."""
    source = CONFIG_SOURCE.read_text(encoding="utf-8")
    return set(re.findall(r'"((?:AEGIS|TURSO|GROQ|GEMINI)_[A-Z0-9_]+)"', source))


def _production_env() -> dict[str, str]:
    """render.yaml's plain values, with placeholders where Render supplies a secret."""
    env: dict[str, str] = {}
    for key, item in _env_vars().items():
        if "value" in item:
            env[key] = str(item["value"])
        elif item.get("generateValue"):
            env[key] = "g" * 44  # Render generates a 256-bit base64 value (44 chars)
        else:
            env[key] = {"TURSO_DATABASE_URL": "libsql://example-db.turso.io"}.get(key, "placeholder-secret")
    return env


# ------------------------------------------------------------------ render.yaml


def test_blueprint_runs_the_api_on_render_free_without_disk():
    service = _api_service()
    assert service["type"] == "web"
    assert service["runtime"] == "python"
    assert service["plan"] == "free"
    assert "disk" not in service, "Render Free has no persistent disk; data lives in Turso"
    assert service["autoDeployTrigger"] == "off", "deploys must be deliberate"
    assert "autoDeploy" not in service, "deprecated by Render (autoDeployTrigger replaces it)"


def test_blueprint_build_installs_the_api_extra():
    assert 'pip install ".[api]"' in _api_service()["buildCommand"]


def test_blueprint_starts_aegis_api_on_render_port_and_all_interfaces():
    assert _api_service()["startCommand"].split() == ["aegis-api", "--host", "0.0.0.0", "--port", "$PORT"]


def test_blueprint_health_check_is_a_public_route():
    from aegis.interfaces.api.security import PUBLIC_PATHS

    path = _api_service()["healthCheckPath"]
    assert path == "/api/v1/health"
    assert path in PUBLIC_PATHS, "Render's health check sends no Authorization header"


def test_blueprint_every_aegis_variable_is_read_by_settings():
    unknown = set(_env_vars()) - _names_read_by_settings() - PLATFORM_NAMES
    assert not unknown, f"render.yaml sets variables AEGIS never reads: {sorted(unknown)}"


def test_blueprint_never_commits_a_secret_value():
    for key in SECRET_NAMES & set(_env_vars()):
        item = _env_vars()[key]
        assert "value" not in item, f"{key} must not have a value in render.yaml"
        assert item.get("sync") is False or item.get("generateValue") is True, key


def test_blueprint_selects_turso_groq_and_gemini_and_no_ollama():
    env = _env_vars()
    assert env["AEGIS_ENV"]["value"] == "production"
    assert env["AEGIS_DATABASE_BACKEND"]["value"] == "turso"
    assert {"TURSO_DATABASE_URL", "TURSO_AUTH_TOKEN"} <= set(env)
    assert "AEGIS_DATABASE_PATH" not in env, "no local database file on an ephemeral disk"
    assert env["AEGIS_LLM_PROVIDER"]["value"] == "groq"
    assert env["AEGIS_LLM_FALLBACK"]["value"] == "gemini"
    assert {"GROQ_API_KEY", "GEMINI_API_KEY"} <= set(env)
    assert not any(key.startswith("AEGIS_OLLAMA") for key in env)


def test_blueprint_generates_the_operator_api_key():
    assert _env_vars()["AEGIS_API_KEY"].get("generateValue") is True


def test_blueprint_values_are_accepted_by_settings():
    settings = Settings.from_env(_production_env())
    assert settings.environment == "production"
    assert settings.uses_turso
    assert settings.api_auth_enabled
    assert settings.llm_provider == "groq"
    assert settings.llm_fallback == "gemini"


def test_blueprint_settings_never_show_secret_placeholders():
    shown = repr(Settings.from_env(_production_env()))
    assert "placeholder-secret" not in shown
    assert "g" * 44 not in shown


def test_production_api_without_a_key_is_refused_on_a_public_bind():
    """The blueprint's generated key is not optional: without it the app refuses to start."""
    from aegis.interfaces.api.app import create_app

    env = _production_env()
    del env["AEGIS_API_KEY"]
    env["AEGIS_API_HOST"] = "0.0.0.0"
    with pytest.raises(ConfigurationError, match="AEGIS_API_KEY"):
        create_app(Settings.from_env(env))


# ------------------------------------------------------------------ .env.example


def _example_lines() -> list[str]:
    return (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()


def test_env_example_documents_every_variable_settings_reads():
    text = "\n".join(_example_lines())
    missing = {name for name in _names_read_by_settings() if not re.search(rf"\b{name}=", text)}
    assert not missing, f".env.example does not mention: {sorted(missing)}"


def test_env_example_holds_no_secret_values():
    for line in _example_lines():
        match = re.match(r"\s*#?\s*([A-Z][A-Z0-9_]*)=(.*)$", line)
        if not match or match.group(1) not in SECRET_NAMES:
            continue
        value = match.group(2).strip()
        assert value == "" or value.startswith("your-") or value.startswith("<"), (
            f"{match.group(1)} in .env.example must be empty or a placeholder"
        )


# ------------------------------------------------------------------ packaging and entry point


def _pyproject() -> dict[str, Any]:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def test_aegis_api_console_script_points_at_run_api():
    from aegis import main

    assert _pyproject()["project"]["scripts"]["aegis-api"] == "aegis.main:run_api"
    assert callable(main.run_api)


def test_api_extra_installs_the_server():
    extra = " ".join(_pyproject()["project"]["optional-dependencies"]["api"])
    assert "fastapi" in extra
    assert "uvicorn" in extra


def test_render_python_version_satisfies_the_package():
    required = _pyproject()["project"]["requires-python"]
    minimum = tuple(int(part) for part in required.removeprefix(">=").split("."))
    version = tuple(int(part) for part in str(_env_vars()["PYTHON_VERSION"]["value"]).split("."))
    assert version[: len(minimum)] >= minimum


def test_run_api_binds_the_given_host_and_port(monkeypatch):
    import uvicorn

    from aegis import main

    calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: calls.append((a, k)))
    monkeypatch.setenv("AEGIS_API_HOST", "127.0.0.1")  # restored after the test
    main.run_api(["--host", "0.0.0.0", "--port", "10000"])

    ((args, kwargs),) = calls
    assert args == ("aegis.interfaces.api.app:app",)
    assert kwargs["host"] == "0.0.0.0"
    assert kwargs["port"] == 10000
    # The app reads the bind address at import, so the public-bind rules apply to it.
    assert os.environ["AEGIS_API_HOST"] == "0.0.0.0"
