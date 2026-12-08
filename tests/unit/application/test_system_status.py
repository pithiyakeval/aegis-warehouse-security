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
