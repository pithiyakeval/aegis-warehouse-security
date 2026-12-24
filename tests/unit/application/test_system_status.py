"""Status probes report failures as ERROR with a reason and log them; they never swallow them silently."""
import logging

from aegis.application.system_status import ComponentState, declared, mission_state, probe
from aegis.core.exceptions import DatabaseUnavailableError
from aegis.domain.video import MissionStatus, VideoMission


def test_a_passing_probe_reports_its_state():
    s = probe("Store", lambda: (ComponentState.CONNECTED, "3 missions"))
    assert (s.state, s.detail, s.probed) == (ComponentState.CONNECTED, "3 missions", True)


def test_an_aegis_error_becomes_error_with_its_message(caplog):
    def check():
        raise DatabaseUnavailableError("The database is unavailable or busy.")
    with caplog.at_level(logging.WARNING):
        s = probe("Store", check)
    assert s.state is ComponentState.ERROR and "unavailable" in s.detail
    assert any(r.levelno == logging.WARNING for r in caplog.records)


def test_an_unexpected_error_is_reported_and_logged_with_traceback(caplog):
    def check():
        raise KeyError("boom")
    with caplog.at_level(logging.ERROR):
        s = probe("Store", check)
    assert s.state is ComponentState.ERROR and "KeyError" in s.detail
    assert any(r.exc_info for r in caplog.records)


def test_declared_status_is_marked_as_not_probed():
    assert declared("LLM", ComponentState.NOT_CONFIGURED, "none").probed is False


def test_mission_states_map_to_operational_words():
    m = VideoMission(mission_id="M1", mission_name="n", source_id="s", drone_id="d", property_id="p")
    assert mission_state(m) is ComponentState.PENDING
    from datetime import datetime
    running = m.start(datetime(2026, 12, 8, 1, 0))
    assert running.status is MissionStatus.PROCESSING and mission_state(running) is ComponentState.RUNNING
    assert mission_state(running.complete(datetime(2026, 12, 8, 2, 0))) is ComponentState.COMPLETED
    assert mission_state(running.fail(datetime(2026, 12, 8, 2, 0), "lost link")) is ComponentState.FAILED


# ---------------------------------------------------------------- analyst configuration (G3, 2026-12-16)
def _settings(**kw):
    from aegis.core.config import Settings
    return Settings(**kw)


def test_ollama_needs_no_key_and_has_no_fallback():
    from aegis.application.system_status import CredentialState, analyst_configuration
    a = analyst_configuration(_settings())
    assert (a.provider, a.enabled, a.fallback) == ("ollama", True, None)
    assert a.credential is CredentialState.OPTIONAL
    assert analyst_configuration(_settings(ollama_api_key="k" * 20)).credential is CredentialState.SET


def test_a_cloud_provider_reports_its_key_and_its_fallback_without_the_key():
    from aegis.application.system_status import CredentialState, analyst_configuration
    a = analyst_configuration(
        _settings(llm_provider="groq", groq_api_key="gsk_" + "x" * 30, llm_fallback="gemini"))
    assert (a.provider, a.model, a.credential) == ("groq", "openai/gpt-oss-20b", CredentialState.SET)
    assert a.fallback is not None
    assert (a.fallback.provider, a.fallback.credential) == ("gemini", CredentialState.NOT_SET)
    assert "gsk_" not in repr(a)


def test_no_fallback_when_it_is_off_or_names_the_primary():
    from aegis.application.system_status import analyst_configuration
    assert analyst_configuration(_settings(llm_provider="gemini", llm_fallback="none")).fallback is None
    assert analyst_configuration(_settings(llm_provider="gemini", llm_fallback="gemini")).fallback is None


def test_a_disabled_analyst_is_reported_as_disabled():
    from aegis.application.system_status import analyst_configuration
    a = analyst_configuration(_settings(llm_provider="none"))
    assert (a.enabled, a.provider, a.fallback) == (False, "none", None)


def test_declared_integrations_are_not_probes():
    from aegis.application.system_status import DECLARED_INTEGRATIONS
    assert {c.name for c in DECLARED_INTEGRATIONS} == {"Drone link", "Video / computer vision",
                                                      "External alert delivery"}
    assert all(not c.probed and c.state is ComponentState.OFFLINE for c in DECLARED_INTEGRATIONS)
