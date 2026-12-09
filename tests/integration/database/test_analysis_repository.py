"""SQLite storage of mission analyses: atomic writes, enforced keys, validated reads, concurrency."""
import sqlite3
import threading
from contextlib import closing
from datetime import datetime, timedelta

import pytest

from aegis.application.mission_analysis import AnalysisOutcome
from aegis.bootstrap.container import DEMO_MISSION_ID, build_mission_analysis, build_video_intelligence
from aegis.core.exceptions import ConflictingRecordError, DataIntegrityError, DuplicateRecordError
from aegis.domain.security_rules.entities import RuleConfig
from aegis.domain.telemetry import TelemetryRecord
from aegis.domain.video import VideoFrame, VideoMission
from aegis.infrastructure.database.sqlite import analysis_repository
from aegis.infrastructure.database.sqlite.analysis_repository import SQLiteMissionAnalysisRepository

TABLES = ("mission_analyses", "analysed_frames", "frame_detections", "rule_hits", "mission_incidents",
          "incident_evidence")
OTHER = "MSN-B"
NIGHT = datetime(2026, 12, 8, 1, 0)


def add_small_mission(store) -> None:
    """Two night frames of an unknown vehicle at Gate A, with exact telemetry: rule 3 twice, one incident."""
    ing = store.ingestion
    ing.create_mission(VideoMission(mission_id=OTHER, mission_name="Test patrol", source_id="cam-1",
                                    drone_id="d1", property_id="p1"))
    ing.start_mission(OTHER, NIGHT)
    for n in (1, 2):
        ing.ingest_frame(VideoFrame(mission_id=OTHER, frame_number=n, timestamp=NIGHT + timedelta(minutes=n),
                                    description="An unknown vehicle parked at the gate.", source_id="cam-1",
                                    location_id="Gate A"))
    ing.ingest_telemetry(OTHER, [TelemetryRecord(mission_id=OTHER, sequence=n, drone_id="d1",
                                                 timestamp=NIGHT + timedelta(minutes=n), battery_pct=80.0,
                                                 altitude_m=30.0, location_id="Gate A") for n in (1, 2)])
    ing.complete_mission(OTHER, NIGHT + timedelta(minutes=3))
    ing.correlate_mission(OTHER, timedelta(seconds=10))


@pytest.fixture
def path(tmp_path):
    p = str(tmp_path / "aegis.db")
    vi = build_video_intelligence(database_path=p)
    vi.load_demo_mission()
    add_small_mission(vi)
    vi.close()
    return p


@pytest.fixture
def store(path):
    vi = build_video_intelligence(database_path=path)
    yield vi
    vi.close()


def repo(store) -> SQLiteMissionAnalysisRepository:
    return SQLiteMissionAnalysisRepository(store._database)


def counts(path) -> dict[str, int]:
    with closing(sqlite3.connect(path)) as c:
        return {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLES}


EMPTY = dict.fromkeys(TABLES, 0)


def raw(path) -> sqlite3.Connection:
    c = sqlite3.connect(path, isolation_level=None)
    c.execute("PRAGMA foreign_keys = ON")
    return c


# ---------------------------------------------------------------- write and read back
def test_analysis_round_trips_exactly(store, path):
    result = build_mission_analysis(store).analyse(DEMO_MISSION_ID)
    assert result.outcome is AnalysisOutcome.CREATED
    stored = repo(store).get(DEMO_MISSION_ID)
    assert stored == result.analysis
    assert stored.analysed_at is not None and stored.analysed_at.utcoffset() == timedelta(0)
    assert counts(path) == {"mission_analyses": 1, "analysed_frames": 24,
                            "frame_detections": stored.detection_count, "rule_hits": 5,
                            "mission_incidents": 3, "incident_evidence": 5}
    assert repo(store).get("NO-SUCH-MISSION") is None


def test_storing_a_second_analysis_of_a_mission_is_refused(store, path):
    analysis = build_mission_analysis(store).analyse(DEMO_MISSION_ID).analysis
    before = counts(path)
    with pytest.raises(DuplicateRecordError, match="already has a stored analysis"):
        repo(store).add(analysis)
    assert counts(path) == before


# ---------------------------------------------------------------- one transaction
@pytest.mark.parametrize("table", TABLES)
def test_a_failure_part_way_through_the_write_leaves_nothing(store, path, table):
    """A database-level failure on any table's insert rolls back every table, including earlier ones."""
    with closing(raw(path)) as c:
        c.execute(f"CREATE TRIGGER fail_{table} BEFORE INSERT ON {table}"
                  " BEGIN SELECT RAISE(ABORT, 'forced failure'); END")
    with pytest.raises(DataIntegrityError, match="forced failure"):
        build_mission_analysis(store).analyse(DEMO_MISSION_ID)
    assert counts(path) == EMPTY
    with closing(raw(path)) as c:
        c.execute(f"DROP TRIGGER fail_{table}")
    assert build_mission_analysis(store).analyse(DEMO_MISSION_ID).outcome is AnalysisOutcome.CREATED


