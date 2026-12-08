"""SQLite mission / frame / telemetry / correlation repositories."""
import sqlite3
import threading
from datetime import datetime, timedelta

import pytest

from aegis.core.exceptions import (
    ConcurrentUpdateError,
    DataIntegrityError,
    DuplicateRecordError,
    RecordNotFoundError,
)
from aegis.domain.telemetry import (
    CorrelationQuality,
    FrameTelemetryLink,
    TelemetryRecord,
    correlate_telemetry,
)
from aegis.domain.video import FrameStatus, MissionStatus, VideoFrame, VideoMission
from aegis.infrastructure.database.sqlite.database import SQLiteDatabase
from aegis.infrastructure.database.sqlite.video_repositories import (
    SQLiteCorrelationRepository,
    SQLiteMissionRepository,
    SQLiteTelemetryRepository,
    SQLiteVideoFrameRepository,
)

T0 = datetime(2026, 12, 8, 0, 30, 0)
TOL = timedelta(seconds=10)


class Repos:
    def __init__(self, path: str = ":memory:") -> None:
        self.db = SQLiteDatabase(path)
        self.missions = SQLiteMissionRepository(self.db)
        self.frames = SQLiteVideoFrameRepository(self.db)
        self.telemetry = SQLiteTelemetryRepository(self.db)
        self.correlations = SQLiteCorrelationRepository(self.db)

    def close(self) -> None:
        self.db.close()


@pytest.fixture
def repos():
    r = Repos()
    yield r
    r.close()


def mission(mid: str = "MSN-001", simulated: bool = False) -> VideoMission:
    return VideoMission(mission_id=mid, mission_name="Night patrol", source_id="cam-1", drone_id="drone-01",
                        property_id="site-1", simulated=simulated, metadata={"shift": "night", "crew": 2})


def running(repos: Repos, mid: str = "MSN-001", simulated: bool = False) -> VideoMission:
    m = mission(mid, simulated)
    repos.missions.add(m)
    started = m.start(T0)
    repos.missions.update(started, expected_status=MissionStatus.CREATED)
    return started


def frame(n: int, seconds: float = 0, mid: str = "MSN-001", loc: str | None = "Gate A",
          text: str = "A white van near the main gate") -> VideoFrame:
    return VideoFrame(mission_id=mid, frame_number=n, timestamp=T0 + timedelta(seconds=seconds),
                      description=text, source_id="cam-1", location_id=loc, metadata={"sampled": True})


def tel(seq: int, seconds: float = 0, mid: str = "MSN-001", **kw) -> TelemetryRecord:
    fields = {"mission_id": mid, "sequence": seq, "drone_id": "drone-01",
              "timestamp": T0 + timedelta(seconds=seconds), "latitude": 18.5301, "longitude": 73.8502,
              "altitude_m": 38.5, "heading_deg": 45.0, "speed_mps": 4.5, "battery_pct": 39.55,
              "location_id": "Gate A"} | kw
    return TelemetryRecord(**fields)


# ---- persistence and restart -------------------------------------------------

def test_mission_frames_telemetry_and_correlations_survive_a_restart(tmp_path):
    path = str(tmp_path / "aegis.db")
    first = Repos(path)
    m = running(first)
    f = frame(1, 0.123456)
    first.frames.add(f)
    t = tel(1, 0.123456)
    first.telemetry.add_many([t])
    link = FrameTelemetryLink(f.frame_id, m.mission_id,
                              correlate_telemetry(m.mission_id, f.timestamp, f.location_id, [t], TOL), 10.0)
    first.correlations.replace_for_mission(m.mission_id, [link])
    first.close()

    again = Repos(path)
    assert again.missions.get("MSN-001") == m.model_copy(update={"frame_count": 1})
    assert again.frames.get(f.frame_id) == f
    assert again.telemetry.get_many([t.telemetry_id]) == {t.telemetry_id: t}
    stored = again.correlations.for_frames([f.frame_id])[f.frame_id]
    assert stored.quality is CorrelationQuality.EXACT and stored.correlation.telemetry == t
    assert stored.correlated_at is not None and stored.correlated_at.tzinfo is not None   # system time, UTC
    again.close()


def test_site_local_timestamps_round_trip_exactly_and_stay_naive(repos):
    running(repos)
    f = frame(7, 59.999999)
    repos.frames.add(f)
    back = repos.frames.get(f.frame_id)
    assert back.timestamp == f.timestamp and back.timestamp.tzinfo is None
    assert repos.db.scalar("SELECT timestamp FROM video_frames") == "2026-12-08T00:30:59.999999"


def test_fixed_width_timestamps_sort_in_time_order(repos):
    running(repos)
    for n, s in ((1, 0), (2, 0.5), (3, 1)):                  # whole and fractional seconds mixed
        repos.frames.add(frame(n, s))
    page = repos.frames.search(mission_id="MSN-001", start=T0 + timedelta(seconds=0.25))
    assert [f.frame_number for f in page.items] == [2, 3]


