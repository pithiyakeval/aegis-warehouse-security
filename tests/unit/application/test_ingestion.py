"""Observation validation moved from the dashboard into the application layer."""
from datetime import datetime

import pytest

from aegis.application.ingestion import validate_observation
from aegis.bootstrap.container import build_pipeline
from aegis.core.exceptions import AegisError, InvalidObservationError, ObservationOutOfOrderError
from aegis.domain.observations import Observation


def obs(day_time: str, text: str = "A blue truck entering") -> Observation:
    return Observation(timestamp=datetime.fromisoformat(day_time), drone_location="Gate B",
                       altitude_m=20, battery_pct=90, camera_text=text)


@pytest.mark.parametrize("text", ["", "   "])
def test_blank_observation_is_rejected(text):
    with pytest.raises(InvalidObservationError, match="Describe what the camera sees"):
        validate_observation(obs("2026-12-06 09:00", text), None)


def test_older_observation_is_rejected_with_a_readable_message():
    with pytest.raises(ObservationOutOfOrderError, match="Last frame was 06 Dec 09:00") as err:
        validate_observation(obs("2026-12-06 08:59"), datetime(2026, 12, 6, 9, 0))
    assert isinstance(err.value, AegisError)


def test_same_timestamp_is_allowed():
    validate_observation(obs("2026-12-06 09:00"), datetime(2026, 12, 6, 9, 0))


def test_pipeline_rejects_out_of_order_without_storing_anything():
    pipeline = build_pipeline()
    pipeline.process(obs("2026-12-06 09:00"))
    with pytest.raises(ObservationOutOfOrderError):
        pipeline.process(obs("2026-12-06 08:00"))
    assert len(pipeline.frames) == 1
    assert len(pipeline.observations.frames()) == 1


def test_close_releases_the_repository():
    import sqlite3
    pipeline = build_pipeline()
    pipeline.close()
    with pytest.raises(sqlite3.ProgrammingError):
        pipeline.observations.frames()
