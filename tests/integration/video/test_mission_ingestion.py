"""Mission ingestion use cases over real (in-memory) SQLite: lifecycle, replay policy,
frame and telemetry ingestion, correlation, demo removal."""
import random
from datetime import datetime, timedelta

import pytest

from aegis.application.video import IngestOutcome, nearby_telemetry
from aegis.bootstrap.container import build_video_intelligence
from aegis.core.exceptions import (
    ConflictingRecordError,
    InvalidFrameError,
    InvalidStateTransitionError,
    InvalidTelemetryError,
    ProtectedRecordError,
    RecordNotFoundError,
)
from aegis.domain.telemetry import CorrelationQuality, TelemetryRecord, correlate_telemetry
from aegis.domain.video import FrameStatus, MissionRecording, MissionStatus, VideoFrame, VideoMission

T0 = datetime(2026, 12, 8, 0, 30, 0)
TOL = timedelta(seconds=10)


@pytest.fixture
def store():
    vi = build_video_intelligence(database_path=":memory:")
    yield vi
    vi.close()


def mission(mid: str = "MSN-001", **kw) -> VideoMission:
    fields = {"mission_id": mid, "mission_name": "Night patrol", "source_id": "cam-1",
              "drone_id": "drone-01", "property_id": "site-1"} | kw
    return VideoMission(**fields)


def frame(n: int, seconds: float = 0, mid: str = "MSN-001", loc: str | None = "Gate A",
          text: str = "A white van near the main gate", **kw) -> VideoFrame:
    return VideoFrame(mission_id=mid, frame_number=n, timestamp=T0 + timedelta(seconds=seconds),
                      description=text, source_id="cam-1", location_id=loc, **kw)


def tel(seq: int, seconds: float = 0, mid: str = "MSN-001", **kw) -> TelemetryRecord:
    fields = {"mission_id": mid, "sequence": seq, "drone_id": "drone-01",
              "timestamp": T0 + timedelta(seconds=seconds), "battery_pct": 50.0, "location_id": "Gate A"} | kw
    return TelemetryRecord(**fields)


def started(store, mid: str = "MSN-001") -> VideoMission:
    store.ingestion.create_mission(mission(mid))
    return store.ingestion.start_mission(mid, T0)


# ---- mission creation and lifecycle -----------------------------------------

def test_create_is_idempotent_for_the_same_mission(store):
    assert store.ingestion.create_mission(mission()).outcome is IngestOutcome.INSERTED
    assert store.ingestion.create_mission(mission()).outcome is IngestOutcome.DUPLICATE
    assert store.queries.list_missions().total == 1


def test_create_with_a_reused_id_and_different_details_is_a_conflict(store):
    store.ingestion.create_mission(mission())
    with pytest.raises(ConflictingRecordError, match="different details"):
        store.ingestion.create_mission(mission(drone_id="drone-99"))
    assert store.queries.get_mission("MSN-001").mission.drone_id == "drone-01"


def test_new_missions_must_start_in_created(store):
    with pytest.raises(InvalidStateTransitionError):
        store.ingestion.create_mission(mission().start(T0))


def test_lifecycle_is_persisted(store):
    started(store)
    assert store.queries.get_mission("MSN-001").mission.status is MissionStatus.PROCESSING
    store.ingestion.complete_mission("MSN-001", T0 + timedelta(minutes=20))
    m = store.queries.get_mission("MSN-001").mission
    assert m.status is MissionStatus.COMPLETED and m.duration == timedelta(minutes=20)


def test_lifecycle_steps_can_be_replayed_with_the_same_time(store):
    started(store)
    end = T0 + timedelta(minutes=5)
    store.ingestion.complete_mission("MSN-001", end)
    assert store.ingestion.start_mission("MSN-001", T0).status is MissionStatus.COMPLETED     # no-op
    assert store.ingestion.complete_mission("MSN-001", end).ended_at == end                  # no-op


