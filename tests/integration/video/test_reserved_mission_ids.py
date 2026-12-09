"""D10: a NEW mission may not use an ID that reads like an evidence ID; missions already
stored under such an ID stay valid and replayable."""
import pytest

from aegis.application.video import IngestOutcome
from aegis.bootstrap.container import build_video_intelligence
from aegis.core.exceptions import InvalidInputError
from aegis.domain.video import VideoMission


@pytest.fixture
def store():
    vi = build_video_intelligence(database_path=":memory:")
    yield vi
    vi.close()


def mission(mid: str) -> VideoMission:
    return VideoMission(mission_id=mid, mission_name="Night patrol", source_id="cam-1",
                        drone_id="drone-01", property_id="site-1")


@pytest.mark.parametrize("mid", ["AB-F000001", "AB-I001", "AB-T000002", "OBS-1", "AUD-4"])
def test_a_new_mission_with_a_reserved_id_is_refused_and_nothing_is_written(store, mid):
    with pytest.raises(InvalidInputError, match="choose another ID"):
        store.ingestion.create_mission(mission(mid))
    assert store.queries.list_missions().total == 0


def test_a_mission_already_stored_under_a_reserved_id_stays_valid(store):
    legacy = mission("OLD-F000001")
    store.ingestion._missions.add(legacy)          # stored before the rule existed
    assert store.ingestion.create_mission(legacy).outcome is IngestOutcome.DUPLICATE
    assert store.queries.get_mission("OLD-F000001").mission.mission_id == "OLD-F000001"


def test_ordinary_ids_are_unaffected(store):
    assert store.ingestion.create_mission(mission("MSN-2026-12-09-01")).outcome is IngestOutcome.INSERTED