def test_a_crash_in_the_middle_of_the_transaction_leaves_nothing(store, path, monkeypatch):
    """A Python-level failure after the analysis row and all frames were inserted, before the incidents."""
    real, calls = analysis_repository._json, []

    def crash_on_incidents(value):
        calls.append(value)
        if len(calls) > 1 + 24:                    # settings + 24 frames written; now the incidents
            raise RuntimeError("process killed mid-write")
        return real(value)

    monkeypatch.setattr(analysis_repository, "_json", crash_on_incidents)
    with pytest.raises(RuntimeError, match="killed mid-write"):
        build_mission_analysis(store).analyse(DEMO_MISSION_ID)
    assert len(calls) == 26 and counts(path) == EMPTY
    monkeypatch.undo()
    assert build_mission_analysis(store).analyse(DEMO_MISSION_ID).outcome is AnalysisOutcome.CREATED


# ---------------------------------------------------------------- keys and constraints in the database
@pytest.fixture
def analysed(store, path):
    build_mission_analysis(store).analyse(DEMO_MISSION_ID)
    build_mission_analysis(store).analyse(OTHER)
    return path


HIT = ("INSERT INTO rule_hits VALUES (?, ?, ?, ?, 3, 'Unknown vehicle after hours', 'HIGH', 't', 'r', 'x',"
       " 'vehicle_unknown:Gate A', 'Gate A', '2026-12-08T01:01:00.000000')")


@pytest.mark.parametrize(("setup", "statement", "args", "error"), [
    pytest.param((), HIT, ("MSN-B-F000009-H01", "MSN-B-F000009", OTHER, 1), "FOREIGN KEY",
                 id="hit on a frame that was not analysed"),
    pytest.param((), HIT, ("MSN-B-F000001-H02", "MSN-B-F000001", DEMO_MISSION_ID, 2), "FOREIGN KEY",
                 id="hit filed under another mission"),
    pytest.param((), HIT, ("MSN-B-F000001-H07", "MSN-B-F000001", OTHER, 2), "CHECK",
                 id="hit ID not derived from frame and ordinal"),
    pytest.param(("DELETE FROM incident_evidence WHERE hit_id = 'MSN-B-F000002-H01'",),
                 "INSERT INTO incident_evidence VALUES (?, ?, ?, 9)",
                 (f"{DEMO_MISSION_ID}-I001", "MSN-B-F000002-H01", DEMO_MISSION_ID), "FOREIGN KEY",
                 id="evidence from another mission's hit"),
    pytest.param(("DELETE FROM incident_evidence WHERE hit_id = 'MSN-B-F000002-H01'",),
                 "INSERT INTO incident_evidence VALUES (?, ?, ?, 9)",
                 (f"{DEMO_MISSION_ID}-I001", "MSN-B-F000002-H01", OTHER), "FOREIGN KEY",
                 id="evidence for another mission's incident"),
    pytest.param((), "INSERT INTO incident_evidence VALUES (?, ?, ?, 9)",
                 ("MSN-B-I001", "MSN-B-F000002-H01", OTHER), "UNIQUE",
                 id="a hit already evidence of an incident"),
    pytest.param((), "INSERT INTO mission_incidents VALUES (?, ?, 2, 'k', 'Gate A', 'HIGH', 't', 'r', 'x',"
                 " '2026-12-08T01:01:00', '2026-12-08T01:01:00', 'OPEN', NULL, '[3]')",
                 ("MSN-B-I007", OTHER), "CHECK", id="incident ID not derived from mission and ordinal"),
    pytest.param(("DELETE FROM analysed_frames WHERE frame_id = 'AEGIS-DEMO-001-F000001'",),
                 "INSERT INTO analysed_frames VALUES (?, ?, '2026-12-07T00:30:00', 'Gate A', 'MISSING',"
                 " NULL, NULL, NULL, NULL, '[6]')",
                 ("AEGIS-DEMO-001-F000001", OTHER), "FOREIGN KEY", id="frame filed under another mission"),
    pytest.param(("DELETE FROM analysed_frames WHERE frame_id = 'MSN-B-F000001'",),
                 "INSERT INTO analysed_frames VALUES (?, ?, '2026-12-08T01:01:00', 'Gate A', 'MISSING',"
                 " NULL, NULL, 55.0, NULL, '[]')",
                 ("MSN-B-F000001", OTHER), "CHECK", id="battery without matched telemetry"),
    pytest.param(("DELETE FROM analysed_frames WHERE frame_id = 'MSN-B-F000001'",),
                 "INSERT INTO analysed_frames VALUES (?, ?, '2026-12-08T01:01:00', 'Gate A', 'MISSING',"
                 " 'MSN-B-T000001', NULL, NULL, NULL, '[6]')",
                 ("MSN-B-F000001", OTHER), "CHECK", id="telemetry ID with a MISSING match"),
    pytest.param(("DELETE FROM analysed_frames WHERE frame_id = 'MSN-B-F000001'",),
                 "INSERT INTO analysed_frames VALUES (?, ?, '2026-12-08T01:01:00', 'Gate A', 'EXACT',"
                 " 'AEGIS-DEMO-001-T000001', 0, 50, 30, '[]')",
                 ("MSN-B-F000001", OTHER), "FOREIGN KEY", id="another mission's telemetry"),
])
def test_the_database_enforces_the_evidence_chain(analysed, setup, statement, args, error):
    with closing(raw(analysed)) as c:
        for s in setup:
            c.execute(s)
        with pytest.raises(sqlite3.IntegrityError, match=error):
            c.execute(statement, args)