@pytest.mark.parametrize("step", [
    lambda s: s.ingestion.start_mission("MSN-001", T0 + timedelta(minutes=1)),   # different start
    lambda s: s.ingestion.complete_mission("MSN-001", T0 + timedelta(minutes=9)),
    lambda s: s.ingestion.fail_mission("MSN-001", T0, "too late"),
])
def test_invalid_transitions_are_refused_and_nothing_changes(store, step):
    started(store)
    store.ingestion.complete_mission("MSN-001", T0 + timedelta(minutes=5))
    with pytest.raises(InvalidStateTransitionError):
        step(store)
    assert store.queries.get_mission("MSN-001").mission.ended_at == T0 + timedelta(minutes=5)


def test_mission_cannot_end_before_its_last_frame(store):
    started(store)
    store.ingestion.ingest_frame(frame(1, 120))
    with pytest.raises(InvalidFrameError, match="last frame"):
        store.ingestion.complete_mission("MSN-001", T0 + timedelta(seconds=60))
    assert store.queries.get_mission("MSN-001").mission.status is MissionStatus.PROCESSING


def test_failure_is_recorded_with_its_reason(store):
    started(store)
    store.ingestion.fail_mission("MSN-001", T0 + timedelta(minutes=3), "Video link lost")
    m = store.queries.get_mission("MSN-001").mission
    assert (m.status, m.failure_reason) == (MissionStatus.FAILED, "Video link lost")


def test_unknown_missions_are_reported(store):
    with pytest.raises(RecordNotFoundError):
        store.ingestion.start_mission("GHOST", T0)
    with pytest.raises(RecordNotFoundError):
        store.ingestion.ingest_frame(frame(1, mid="GHOST"))
    with pytest.raises(RecordNotFoundError):
        store.ingestion.ingest_telemetry("GHOST", [])


# ---- frames ------------------------------------------------------------------

def test_frames_are_ingested_and_replays_are_not_duplicated(store):
    started(store)
    assert store.ingestion.ingest_frame(frame(1)).outcome is IngestOutcome.INSERTED
    assert store.ingestion.ingest_frame(frame(1)).outcome is IngestOutcome.DUPLICATE
    assert store.queries.get_mission("MSN-001").mission.frame_count == 1


def test_identical_replay_is_accepted_after_the_mission_completed(store):
    started(store)
    store.ingestion.ingest_frame(frame(1))
    store.ingestion.complete_mission("MSN-001", T0 + timedelta(minutes=1))
    assert store.ingestion.ingest_frame(frame(1)).outcome is IngestOutcome.DUPLICATE
    with pytest.raises(InvalidFrameError, match="PROCESSING"):          # but no new frames
        store.ingestion.ingest_frame(frame(2, 30))


def test_conflicting_duplicate_frame_is_rejected_and_the_original_kept(store):
    started(store)
    store.ingestion.ingest_frame(frame(1))
    with pytest.raises(ConflictingRecordError, match="different content"):
        store.ingestion.ingest_frame(frame(1, text="A red truck at the main gate"))
    assert store.queries.get_frame("MSN-001-F000001").frame.description == "A white van near the main gate"


def test_processing_status_is_not_frame_content(store):
    started(store)
    store.ingestion.ingest_frame(frame(1, processing_status=FrameStatus.PROCESSED))
    assert store.ingestion.ingest_frame(frame(1)).outcome is IngestOutcome.DUPLICATE


@pytest.mark.parametrize("bad, message", [
    (frame(2, 30), "must be greater"),                  # number not after frame 3
    (frame(4, 5), "earlier than the previous"),
])
def test_out_of_sequence_frames_are_rejected(store, bad, message):
    started(store)
    store.ingestion.ingest_frame(frame(3, 10))
    with pytest.raises(InvalidFrameError, match=message):
        store.ingestion.ingest_frame(bad)


def test_frames_need_a_running_mission(store):
    store.ingestion.create_mission(mission())
    with pytest.raises(InvalidFrameError, match="PROCESSING"):
        store.ingestion.ingest_frame(frame(1))


# ---- telemetry ---------------------------------------------------------------