def test_frame_count_is_derived_from_stored_frames(repos):
    running(repos)
    repos.frames.add(frame(1))
    repos.frames.add(frame(5, 2))
    assert repos.missions.get("MSN-001").frame_count == 2


# ---- duplicates, constraints, rollback --------------------------------------

def test_duplicate_mission_is_rejected_and_nothing_changes(repos):
    repos.missions.add(mission())
    with pytest.raises(DuplicateRecordError):
        repos.missions.add(mission().model_copy(update={"mission_name": "Other"}))
    assert repos.missions.get("MSN-001").mission_name == "Night patrol"


def test_duplicate_frame_number_is_rejected(repos):
    running(repos)
    repos.frames.add(frame(1))
    with pytest.raises(DuplicateRecordError):
        repos.frames.add(frame(1, 5, text="Something else"))
    assert repos.frames.get("MSN-001-F000001").description == "A white van near the main gate"


@pytest.mark.parametrize("add", [
    lambda r: r.frames.add(frame(1, mid="NOPE")),
    lambda r: r.telemetry.add_many([tel(1, mid="NOPE")]),
])
def test_records_for_an_unknown_mission_are_rejected_by_foreign_keys(repos, add):
    with pytest.raises(RecordNotFoundError):
        add(repos)


def test_telemetry_batch_is_all_or_nothing(repos):
    running(repos)
    repos.telemetry.add_many([tel(3, 60)])
    with pytest.raises(DuplicateRecordError):
        repos.telemetry.add_many([tel(1), tel(2, 30), tel(3, 60)])     # the third already exists
    assert repos.telemetry.count("MSN-001") == 1                       # 1 and 2 were rolled back


def test_database_refuses_a_missing_match_with_a_telemetry_reference(repos):
    running(repos)
    repos.frames.add(frame(1))
    repos.telemetry.add_many([tel(1)])
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"), repos.db.write() as tx:
        tx.execute("INSERT INTO frame_telemetry VALUES ('MSN-001-F000001', 'MSN-001', 'MSN-001-T000001',"
                   " 'MISSING', NULL, 0, 'x', 10, '2026-12-08T00:00:00+00:00')")


def test_database_refuses_a_frame_id_that_does_not_match_its_number(repos):
    running(repos)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"), repos.db.write() as tx:
        tx.execute("INSERT INTO video_frames(frame_id, mission_id, frame_number, timestamp, description,"
                   " source_id, processing_status, created_at) VALUES ('MSN-001-F000009', 'MSN-001', 1,"
                   " '2026-12-08T00:30:00.000000', 'x', 'cam-1', 'PENDING', 'now')")


def test_replacing_correlations_is_atomic(repos):
    running(repos)
    f = frame(1)
    repos.frames.add(f)
    good = FrameTelemetryLink(f.frame_id, "MSN-001", correlate_telemetry("MSN-001", T0, None, [], TOL), 10.0)
    repos.correlations.replace_for_mission("MSN-001", [good])
    ghost = FrameTelemetryLink("MSN-001-F000099", "MSN-001", good.correlation, 10.0)   # frame not stored
    with pytest.raises(RecordNotFoundError):
        repos.correlations.replace_for_mission("MSN-001", [good, ghost])
    assert repos.correlations.quality_counts("MSN-001")[CorrelationQuality.MISSING] == 1  # old result kept


# ---- lifecycle updates -------------------------------------------------------

def test_update_with_a_stale_status_is_refused(repos):
    started = running(repos)
    repos.missions.update(started.complete(T0 + timedelta(minutes=5)),
                          expected_status=MissionStatus.PROCESSING)
    with pytest.raises(ConcurrentUpdateError, match="COMPLETED"):
        repos.missions.update(started.fail(T0 + timedelta(minutes=6), "late"),
                              expected_status=MissionStatus.PROCESSING)
    assert repos.missions.get("MSN-001").status is MissionStatus.COMPLETED


def test_update_of_an_unknown_mission_is_reported(repos):
    with pytest.raises(RecordNotFoundError):
        repos.missions.update(mission("GHOST").start(T0), expected_status=MissionStatus.CREATED)


# ---- deleting demo data only -------------------------------------------------

def test_only_simulated_missions_can_be_deleted_and_deletion_cascades(repos):
    for mid, simulated in (("DEMO", True), ("REAL", False)):
        running(repos, mid, simulated)
        repos.frames.add(frame(1, mid=mid))
        repos.telemetry.add_many([tel(1, mid=mid)])
    assert repos.missions.delete_simulated("REAL") is False
    assert repos.missions.delete_simulated("DEMO") is True
    assert repos.missions.delete_simulated("DEMO") is False
    assert repos.missions.get("DEMO") is None and repos.frames.get("DEMO-F000001") is None
    assert repos.telemetry.count("DEMO") == 0
    assert repos.missions.get("REAL").frame_count == 1 and repos.telemetry.count("REAL") == 1


