"""Environment-based settings."""
import pytest

from aegis.core.config import Settings
from aegis.core.exceptions import ConfigurationError


def test_defaults_are_in_memory_and_not_persistent():
    s = Settings.from_env({})
    assert s.database_path == ":memory:" and not s.is_persistent
    assert (s.visit_gap_minutes, s.incident_close_after_minutes, s.hazard_close_after_minutes) == (30, 10, 60)
    assert s.log_level == "INFO"


def test_values_are_read_from_the_environment():
    s = Settings.from_env({"AEGIS_ENV": "test", "AEGIS_LOG_LEVEL": "debug",
                           "AEGIS_DATABASE_PATH": "data/aegis.db", "AEGIS_VISIT_GAP_MINUTES": "45"})
    assert (s.environment, s.log_level, s.database_path, s.visit_gap_minutes) == (
        "test", "DEBUG", "data/aegis.db", 45)
    assert s.is_persistent


@pytest.mark.parametrize("env, message", [
    ({"AEGIS_LOG_LEVEL": "LOUD"}, "AEGIS_LOG_LEVEL"),
    ({"AEGIS_VISIT_GAP_MINUTES": "soon"}, "whole number"),
    ({"AEGIS_INCIDENT_CLOSE_AFTER_MINUTES": "0"}, "greater than zero"),
    ({"AEGIS_DATABASE_PATH": "  "}, "must not be empty"),
])
def test_invalid_values_fail_loudly(env, message):
    with pytest.raises(ConfigurationError, match=message):
        Settings.from_env(env)


def test_telemetry_tolerance_is_configurable():
    from datetime import timedelta
    assert Settings.from_env({}).telemetry_tolerance == timedelta(seconds=10)
    custom = Settings.from_env({"AEGIS_TELEMETRY_TOLERANCE_SECONDS": "3"})
    assert custom.telemetry_tolerance == timedelta(seconds=3)
    with pytest.raises(ConfigurationError, match="AEGIS_TELEMETRY_TOLERANCE_SECONDS"):
        Settings.from_env({"AEGIS_TELEMETRY_TOLERANCE_SECONDS": "-5"})


def test_api_defaults_are_localhost_without_cors():
    s = Settings.from_env({})
    assert (s.api_host, s.api_port, s.api_cors_origins) == ("127.0.0.1", 8000, ())


def test_api_settings_are_read_from_the_environment():
    s = Settings.from_env({"AEGIS_API_HOST": "0.0.0.0", "AEGIS_API_PORT": "9000",
                           "AEGIS_API_CORS_ORIGINS": "http://localhost:3000/, https://ops.example.com"})
    assert (s.api_host, s.api_port) == ("0.0.0.0", 9000)
    assert s.api_cors_origins == ("http://localhost:3000", "https://ops.example.com")


@pytest.mark.parametrize("env, message", [
    ({"AEGIS_API_PORT": "70000"}, "1-65535"),
    ({"AEGIS_API_PORT": "0"}, "greater than zero"),
    ({"AEGIS_API_PORT": "http"}, "whole number"),
    ({"AEGIS_API_CORS_ORIGINS": "*"}, "exact origins"),
    ({"AEGIS_API_CORS_ORIGINS": "http://ok.example, *"}, "exact origins"),
    ({"AEGIS_API_CORS_ORIGINS": "localhost:3000"}, "http:// or https://"),
])
def test_invalid_api_settings_fail_loudly(env, message):
    with pytest.raises(ConfigurationError, match=message):
        Settings.from_env(env)


def test_turso_credentials_are_loaded_as_a_pair_and_mark_storage_persistent():
    settings = Settings.from_env({
        "TURSO_DATABASE_URL": "libsql://example.aws-ap-south-1.turso.io",
        "TURSO_AUTH_TOKEN": "test-token",
    })
    assert settings.turso_database_url == "libsql://example.aws-ap-south-1.turso.io"
    assert settings.turso_auth_token == "test-token"
    assert settings.is_persistent
    assert "test-token" not in repr(settings)