def test_telemetry_is_ingested_and_replays_are_skipped(store):
    started(store)
    first = store.ingestion.ingest_telemetry("MSN-001", [tel(1), tel(2, 30)])
    again = store.ingestion.ingest_telemetry("MSN-001", [tel(1), tel(2, 30), tel(3, 60)])
    assert (first.inserted, first.duplicates) == (2, 0)
    assert (again.inserted, again.duplicates) == (1, 2)
    assert store.queries.get_mission("MSN-001").telemetry_count == 3


@pytest.mark.parametrize("record, message", [
    (tel(1, mid="MSN-002"), "belongs to mission MSN-002"),
    (tel(1, drone_id="drone-77"), "flown by drone-01"),
])
def test_telemetry_from_another_mission_or_drone_is_rejected(store, record, message):
    started(store)
    store.ingestion.create_mission(mission("MSN-002"))
    with pytest.raises(InvalidTelemetryError, match=message):
        store.ingestion.ingest_telemetry("MSN-001", [record])
    assert store.queries.get_mission("MSN-001").telemetry_count == 0


def test_conflicting_telemetry_rejects_the_whole_batch(store):
    started(store)
    store.ingestion.ingest_telemetry("MSN-001", [tel(2, 30)])
    with pytest.raises(ConflictingRecordError):
        store.ingestion.ingest_telemetry("MSN-001", [tel(1), tel(2, 30, battery_pct=10.0)])
    assert store.queries.get_mission("MSN-001").telemetry_count == 1             # tel(1) not written


def test_conflicting_values_inside_one_batch_are_rejected(store):
    started(store)
    with pytest.raises(ConflictingRecordError, match="twice in the batch"):
        store.ingestion.ingest_telemetry("MSN-001", [tel(1), tel(1, battery_pct=1.0)])


# ---- correlation -------------------------------------------------------------

def correlate(store, frames, telemetry, tolerance=TOL):
    started(store)
    for f in frames:
        store.ingestion.ingest_frame(f)
    store.ingestion.ingest_telemetry("MSN-001", telemetry)
    report = store.ingestion.correlate_mission("MSN-001", tolerance)
    views = store.queries.search_frames(mission_id="MSN-001").items
    return report, {v.frame.frame_number: v.link for v in views}


def test_exact_approximate_and_missing_are_stored(store):
    report, links = correlate(store, [frame(1, 0), frame(2, 37), frame(3, 300)],
                              [tel(1, 0), tel(2, 30)])
    assert links[1].quality is CorrelationQuality.EXACT and links[1].correlation.offset_seconds == 0
    assert links[2].quality is CorrelationQuality.APPROXIMATE
    assert links[2].correlation.telemetry_id == "MSN-001-T000002"
    assert links[2].correlation.offset_seconds == -7
    assert links[3].quality is CorrelationQuality.MISSING
    assert links[3].correlation.telemetry is None and links[3].correlation.offset_seconds is None
    assert report.counts == {CorrelationQuality.EXACT: 1, CorrelationQuality.APPROXIMATE: 1,
                             CorrelationQuality.MISSING: 1}


@pytest.mark.parametrize("gap, quality", [
    (timedelta(seconds=10), CorrelationQuality.APPROXIMATE),                     # boundary is inclusive
    (timedelta(seconds=10, microseconds=1), CorrelationQuality.MISSING),
])
def test_tolerance_boundary(store, gap, quality):
    _, links = correlate(store, [frame(1, gap.total_seconds())], [tel(1, 0)])
    assert links[1].quality is quality


def test_configured_tolerance_is_used_and_recorded(store):
    _, links = correlate(store, [frame(1, 25)], [tel(1, 0)], tolerance=timedelta(seconds=30))
    assert links[1].quality is CorrelationQuality.APPROXIMATE and links[1].tolerance_seconds == 30


def test_location_conflict_is_flagged_not_resolved(store):
    report, links = correlate(store, [frame(1, 0, loc="Zone D")], [tel(1, 0, location_id="Zone C")])
    link = links[1]
    assert link.correlation.location_conflict and report.location_conflicts == 1
    assert "Frame says Zone D, telemetry says Zone C" in link.correlation.note
    assert store.queries.get_frame(link.frame_id).frame.location_id == "Zone D"     # frame unchanged