# ---- re-validation on read ---------------------------------------------------

@pytest.mark.parametrize("tamper, read", [
    ("UPDATE telemetry SET battery_pct = 150", lambda r: r.telemetry.for_mission("MSN-001")),
    ("UPDATE video_frames SET timestamp = '2026-12-08T00:30:00+05:30'",
     lambda r: r.frames.get("MSN-001-F000001")),
    ("UPDATE video_frames SET metadata = 'not json'", lambda r: r.frames.get("MSN-001-F000001")),
    ("UPDATE missions SET ended_at = '2026-12-07T00:00:00.000000'", lambda r: r.missions.get("MSN-001")),
])
def test_tampered_rows_are_reported_not_returned(repos, tamper, read):
    running(repos)
    repos.frames.add(frame(1))
    repos.telemetry.add_many([tel(1)])
    with repos.db.write() as tx:
        tx.execute(tamper)
    with pytest.raises(DataIntegrityError):
        read(repos)


# ---- search and pagination ---------------------------------------------------

@pytest.fixture
def searchable(repos):
    running(repos)
    rows = [(1, 0, "Gate A", "An unknown white van parked near the main gate"),
            (2, 60, "Gate B", "A person walking along the fence"),
            (3, 120, "Zone C", "Grain storage doors closed, 100% secure"),
            (4, 180, None, "A white VAN moving on the access road")]
    for n, s, loc, text in rows:
        repos.frames.add(frame(n, s, loc=loc, text=text))
    return repos


def test_search_by_location_time_and_text(searchable):
    s = searchable.frames
    assert [f.frame_number for f in s.search(location_id="Gate B").items] == [2]
    assert [f.frame_number for f in s.search(start=T0 + timedelta(seconds=60),
                                             end=T0 + timedelta(seconds=120)).items] == [2, 3]
    assert [f.frame_number for f in s.search(text="white van").items] == [1, 4]       # case-insensitive
    assert [f.frame_number for f in s.search(text="van", location_id="Gate A").items] == [1]


def test_search_text_wildcards_are_literal(searchable):
    assert [f.frame_number for f in searchable.frames.search(text="%").items] == [3]
    assert searchable.frames.search(text="_").total == 0


def test_pagination(searchable):
    first = searchable.frames.search(mission_id="MSN-001", limit=3)
    rest = searchable.frames.search(mission_id="MSN-001", limit=3, offset=3)
    assert (first.total, len(first.items), first.has_more) == (4, 3, True)
    assert ([f.frame_number for f in rest.items], rest.has_more) == ([4], False)
    with pytest.raises(ValueError):
        searchable.frames.search(limit=0)
    with pytest.raises(ValueError):
        searchable.frames.search(limit=5000)


def test_missions_are_listed_most_recently_started_first(repos):
    for mid, minutes in (("OLD", 0), ("NEW", 90)):
        m = mission(mid)
        repos.missions.add(m)
        repos.missions.update(m.start(T0 + timedelta(minutes=minutes)),
                              expected_status=MissionStatus.CREATED)
    repos.missions.add(mission("PLANNED"))
    page = repos.missions.list_page(limit=10)
    assert [m.mission_id for m in page.items] == ["NEW", "OLD", "PLANNED"] and page.total == 3


def test_frame_status_is_persisted(repos):
    running(repos)
    repos.frames.add(frame(1).with_status(FrameStatus.PROCESSED))
    assert repos.frames.get("MSN-001-F000001").processing_status is FrameStatus.PROCESSED


# ---- threads -----------------------------------------------------------------

def test_one_connection_is_safe_to_share_between_threads(tmp_path):
    repos = Repos(str(tmp_path / "threads.db"))
    running(repos)
    errors: list[BaseException] = []

    def write(worker: int) -> None:
        try:
            for i in range(25):
                seq = worker * 100 + i + 1
                repos.telemetry.add_many([tel(seq, seq)])
                repos.telemetry.count("MSN-001")
        except BaseException as exc:                          # pragma: no cover - reported below
            errors.append(exc)

    threads = [threading.Thread(target=write, args=(w,)) for w in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == [] and repos.telemetry.count("MSN-001") == 200
    repos.close()


def test_separate_connections_to_one_file_can_write_concurrently(tmp_path):
    path = str(tmp_path / "multi.db")
    setup = Repos(path)
    running(setup)
    setup.close()
    errors: list[BaseException] = []

    def write(worker: int) -> None:
        own = Repos(path)
        try:
            own.telemetry.add_many([tel(worker * 100 + i + 1, i) for i in range(20)])
        except BaseException as exc:                          # pragma: no cover - reported below
            errors.append(exc)
        finally:
            own.close()

    threads = [threading.Thread(target=write, args=(w,)) for w in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    check = Repos(path)
    assert errors == [] and check.telemetry.count("MSN-001") == 80
    check.close()
