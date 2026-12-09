"""Mission security analysis end to end (Milestone 3, Stage A acceptance criteria)."""
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta

import pytest

from aegis.application.mission_analysis import AnalysisOutcome
from aegis.bootstrap.container import (
    DEMO_MISSION_ID,
    build_demo_pipeline,
    build_incident_reviews,
    build_mission_analysis,
    build_pipeline,
    build_video_intelligence,
    demo_observations,
)
from aegis.core.exceptions import ConflictingRecordError, MissionNotFoundError, MissionNotReadyError
from aegis.domain.incidents.records import ALL_RULE_IDS, FrameEvaluation, IncidentAutoStatus
from aegis.domain.incidents.review import ReviewStatus
from aegis.domain.observations import Observation
from aegis.domain.security_rules.entities import Level, RuleConfig
from aegis.domain.telemetry import CorrelationQuality, TelemetryRecord
from aegis.domain.video import VideoFrame, VideoMission
from aegis.infrastructure.simulation.demo_mission import STARTED_AT

ANALYSIS_TABLES = ("mission_analyses", "analysed_frames", "frame_detections", "rule_hits",
                   "mission_incidents", "incident_evidence")
NO_ANALYSIS = {t: [] for t in ANALYSIS_TABLES}
LEGACY_AND_REVIEW = ("frames", "detections", "incident_reviews", "incident_notes", "incident_audit")
NIGHT = datetime(2026, 12, 8, 1, 0)
TOLERANCE = timedelta(seconds=10)


def at(hhmmss: str) -> datetime:
    return datetime.combine(STARTED_AT.date(), datetime.strptime(hhmmss, "%H:%M:%S").time())


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "aegis.db")


@pytest.fixture
def store(path):
    vi = build_video_intelligence(database_path=path)
    vi.load_demo_mission()
    yield vi
    vi.close()


@pytest.fixture
def demo(store):
    return build_mission_analysis(store).analyse(DEMO_MISSION_ID).analysis