def test_missing_frame_location_is_not_a_conflict(store):
    _, links = correlate(store, [frame(1, 0, loc=None)], [tel(1, 0)])
    assert links[1].quality is CorrelationQuality.EXACT and not links[1].correlation.location_conflict


def test_telemetry_of_another_mission_is_never_attached(store):
    store.ingestion.create_mission(mission("MSN-002"))
    store.ingestion.start_mission("MSN-002", T0)
    store.ingestion.ingest_telemetry("MSN-002", [tel(1, 0, mid="MSN-002")])      # same instant, other mission
    _, links = correlate(store, [frame(1, 0)], [])
    assert links[1].quality is CorrelationQuality.MISSING


def test_correlation_is_repeatable_and_rerun_replaces_results(store):
    first, _ = correlate(store, [frame(1, 0), frame(2, 100)], [tel(1, 0)])
    again = store.ingestion.correlate_mission("MSN-001", TOL)
    assert first.counts == again.counts
    store.ingestion.ingest_telemetry("MSN-001", [tel(5, 100)])                     # late-arriving telemetry
    store.ingestion.correlate_mission("MSN-001", TOL)
    view = store.queries.get_frame("MSN-001-F000002")
    assert view.link.quality is CorrelationQuality.EXACT
    assert store.queries.get_mission("MSN-001").correlated_frames == 2


def test_binary_search_gives_the_same_result_as_checking_every_record():
    rng = random.Random(7)
    records = sorted((tel(i + 1, rng.uniform(0, 600)) for i in range(80)),
                     key=lambda r: (r.timestamp, r.sequence))
    same_instant = (records[10].timestamp - T0).total_seconds()
    records.append(tel(99, same_instant))                       # two records at one instant: tie-break
    records.sort(key=lambda r: (r.timestamp, r.sequence))
    times = [r.timestamp for r in records]
    for _ in range(300):
        at = T0 + timedelta(seconds=rng.uniform(-60, 660))
        full = correlate_telemetry("MSN-001", at, "Gate A", records, TOL)
        fast = correlate_telemetry("MSN-001", at, "Gate A", nearby_telemetry(records, times, at, TOL), TOL)
        assert fast == full


# ---- removing demo data ------------------------------------------------------

def test_only_simulated_missions_can_be_removed(store):
    store.ingestion.create_mission(mission("REAL"))
    store.ingestion.create_mission(mission("DEMO", simulated=True))
    with pytest.raises(ProtectedRecordError):
        store.ingestion.remove_simulated_mission("REAL")
    assert store.ingestion.remove_simulated_mission("DEMO") is True
    assert store.ingestion.remove_simulated_mission("DEMO") is False
    assert [m.mission_id for m in store.queries.list_missions().items] == ["REAL"]


# ---- importing a recording ---------------------------------------------------

def recording() -> MissionRecording:
    return MissionRecording(mission=mission(), started_at=T0, ended_at=T0 + timedelta(minutes=5),
                            frames=[frame(n, n * 10) for n in range(1, 6)],
                            telemetry=[tel(n, n * 10) for n in range(1, 6)])


def test_import_is_repeatable(store):
    first = store.ingestion.import_recording(recording(), TOL)
    second = store.ingestion.import_recording(recording(), TOL)
    assert first.frames[IngestOutcome.INSERTED] == 5 and first.telemetry.inserted == 5
    assert second.frames[IngestOutcome.DUPLICATE] == 5 and second.telemetry.inserted == 0
    assert second.mission == first.mission and second.correlation.counts == first.correlation.counts


def test_an_interrupted_import_resumes_without_duplicates(store):
    started(store)
    for f in recording().frames[:2]:
        store.ingestion.ingest_frame(f)
    report = store.ingestion.import_recording(recording(), TOL)
    assert report.frames == {IngestOutcome.DUPLICATE: 2, IngestOutcome.INSERTED: 3}
    assert report.mission.status is MissionStatus.COMPLETED and report.mission.frame_count == 5