@pytest.mark.parametrize("tamper", [
    f"UPDATE mission_incidents SET level = 'CRITICAL' WHERE incident_id = '{DEMO_MISSION_ID}-I001'",
    f"UPDATE mission_incidents SET rule_ids = 'not json' WHERE incident_id = '{DEMO_MISSION_ID}-I001'",
    f"UPDATE mission_analyses SET hit_count = 99 WHERE mission_id = '{DEMO_MISSION_ID}'",
    "UPDATE rule_hits SET title = '' WHERE hit_id = 'AEGIS-DEMO-001-F012811-H01'",
    "DELETE FROM incident_evidence WHERE hit_id = 'AEGIS-DEMO-001-F031501-H01'",
    f"UPDATE analysed_frames SET unavailable_rules = '[]' WHERE battery_pct IS NULL"
    f" AND mission_id = '{DEMO_MISSION_ID}'",
    "UPDATE analysed_frames SET timestamp = 'yesterday' WHERE frame_id = 'AEGIS-DEMO-001-F012811'",
])
def test_a_tampered_analysis_is_refused_when_read(analysed, store, tamper):
    with closing(raw(analysed)) as c:
        c.execute(tamper)
    with pytest.raises(DataIntegrityError, match=f"analysis of mission {DEMO_MISSION_ID}"):
        repo(store).get(DEMO_MISSION_ID)
    assert repo(store).get(OTHER) is not None              # the other mission is unaffected


def test_removing_the_simulated_demo_removes_its_analysis_only(analysed, store):
    assert store.remove_demo_mission() is True
    assert repo(store).get(DEMO_MISSION_ID) is None
    other = repo(store).get(OTHER)
    assert counts(analysed) == {"mission_analyses": 1, "analysed_frames": 2,
                                "frame_detections": other.detection_count, "rule_hits": 2,
                                "mission_incidents": 1, "incident_evidence": 2}


# ---------------------------------------------------------------- concurrency
class StaleFirstRead:
    """Simulates another session storing an analysis between our existence check and our write."""

    def __init__(self, real):
        self.real, self.reads = real, 0

    def get(self, mission_id):
        self.reads += 1
        return None if self.reads == 1 else self.real.get(mission_id)

    def add(self, analysis):
        return self.real.add(analysis)


def test_losing_a_race_re_reads_and_compares_both_fingerprints(store, path):
    first = build_mission_analysis(store).analyse(DEMO_MISSION_ID).analysis
    before = counts(path)

    same = build_mission_analysis(store)
    same._analyses = StaleFirstRead(same._analyses)
    result = same.analyse(DEMO_MISSION_ID)
    assert result.outcome is AnalysisOutcome.UNCHANGED and result.analysis == first
    assert same._analyses.reads == 2                        # the duplicate write made it re-read

    different = build_mission_analysis(store, RuleConfig(battery_low_pct=25))
    different._analyses = StaleFirstRead(different._analyses)
    with pytest.raises(ConflictingRecordError, match="different settings"):
        different.analyse(DEMO_MISSION_ID)
    assert counts(path) == before


def run_concurrently(path, *rule_configs):
    """Analyse the demo mission from separate connections at the same moment."""
    barrier = threading.Barrier(len(rule_configs))
    outcomes: list[object] = []

    def worker(cfg):
        vi = build_video_intelligence(database_path=path)
        try:
            service = build_mission_analysis(vi, cfg)
            barrier.wait()
            outcomes.append(service.analyse(DEMO_MISSION_ID).outcome)
        except Exception as exc:                                # collected and asserted below
            outcomes.append(type(exc))
        finally:
            vi.close()

    threads = [threading.Thread(target=worker, args=(cfg,)) for cfg in rule_configs]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return sorted(outcomes, key=str)


def test_concurrent_identical_analyses_store_one(path):
    outcomes = run_concurrently(path, RuleConfig(), RuleConfig(), RuleConfig())
    assert outcomes.count(AnalysisOutcome.CREATED) == 1
    assert outcomes.count(AnalysisOutcome.UNCHANGED) == 2
    assert counts(path)["mission_analyses"] == 1


def test_concurrent_analyses_with_different_settings_store_one_and_refuse_the_other(path):
    outcomes = run_concurrently(path, RuleConfig(), RuleConfig(battery_low_pct=25))
    assert outcomes.count(AnalysisOutcome.CREATED) == 1 and outcomes.count(ConflictingRecordError) == 1
    assert counts(path)["mission_analyses"] == 1