def dump(path, tables=None) -> dict[str, list[tuple]]:
    with closing(sqlite3.connect(path)) as c:
        names = tables or [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        return {t: sorted(c.execute(f"SELECT * FROM {t}").fetchall(), key=repr) for t in names}


def record_mission(store, mission_id, frames, telemetry=(), *, finish="complete", correlate=True):
    """frames: (seconds after NIGHT, location or None, description); telemetry: (seconds, battery)."""
    ing = store.ingestion
    ing.create_mission(VideoMission(mission_id=mission_id, mission_name="Test patrol", source_id="cam-1",
                                    drone_id="d1", property_id="p1"))
    ing.start_mission(mission_id, NIGHT)
    for n, (sec, location, text) in enumerate(frames, start=1):
        ing.ingest_frame(VideoFrame(mission_id=mission_id, frame_number=n,
                                    timestamp=NIGHT + timedelta(seconds=sec), description=text,
                                    source_id="cam-1", location_id=location))
    if telemetry:
        ing.ingest_telemetry(mission_id, [
            TelemetryRecord(mission_id=mission_id, sequence=n, drone_id="d1",
                            timestamp=NIGHT + timedelta(seconds=sec), battery_pct=battery, altitude_m=30.0)
            for n, (sec, battery) in enumerate(telemetry, start=1)])
    end = NIGHT + timedelta(seconds=max(sec for sec, _, _ in frames) + 1)
    if finish == "complete":
        ing.complete_mission(mission_id, end)
    elif finish == "fail":
        ing.fail_mission(mission_id, end, "Lost the video link.")
    if correlate:
        ing.correlate_mission(mission_id, TOLERANCE)


# ---------------------------------------------------------------- the demo mission
def test_demo_mission_fires_exactly_the_documented_rules(demo):
    assert [(f"{h.timestamp:%H:%M:%S}", h.rule_id) for h in demo.hits] == [
        ("00:37:07", 3), ("00:47:00", 2), ("00:47:30", 2), ("00:53:00", 6), ("00:54:00", 6)]
    assert [h.hit_id for h in demo.hits] == [
        "AEGIS-DEMO-001-F012811-H01", "AEGIS-DEMO-001-F030601-H01", "AEGIS-DEMO-001-F031501-H01",
        "AEGIS-DEMO-001-F041401-H01", "AEGIS-DEMO-001-F043201-H01"]
    assert [h.level for h in demo.hits] == [
        Level.HIGH, Level.CRITICAL, Level.CRITICAL, Level.MEDIUM, Level.MEDIUM]


def test_demo_incidents_and_their_evidence(demo):
    summary = [(i.incident_id, i.level, i.rule_ids, i.auto_status, i.evidence_hit_ids)
               for i in demo.incidents]
    assert summary == [
        ("AEGIS-DEMO-001-I001", Level.HIGH, (3,), IncidentAutoStatus.CLOSED, ("AEGIS-DEMO-001-F012811-H01",)),
        ("AEGIS-DEMO-001-I002", Level.CRITICAL, (2,), IncidentAutoStatus.OPEN,
         ("AEGIS-DEMO-001-F030601-H01", "AEGIS-DEMO-001-F031501-H01")),
        ("AEGIS-DEMO-001-I003", Level.MEDIUM, (6,), IncidentAutoStatus.OPEN,
         ("AEGIS-DEMO-001-F041401-H01", "AEGIS-DEMO-001-F043201-H01")),
    ]
    # The battery reading is the telemetry's own value, not rounded.
    battery = {f.frame_id: f.battery_pct for f in demo.frames}
    for h in demo.evidence_of("AEGIS-DEMO-001-I003"):
        assert f"({battery[h.frame_id]:g}%)" in h.title


def test_demo_incidents_equal_what_the_existing_pipeline_produces(store, demo):
    """Independent reference: the scripted-day SecurityPipeline (reader, memory, rules, IncidentManager)."""
    pipeline = build_demo_pipeline()
    views = store.queries.search_frames(mission_id=DEMO_MISSION_ID, limit=100).items
    for v in views:
        t = v.telemetry
        # Reference only: Observation requires battery and altitude. For the 2 frames without
        # telemetry it gets a full battery, so rule 6 cannot fire there; the analysis instead
        # records rule 6 as unavailable. int() keeps rule 6's decision: the threshold is an int.
        pipeline.process(Observation(
            timestamp=v.frame.timestamp, drone_location=v.frame.location_id,
            altitude_m=t.altitude_m if t else 0, battery_pct=int(t.battery_pct) if t else 100,
            camera_text=v.frame.description))
    frame_ids = [v.frame.frame_id for v in views]
    expected = [(i.key, i.level, tuple(sorted(i.rules)), i.opened_at, i.last_seen, i.status.upper(),
                 i.closed_at, [frame_ids[n - 1] for n in i.evidence_frame_ids])
                for i in pipeline.incidents.incidents]
    pipeline.close()

    def frames_of(incident):
        return list(dict.fromkeys(h.frame_id for h in demo.evidence_of(incident.incident_id)))

    actual = [(i.incident_key, i.level, i.rule_ids, i.opened_at, i.last_seen, i.auto_status.value,
               i.closed_at, frames_of(i)) for i in demo.incidents]
    assert actual == expected and len(actual) == 3


def test_frames_without_telemetry_are_partially_evaluated_never_assumed_safe(demo, path):
    missing = [f for f in demo.frames if f.telemetry_quality is CorrelationQuality.MISSING]
    assert [f.timestamp for f in missing] == [at("00:44:50"), at("00:45:15")]
    for f in missing:
        assert f.evaluation is FrameEvaluation.PARTIAL and f.unavailable_rules == (6,)
        assert (f.battery_pct, f.altitude_m, f.telemetry_id) == (None, None, None)
        assert "Battery rule (6) not evaluated." in f.limitations
    assert all(f.evaluation is FrameEvaluation.COMPLETE for f in demo.frames if f not in missing)
    with closing(sqlite3.connect(path)) as c:
        rows = c.execute("SELECT battery_pct, altitude_m, telemetry_id, unavailable_rules"
                         " FROM analysed_frames WHERE telemetry_quality = 'MISSING'").fetchall()
    assert rows == [(None, None, None, "[6]")] * 2


def test_every_evidence_link_joins_to_a_stored_video_frame(demo, path):
    with closing(sqlite3.connect(path)) as c:
        joined = c.execute(
            "SELECT e.incident_id, h.hit_id, v.frame_id FROM incident_evidence e"
            " JOIN mission_incidents i ON i.incident_id = e.incident_id AND i.mission_id = e.mission_id"
            " JOIN rule_hits h ON h.hit_id = e.hit_id AND h.mission_id = e.mission_id"
            " JOIN analysed_frames a ON a.frame_id = h.frame_id AND a.mission_id = h.mission_id"
            " JOIN video_frames v ON v.frame_id = a.frame_id AND v.mission_id = a.mission_id").fetchall()
        assert len(joined) == c.execute("SELECT COUNT(*) FROM incident_evidence").fetchone()[0] == 5
        c.execute("PRAGMA foreign_keys = ON")
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []


# ---------------------------------------------------------------- idempotency and refusal
def test_a_second_analysis_writes_nothing(store, demo, path):
    before = dump(path)
    result = build_mission_analysis(store).analyse(DEMO_MISSION_ID)
    assert result.outcome is AnalysisOutcome.UNCHANGED and result.analysis == demo
    assert dump(path) == before


def test_changed_rule_settings_are_refused_and_nothing_changes(store, demo, path):
    before = dump(path)
    with pytest.raises(ConflictingRecordError, match=r"different settings\. The stored analysis was kept"):
        build_mission_analysis(store, RuleConfig(battery_low_pct=25)).analyse(DEMO_MISSION_ID)
    assert dump(path) == before
    assert build_mission_analysis(store).get(DEMO_MISSION_ID) == demo


def test_changed_correlation_is_refused_and_the_analysis_is_kept(store, demo, path):
    store.ingestion.correlate_mission(DEMO_MISSION_ID, store.settings.telemetry_tolerance)   # identical rerun
    assert build_mission_analysis(store).analyse(DEMO_MISSION_ID).outcome is AnalysisOutcome.UNCHANGED

    store.ingestion.correlate_mission(DEMO_MISSION_ID, timedelta(seconds=30))               # evidence changes
    before = dump(path, ANALYSIS_TABLES)
    with pytest.raises(ConflictingRecordError,
                       match=r"different evidence \(frames, correlation or telemetry\)"):
        build_mission_analysis(store).analyse(DEMO_MISSION_ID)
    assert dump(path, ANALYSIS_TABLES) == before


def test_ids_are_identical_across_separate_databases(tmp_path):
    results = []
    for name in ("a.db", "b.db"):
        vi = build_video_intelligence(database_path=str(tmp_path / name))
        vi.load_demo_mission()
        a = build_mission_analysis(vi).analyse(DEMO_MISSION_ID).analysis
        results.append(([h.hit_id for h in a.hits], [i.incident_id for i in a.incidents],
                        a.config_fingerprint, a.evidence_fingerprint))
        vi.close()
    assert results[0] == results[1]


def test_the_analysis_survives_reopening_the_database(demo, path):
    vi = build_video_intelligence(database_path=path)
    assert build_mission_analysis(vi).get(DEMO_MISSION_ID) == demo
    vi.close()


# ---------------------------------------------------------------- other stores are never written
def test_legacy_observation_and_review_tables_are_not_touched(path):
    pipeline = build_pipeline(database_path=path)                 # scripted day into the same file
    pipeline.run(demo_observations())
    pipeline.close()
    reviews = build_incident_reviews(database_path=path)
    reviews.service.change_status("person:Gate A@2026-12-07T00:30:00", ReviewStatus.ACKNOWLEDGED, "Asha")
    reviews.service.add_note("person:Gate A@2026-12-07T00:30:00", "Checked.", "Asha")
    reviews.close()
    vi = build_video_intelligence(database_path=path)
    vi.load_demo_mission()
    before = dump(path, LEGACY_AND_REVIEW)
    assert all(before.values())

    build_mission_analysis(vi).analyse(DEMO_MISSION_ID)
    vi.close()
    assert dump(path, LEGACY_AND_REVIEW) == before


def test_mission_incidents_are_reviewed_by_their_incident_id(demo, path):
    """The existing review service works unchanged, with incident_reference = incident_id."""
    before = dump(path, ANALYSIS_TABLES)
    reviews = build_incident_reviews(database_path=path)
    reviews.service.change_status("AEGIS-DEMO-001-I002", ReviewStatus.INVESTIGATING, "Asha", "Guard sent.")
    record = reviews.service.record("AEGIS-DEMO-001-I002")
    reviews.close()
    assert record.review.status is ReviewStatus.INVESTIGATING and len(record.audit) == 1
    assert dump(path, ANALYSIS_TABLES) == before                 # a review never changes the analysis


# ---------------------------------------------------------------- readiness
def test_unknown_mission_is_refused(store):
    with pytest.raises(MissionNotFoundError):
        build_mission_analysis(store).analyse("NO-SUCH-MISSION")


@pytest.mark.parametrize("finish", [None, "processing"])
def test_missions_that_have_not_finished_are_refused(store, path, finish):
    ing = store.ingestion
    ing.create_mission(VideoMission(mission_id="MSN-LIVE", mission_name="Live", source_id="cam-1",
                                    drone_id="d1", property_id="p1"))
    if finish == "processing":
        ing.start_mission("MSN-LIVE", NIGHT)
    with pytest.raises(MissionNotReadyError, match="Only finished"):
        build_mission_analysis(store).analyse("MSN-LIVE")
    assert dump(path, ANALYSIS_TABLES) == NO_ANALYSIS


def test_a_mission_never_correlated_is_refused_until_it_is(store, path):
    record_mission(store, "MSN-RAW", [(0, "Gate A", "Quiet gate.")], [(0, 80.0)], correlate=False)
    with pytest.raises(MissionNotReadyError,
                       match=r"no stored telemetry correlation \(first: MSN-RAW-F000001\)"):
        build_mission_analysis(store).analyse("MSN-RAW")
    assert dump(path, ANALYSIS_TABLES) == NO_ANALYSIS
    store.ingestion.correlate_mission("MSN-RAW", TOLERANCE)
    assert build_mission_analysis(store).analyse("MSN-RAW").outcome is AnalysisOutcome.CREATED


def test_a_frame_added_after_correlation_blocks_the_analysis(store):
    ing = store.ingestion
    record_mission(store, "MSN-LATE", [(0, "Gate A", "Quiet gate.")], [(0, 80.0)], finish=None)
    ing.ingest_frame(VideoFrame(mission_id="MSN-LATE", frame_number=2,
                                timestamp=NIGHT + timedelta(seconds=30), description="Quiet gate.",
                                source_id="cam-1", location_id="Gate A"))
    ing.complete_mission("MSN-LATE", NIGHT + timedelta(minutes=1))
    with pytest.raises(MissionNotReadyError, match=r"1 frame\(s\) .* \(first: MSN-LATE-F000002\)"):
        build_mission_analysis(store).analyse("MSN-LATE")


def add_telemetry(store, mission_id, sequence, seconds, battery):
    store.ingestion.ingest_telemetry(mission_id, [TelemetryRecord(
        mission_id=mission_id, sequence=sequence, drone_id="d1", timestamp=NIGHT + timedelta(seconds=seconds),
        battery_pct=battery, altitude_m=30.0)])


QUIET_PAIR = [(0, "Zone D", "Quiet."), (60, "Zone D", "Quiet.")]      # frame 2 has no telemetry within 10 s


def test_telemetry_stored_after_correlation_blocks_the_analysis_until_it_is_rerun(store, path):
    """D1, case 1: a low battery reading arrives after correlation, before any analysis."""
    record_mission(store, "MSN-STALE", QUIET_PAIR, [(0, 80.0)])
    add_telemetry(store, "MSN-STALE", 2, 60, 12.0)                  # would now match frame 2 EXACTLY
    with pytest.raises(MissionNotReadyError, match=r"out of date: 1 frame\(s\) would now match differently"
                                                   r" \(first: MSN-STALE-F000002\)"):
        build_mission_analysis(store).analyse("MSN-STALE")
    assert dump(path, ANALYSIS_TABLES) == NO_ANALYSIS              # nothing written, no 'unavailable' verdict

    store.ingestion.correlate_mission("MSN-STALE", TOLERANCE)
    a = build_mission_analysis(store).analyse("MSN-STALE").analysis
    assert a.frames[1].telemetry_quality is CorrelationQuality.EXACT and a.frames[1].battery_pct == 12.0
    assert [(h.frame_id, h.rule_id) for h in a.hits] == [("MSN-STALE-F000002", 6)]


def test_telemetry_stored_after_an_analysis_is_never_reported_unchanged(store, path):
    """D1, case 2: refused as stale until re-correlation, then refused as changed evidence."""
    record_mission(store, "MSN-AFTER", QUIET_PAIR, [(0, 80.0)])
    first = build_mission_analysis(store).analyse("MSN-AFTER")
    assert first.outcome is AnalysisOutcome.CREATED and first.analysis.hits == ()
    stored = dump(path, ANALYSIS_TABLES)

    add_telemetry(store, "MSN-AFTER", 2, 60, 12.0)
    with pytest.raises(MissionNotReadyError, match=r"out of date.*\(first: MSN-AFTER-F000002\)"):
        build_mission_analysis(store).analyse("MSN-AFTER")
    store.ingestion.correlate_mission("MSN-AFTER", TOLERANCE)
    with pytest.raises(ConflictingRecordError,
                       match=r"different evidence \(frames, correlation or telemetry\)"):
        build_mission_analysis(store).analyse("MSN-AFTER")
    assert dump(path, ANALYSIS_TABLES) == stored                    # the stored analysis is kept as it was
    assert build_mission_analysis(store).get("MSN-AFTER") == first.analysis


def test_unmatched_telemetry_stored_after_an_analysis_is_a_change_of_evidence(store, path):
    """D1, case 2b: telemetry that changes no match is not stale, but still never 'unchanged'."""
    record_mission(store, "MSN-FAR", QUIET_PAIR, [(0, 80.0)])
    build_mission_analysis(store).analyse("MSN-FAR")
    stored = dump(path, ANALYSIS_TABLES)
    add_telemetry(store, "MSN-FAR", 2, 3600, 12.0)                   # an hour later: matches no frame
    with pytest.raises(ConflictingRecordError, match=r"different evidence"):
        build_mission_analysis(store).analyse("MSN-FAR")
    assert dump(path, ANALYSIS_TABLES) == stored


def test_a_failed_mission_is_analysed(store):
    record_mission(store, "MSN-FAIL", [(0, "Gate A", "An unknown vehicle at the gate.")], [(0, 80.0)],
                   finish="fail")
    result = build_mission_analysis(store).analyse("MSN-FAIL")
    assert [h.rule_id for h in result.analysis.hits] == [3]


# ---------------------------------------------------------------- missing data is never guessed
def test_missing_telemetry_makes_the_battery_rule_unavailable_not_safe(store):
    """Battery is low before and after; the frame in the telemetry gap gets no verdict, not 'battery OK'."""
    quiet = [(sec, "Zone D", "Quiet.") for sec in (0, 60, 120)]
    record_mission(store, "MSN-GAP", quiet, [(0, 15.0), (120, 14.0)])
    a = build_mission_analysis(store).analyse("MSN-GAP").analysis
    gap = a.frames[1]
    assert gap.telemetry_quality is CorrelationQuality.MISSING and gap.battery_pct is None
    assert gap.evaluation is FrameEvaluation.PARTIAL and gap.unavailable_rules == (6,)
    assert [h.hit_id for h in a.hits] == ["MSN-GAP-F000001-H01", "MSN-GAP-F000003-H01"]
    assert all(h.rule_id == 6 for h in a.hits)


def test_telemetry_without_a_battery_value_makes_the_battery_rule_unavailable(store):
    record_mission(store, "MSN-NOBAT", [(0, "Zone D", "Quiet.")], [(0, None)])
    (f,) = build_mission_analysis(store).analyse("MSN-NOBAT").analysis.frames
    assert f.telemetry_quality is CorrelationQuality.EXACT and f.battery_pct is None
    assert f.unavailable_rules == (6,) and "The matched telemetry has no battery value." in f.limitations


def test_a_frame_without_a_location_is_not_evaluated_and_nothing_stands_in_for_it(store, path):
    record_mission(store, "MSN-NOLOC", [
        (0, "Gate A", "An unknown vehicle at the gate."),
        (30, None, "Smoke rising next to an unknown vehicle."),
        (60, "Gate A", "An unknown vehicle at the gate."),
    ], [(0, 80.0), (30, 80.0), (60, 80.0)])
    a = build_mission_analysis(store).analyse("MSN-NOLOC").analysis
    skipped = a.frames[1]
    assert skipped.location_id is None and skipped.evaluation is FrameEvaluation.NOT_EVALUATED
    assert skipped.unavailable_rules == ALL_RULE_IDS
    assert {d.object_type for d in skipped.detections} == {"smoke", "vehicle"}      # still recorded
    assert {h.frame_id for h in a.hits} == {"MSN-NOLOC-F000001", "MSN-NOLOC-F000003"}
    assert [i.incident_key for i in a.incidents] == ["vehicle_unknown:Gate A"]       # no guessed hazard
    with closing(sqlite3.connect(path)) as c:
        assert c.execute("SELECT location_id FROM analysed_frames WHERE frame_id = 'MSN-NOLOC-F000002'"
                         ).fetchone() == (None,)
        assert c.execute("SELECT COUNT(*) FROM frame_detections WHERE frame_id = 'MSN-NOLOC-F000002'"
                         ).fetchone() == (2,)


@pytest.mark.parametrize("name", ["unreported", "location not reported"])
def test_a_real_location_is_never_mistaken_for_a_missing_one(store, name):
    record_mission(store, "MSN-NAMED", [(0, name, "An unknown vehicle at the gate.")], [(0, 80.0)])
    a = build_mission_analysis(store).analyse("MSN-NAMED").analysis
    assert a.frames[0].evaluation is FrameEvaluation.COMPLETE and a.frames[0].location_id == name
    assert [(h.rule_id, h.location) for h in a.hits] == [(3, name)]