@pytest.mark.parametrize("env", [
    {"TURSO_DATABASE_URL": "libsql://example.turso.io"},
    {"TURSO_AUTH_TOKEN": "test-token"},
    {"TURSO_DATABASE_URL": "https://example.turso.io", "TURSO_AUTH_TOKEN": "test-token"},
])
def test_invalid_turso_configuration_is_rejected(env):
    with pytest.raises(ConfigurationError, match="TURSO_DATABASE_URL"):
        Settings.from_env(env)


# ---------------------------------------------------------------- database backend selection
TURSO = {"TURSO_DATABASE_URL": "libsql://example.turso.io", "TURSO_AUTH_TOKEN": "test-token"}


@pytest.mark.parametrize("env, backend, persistent", [
    ({}, "sqlite", False),                                                     # nothing configured
    ({"AEGIS_DATABASE_PATH": "aegis.db"}, "sqlite", True),
    (TURSO, "turso", True),                                                    # unset: inferred
    ({**TURSO, "AEGIS_DATABASE_BACKEND": "turso"}, "turso", True),
    ({**TURSO, "AEGIS_DATABASE_BACKEND": " Turso "}, "turso", True),          # trimmed, any case
    ({**TURSO, "AEGIS_DATABASE_BACKEND": "sqlite"}, "sqlite", False),         # explicit beats credentials
    ({**TURSO, "AEGIS_DATABASE_BACKEND": "sqlite", "AEGIS_DATABASE_PATH": "aegis.db"}, "sqlite", True),
    ({"AEGIS_DATABASE_BACKEND": "sqlite"}, "sqlite", False),
])
def test_the_database_backend_is_chosen_explicitly_or_inferred(env, backend, persistent):
    settings = Settings.from_env(env)
    assert settings.database_backend_name == backend
    assert settings.uses_turso is (backend == "turso")
    assert settings.is_persistent is persistent


@pytest.mark.parametrize("env, message", [
    ({"AEGIS_DATABASE_BACKEND": "turso"}, "AEGIS_DATABASE_BACKEND=turso needs"),
    ({"AEGIS_DATABASE_BACKEND": "postgres", **TURSO}, "AEGIS_DATABASE_BACKEND must be one of sqlite, turso"),
    ({"AEGIS_DATABASE_BACKEND": "sqlite", "TURSO_AUTH_TOKEN": "t"}, "configured together"),
])
def test_an_invalid_database_backend_fails_loudly(env, message):
    with pytest.raises(ConfigurationError, match=message):
        Settings.from_env(env)


@pytest.mark.parametrize("url", [
    "libsql://example.turso.io?authToken=test-token",       # the token would be shown wherever the URL is
    "libsql://user:test-token@example.turso.io",
    "libsql://example.turso.io#test-token",
    "libsql://",
])
def test_a_turso_url_carrying_a_token_is_refused_without_echoing_it(url):
    with pytest.raises(ConfigurationError, match="TURSO_DATABASE_URL must") as raised:
        Settings.from_env({"TURSO_DATABASE_URL": url, "TURSO_AUTH_TOKEN": "t"})
    assert "test-token" not in str(raised.value)


def test_settings_built_directly_are_validated_too():
    with pytest.raises(ConfigurationError, match="AEGIS_DATABASE_BACKEND=turso needs"):
        Settings(database_backend="turso")
    with pytest.raises(ConfigurationError, match="configured together"):
        Settings(turso_database_url="libsql://example.turso.io")


def test_the_turso_token_never_appears_in_settings_repr_with_any_backend():
    for backend in ("turso", "sqlite"):
        settings = Settings.from_env({**TURSO, "AEGIS_DATABASE_BACKEND": backend})
        assert "test-token" not in repr(settings) and "test-token" not in str(settings)
