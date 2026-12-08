"""Video missions and frames: lifecycle, stable IDs, sequencing and input validation."""
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from aegis.core.exceptions import AegisError, InvalidFrameError, InvalidStateTransitionError
from aegis.domain.video import (
    MAX_DESCRIPTION_CHARS,
    FrameStatus,
    MissionStatus,
    VideoFrame,
    VideoMission,
    accept_frame,
    frame_id_for,
)

T0 = datetime(2026, 12, 6, 9, 0)


def mission(**overrides) -> VideoMission:
    fields = {"mission_id": "MSN-001", "mission_name": "Night patrol", "source_id": "cam-1",
              "drone_id": "drone-01", "property_id": "warehouse-1"} | overrides
    return VideoMission(**fields)


def frame(n: int, at: datetime = T0, **overrides) -> VideoFrame:
    fields = {"mission_id": "MSN-001", "frame_number": n, "timestamp": at,
              "description": "A blue pickup truck enters the main gate", "source_id": "cam-1"} | overrides
    return VideoFrame(**fields)


# ---- mission lifecycle -------------------------------------------------------

def test_new_mission_is_created_and_empty():
    m = mission()
    assert m.status is MissionStatus.CREATED
    assert (m.started_at, m.ended_at, m.frame_count, m.duration) == (None, None, 0, None)


def test_mission_runs_created_processing_completed():
    m = mission().start(T0)
    assert m.status is MissionStatus.PROCESSING and m.started_at == T0
    done = m.complete(T0 + timedelta(minutes=42))
    assert done.status is MissionStatus.COMPLETED
    assert done.duration == timedelta(minutes=42)
    assert m.status is MissionStatus.PROCESSING          # immutable: the original is unchanged


@pytest.mark.parametrize("make", [
    lambda: mission().fail(T0, "Video link lost before take-off"),
    lambda: mission().start(T0).fail(T0 + timedelta(minutes=5), "Battery fault"),
])
def test_mission_can_fail_from_created_or_processing(make):
    m = make()
    assert m.status is MissionStatus.FAILED and m.failure_reason and m.ended_at


@pytest.mark.parametrize("move", [
    lambda: mission().complete(T0),                                          # never started
    lambda: mission().start(T0).start(T0),                                   # already running
    lambda: mission().start(T0).complete(T0).start(T0),                      # terminal
    lambda: mission().start(T0).complete(T0).fail(T0, "late"),               # terminal
    lambda: mission().fail(T0, "x").start(T0),                               # terminal
])
def test_invalid_transitions_are_refused(move):
    with pytest.raises(InvalidStateTransitionError) as err:
        move()
    assert isinstance(err.value, AegisError) and "cannot move from" in str(err.value)


def test_mission_cannot_end_before_it_starts():
    with pytest.raises(ValidationError, match="end before it starts"):
        mission().start(T0).complete(T0 - timedelta(seconds=1))


def test_failure_needs_a_reason():
    with pytest.raises(ValidationError, match="when and why"):
        mission().start(T0).fail(T0, "")


@pytest.mark.parametrize("bad", ["", "has space", "semi;colon", "../etc", "x" * 65])
def test_mission_ids_use_a_safe_alphabet(bad):
    with pytest.raises(ValidationError):
        mission(mission_id=bad)


def test_inconsistent_mission_state_cannot_be_constructed():
    with pytest.raises(ValidationError):
        mission(status=MissionStatus.COMPLETED)                 # no start/end times
    with pytest.raises(ValidationError):
        mission(frame_count=3)                                  # CREATED with frames


def test_timezone_aware_times_are_rejected():
    with pytest.raises(ValidationError, match="naive site-local"):
        mission().start(datetime(2026, 12, 6, 9, 0, tzinfo=UTC))


# ---- frames ------------------------------------------------------------------

def test_frame_id_is_stable_and_derived_from_mission_and_number():
    f = frame(12)
    assert f.frame_id == "MSN-001-F000012" == frame_id_for("MSN-001", 12)
    assert frame(12).frame_id == f.frame_id                      # re-ingestion gives the same id
    assert f.model_dump()["frame_id"] == f.frame_id              # serialised with the record


def test_frame_ids_differ_across_missions_and_numbers():
    ids = {frame(1).frame_id, frame(2).frame_id, frame(1, mission_id="MSN-002").frame_id}
    assert len(ids) == 3


def test_new_frame_is_pending_and_status_changes_return_a_copy():
    f = frame(1)
    assert f.processing_status is FrameStatus.PENDING
    done = f.with_status(FrameStatus.PROCESSED)
    assert done.processing_status is FrameStatus.PROCESSED and f.processing_status is FrameStatus.PENDING
    assert done.frame_id == f.frame_id


@pytest.mark.parametrize("overrides, message", [
    ({"frame_number": 0}, "greater than or equal to 1"),
    ({"description": "   "}, "at least 1 character"),
    ({"description": "x" * (MAX_DESCRIPTION_CHARS + 1)}, "at most"),
    ({"image_reference": "data:image/png;base64,iVBORw0KGgo="}, "not embedded image data"),
    ({"timestamp": datetime(2026, 12, 6, 9, 0, tzinfo=UTC)}, "naive site-local"),
])
def test_invalid_frames_are_rejected(overrides, message):
    with pytest.raises(ValidationError, match=message):
        frame(1, **overrides)


def test_optional_frame_fields_normalise_blanks_to_unknown():
    f = frame(1, location_id="  ", image_reference="  ")
    assert f.location_id is None and f.image_reference is None
    g = frame(1, location_id=" Gate A ", image_reference=" frames/msn-001/000001.jpg ")
    assert g.location_id == "Gate A" and g.image_reference == "frames/msn-001/000001.jpg"


# ---- frame sequencing --------------------------------------------------------

def test_accept_frame_counts_frames_in_order():
    m = mission().start(T0)
    m = accept_frame(m, None, frame(1, T0))
    m = accept_frame(m, frame(1, T0), frame(2, T0 + timedelta(seconds=5)))
    assert m.frame_count == 2


def test_gaps_in_frame_numbers_are_allowed_and_equal_timestamps_too():
    m = accept_frame(mission().start(T0), frame(1, T0), frame(5, T0))
    assert m.frame_count == 1


@pytest.mark.parametrize("previous, new, message", [
    (frame(3, T0), frame(3, T0 + timedelta(seconds=1)), "must be greater"),       # duplicate number
    (frame(3, T0), frame(2, T0 + timedelta(seconds=1)), "must be greater"),       # going backwards
    (frame(3, T0 + timedelta(seconds=9)), frame(4, T0), "earlier than the previous"),
    (None, frame(1, T0 - timedelta(seconds=1)), "before the mission started"),
    (None, frame(1, mission_id="MSN-999"), "belongs to mission MSN-999"),
])
def test_out_of_sequence_frames_are_rejected(previous, new, message):
    with pytest.raises(InvalidFrameError, match=message):
        accept_frame(mission().start(T0), previous, new)


@pytest.mark.parametrize("state", [
    lambda: mission(),                                                    # not started
    lambda: mission().start(T0).complete(T0 + timedelta(hours=1)),        # finished
])
def test_frames_are_only_accepted_while_processing(state):
    with pytest.raises(InvalidFrameError, match="only accepted while it is PROCESSING"):
        accept_frame(state(), None, frame(1))
