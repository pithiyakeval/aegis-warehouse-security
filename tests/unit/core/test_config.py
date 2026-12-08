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
