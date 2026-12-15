"""scripts/seed_synthetic_missions.py: dry run by default, the normal evidence chain,
idempotent, never touching anything outside the seed batch, and an exact rollback."""
import importlib.util
import json
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

import pytest

from aegis.bootstrap.container import (
    DEMO_MISSION_ID,
    SCRIPTED_MISSION_ID,
    build_evidence_service,
    build_incident_reviews,
    build_mission_analysis,
    build_video_intelligence,
)
from aegis.core.config import Settings
from aegis.domain.incidents.review import ReviewStatus
from aegis.domain.video import VideoMission
from aegis.infrastructure.simulation.synthetic_fleet import FLEET_IDS, PLANS, SEED_BATCH

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "seed_synthetic_missions.py"
TOTALS = {"missions": 12, "completed": 11, "failed": 1, "frames": 371, "telemetry": 399,
          "rule_hits": 80, "incidents": 47, "notifications": 47, "incident_reviews": 0,
          "location_conflicts": 1, "correlation": {"APPROXIMATE": 269, "EXACT": 96, "MISSING": 6},
          "incidents_by_level": {"CRITICAL": 18, "HIGH": 16, "MEDIUM": 10, "LOW": 3}}


def load_cli():
    spec = importlib.util.spec_from_file_location("seed_synthetic_missions_cli", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def cli():
    return load_cli()


@pytest.fixture
def settings():
    return Settings()                                   # SQLite defaults; no Turso, whatever the shell has


def dump(path) -> list[str]:
    with closing(sqlite3.connect(path)) as db:
        return list(db.iterdump())


def integrity(path) -> tuple[list, str]:
    with closing(sqlite3.connect(path)) as db:
        violations = db.execute("PRAGMA foreign_key_check").fetchall()
        return violations, db.execute("PRAGMA integrity_check").fetchone()[0]


def mission_ids(path) -> list[str]:
    with closing(sqlite3.connect(path)) as db:
        return [r[0] for r in db.execute("SELECT mission_id FROM missions ORDER BY mission_id")]


def production_like(path) -> str:
    """The protected missions, analysed, with a human review on a demo incident."""
    video = build_video_intelligence(database_path=path)
    reviews = build_incident_reviews(database_path=path)
    try:
        video.load_demo_mission()
        video.load_scripted_mission()
        analysis = build_mission_analysis(video)
        analysis.analyse(DEMO_MISSION_ID)
        analysis.analyse(SCRIPTED_MISSION_ID)
        target = build_evidence_service(video).list_incidents(DEMO_MISSION_ID).items[0].incident.incident_id
        reviews.service.change_status(target, ReviewStatus.ACKNOWLEDGED, actor="operator")
        reviews.service.add_note(target, "Checked on camera.", author="operator")
        return target
    finally:
        video.close()
        reviews.close()


def protected_rows(path) -> list[str]:
    """Every dumped row that does not belong to the synthetic fleet."""
    return [line for line in dump(path) if "AEGIS-SYN-" not in line]


# ---------------------------------------------------------------- dry run
def test_the_default_is_a_dry_run_in_memory_with_an_exact_deterministic_manifest(cli, settings, tmp_path,
                                                                                capsys):
    settings = Settings(database_path=str(tmp_path / "never-created.db"))
    first, second = tmp_path / "a.json", tmp_path / "b.json"
    assert cli.main(["--manifest", str(first)], settings=settings) == 0
    out = capsys.readouterr().out
    assert "DRY RUN" in out and "nothing was written" in out
    assert ("12 missions (11 COMPLETED, 1 FAILED), 371 frames, 399 telemetry, 80 rule hits, "
            "47 incidents") in out
    assert not (tmp_path / "never-created.db").exists()
    assert cli.main(["--manifest", str(second)], settings=settings) == 0
    assert first.read_text(encoding="utf-8") == second.read_text(encoding="utf-8")
    manifest = json.loads(first.read_text(encoding="utf-8"))
    assert manifest["totals"] == TOTALS and manifest["seed_batch"] == SEED_BATCH
    for plan, entry in zip(PLANS, manifest["missions"], strict=True):
        assert entry["mission_id"] == plan.mission_id and entry["simulated"] is True
        assert entry["rules_fired"] == sorted(plan.expected_rules), plan.mission_id
        assert entry["status"] == ("FAILED" if plan.failed else "COMPLETED")
        assert len(entry["frame_ids"]) == entry["frames"]
        assert len(entry["telemetry_ids"]) == entry["telemetry"]


def test_an_existing_different_manifest_file_is_never_overwritten(cli, settings, tmp_path, capsys):
    target = tmp_path / "m.json"
    target.write_text("someone else's file", encoding="utf-8")
    assert cli.main(["--manifest", str(target)], settings=settings) == 1
    assert target.read_text(encoding="utf-8") == "someone else's file"
    assert "not overwritten" in capsys.readouterr().err


# ---------------------------------------------------------------- apply
def test_apply_seeds_through_the_evidence_chain_and_leaves_everything_else_untouched(cli, settings, tmp_path,
                                                                                    capsys):
    path, dry, applied = str(tmp_path / "aegis.db"), tmp_path / "dry.json", tmp_path / "applied.json"
    review_target = production_like(path)
    before = protected_rows(path)
    assert cli.main(["--manifest", str(dry)], settings=settings) == 0
    assert cli.main(["--apply", "--database", path, "--manifest", str(applied)], settings=settings) == 0
    out = capsys.readouterr().out
    assert "APPLIED" in out and "Verified: no record outside the batch changed." in out
    assert applied.read_text(encoding="utf-8") == dry.read_text(encoding="utf-8")   # exactly as rehearsed
    assert mission_ids(path) == sorted([DEMO_MISSION_ID, SCRIPTED_MISSION_ID, *FLEET_IDS])
    assert protected_rows(path) == before                        # demo, scripted day, review, audit
    assert integrity(path) == ([], "ok")
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT COUNT(*) FROM missions"
                          " WHERE mission_id LIKE 'AEGIS-SYN-%' AND simulated = 1").fetchone()[0] == 12
        assert db.execute("SELECT COUNT(*) FROM mission_incidents WHERE mission_id LIKE 'AEGIS-SYN-%'"
                          ).fetchone()[0] == 47
        assert db.execute("SELECT COUNT(*) FROM incident_reviews WHERE incident_reference LIKE 'AEGIS-SYN-%'"
                          ).fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM incident_audit WHERE incident_reference LIKE 'AEGIS-SYN-%'"
                          ).fetchone()[0] == 0
        frame_meta = db.execute("SELECT DISTINCT metadata FROM video_frames"
                                " WHERE mission_id LIKE 'AEGIS-SYN-%'").fetchall()
        marking = {"data_origin": "simulated", "seed_batch": SEED_BATCH}
        assert [json.loads(m[0]) for m in frame_meta] == [marking]
    assert review_target.startswith(DEMO_MISSION_ID)


def test_a_repeat_apply_writes_nothing(cli, settings, tmp_path, capsys):
    path = str(tmp_path / "aegis.db")
    production_like(path)
    assert cli.main(["--apply", "--database", path], settings=settings) == 0
    before = dump(path)
    assert cli.main(["--apply", "--database", path], settings=settings) == 0
    out = capsys.readouterr().out
    assert "Nothing new was written (already seeded)." in out
    assert "frames +0 (=43)" in out and "analysis unchanged" in out
    assert dump(path) == before                                   # not even a correlation timestamp


def test_an_interrupted_seed_resumes_to_the_same_result(cli, settings, tmp_path, capsys):
    path, dry, applied = str(tmp_path / "aegis.db"), tmp_path / "dry.json", tmp_path / "applied.json"
    _, rec = cli.fleet_recordings()[1]
    store = build_video_intelligence(database_path=path)
    store.ingestion.create_mission(rec.mission)                  # stopped part-way through mission 2
    store.ingestion.start_mission(rec.mission.mission_id, rec.started_at)
    for frame in rec.frames[:5]:
        store.ingestion.ingest_frame(frame)
    store.close()
    assert cli.main(["--check", "--database", path], settings=settings) == 0
    out = capsys.readouterr().out                                 # the partial mission is visible
    assert "already seeded (verify only): 1" in out
    assert (f"    {rec.mission.mission_id}: PARTIAL (1 of 12 seed tables match; found/expected: video_frames "
            f"5/{len(rec.frames)}, telemetry 0/{len(rec.telemetry)}, frame_telemetry 0/{len(rec.frames)}, "
            f"mission_analyses 0/1, analysed_frames 0/{len(rec.frames)}, rule_hits 0/11, ") in out
    assert cli.main(["--manifest", str(dry)], settings=settings) == 0
    assert cli.main(["--apply", "--database", path, "--manifest", str(applied)], settings=settings) == 0
    assert applied.read_text(encoding="utf-8") == dry.read_text(encoding="utf-8")


def test_check_is_read_only(cli, settings, tmp_path, capsys):
    path = str(tmp_path / "aegis.db")
    production_like(path)
    before = dump(path)
    assert cli.main(["--check", "--database", path], settings=settings) == 0
    out = capsys.readouterr().out
    assert "safe to seed" in out and "missions to insert: 12" in out
    assert f"{DEMO_MISSION_ID}, {SCRIPTED_MISSION_ID}" in out
    assert "fleet records already stored: none (checked in every table the seed writes)" in out
    assert dump(path) == before


def test_check_and_apply_refuse_fleet_records_that_have_no_mission_row(cli, settings, tmp_path, capsys):
    path = str(tmp_path / "aegis.db")
    production_like(path)
    with closing(sqlite3.connect(path, isolation_level=None)) as db:   # foreign keys OFF (AEGIS never is)
        db.execute("INSERT INTO telemetry(telemetry_id, mission_id, sequence, drone_id, timestamp, latitude,"
                   " longitude, altitude_m, heading_deg, speed_mps, battery_pct, location_id, metadata,"
                   " created_at) SELECT 'AEGIS-SYN-003-T' || printf('%06d', sequence), 'AEGIS-SYN-003',"
                   " sequence, drone_id,"
                   " timestamp, latitude, longitude, altitude_m, heading_deg, speed_mps, battery_pct,"
                   " location_id, metadata, created_at FROM telemetry LIMIT 1")
    before = dump(path)
    assert cli.main(["--check", "--database", path], settings=settings) == 1
    out, err = capsys.readouterr()
    assert "NOT safe to seed" in out and "    AEGIS-SYN-003: ORPHANED (" in out and "telemetry 1/31" in out
    orphaned = "AEGIS-SYN-003: orphaned records (telemetry without missions); never seeded over"
    assert orphaned in err
    assert cli.main(["--apply", "--database", path], settings=settings) == 1    # refused before any write
    assert orphaned in capsys.readouterr().err
    assert dump(path) == before


# ---------------------------------------------------------------- completeness (every seed table)
def seeded_file(cli, settings, tmp_path) -> str:
    path = str(tmp_path / "aegis.db")
    production_like(path)
    assert cli.main(["--apply", "--database", path], settings=settings) == 0
    return path


def delete_fleet_rows(cli, path, mission_id: str, table: str, limit: int | None = None) -> int:
    """Delete one mission's rows from one table with foreign keys ON (so dependants cascade)."""
    column = "mission_id" if table in cli.MISSION_TABLES else "substr(frame_id, 1, 14)"
    key = mission_id if table in cli.MISSION_TABLES else f"{mission_id}-"
    only = f" LIMIT {limit}" if limit else ""
    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        db.execute("PRAGMA foreign_keys = ON")
        return db.execute(f"DELETE FROM {table} WHERE rowid IN"
                          f" (SELECT rowid FROM {table} WHERE {column} = ?{only})", (key,)).rowcount


OLD_TABLES = ("missions", "video_frames", "telemetry", "frame_telemetry", "mission_analyses")


@pytest.fixture(scope="module")
def expected():
    return load_cli().expected_records(Settings(), load_cli().fleet_recordings())


def test_expected_records_are_derived_from_the_generated_fleet_for_every_seed_table(cli, settings,
                                                                                    tmp_path, expected):
    manifest_path = tmp_path / "dry.json"
    assert cli.main(["--manifest", str(manifest_path)], settings=settings) == 0
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert set(expected) == set(FLEET_IDS) and len(cli.SEED_TABLES) == 12
    for entry in manifest["missions"]:
        counts = expected[entry["mission_id"]]
        assert set(counts) <= set(cli.SEED_TABLES)
        assert (counts["missions"], counts["mission_analyses"]) == (1, 1)
        assert counts["video_frames"] == counts["frame_telemetry"] == counts["analysed_frames"] \
            == entry["frames"]
        assert counts["telemetry"] == entry["telemetry"]
        assert counts["rule_hits"] == entry["rule_hits"]
        assert counts["mission_incidents"] == len(entry["incidents"])
        assert counts["incident_notifications"] == entry["notifications"]
    totals = {t: sum(c[t] for c in expected.values()) for t in cli.SEED_TABLES}
    assert totals == {"missions": 12, "video_frames": 371, "telemetry": 399, "frame_telemetry": 371,
                      "mission_analyses": 12, "analysed_frames": 371, "rule_hits": 80,
                      "mission_incidents": 47, "incident_evidence": 80, "incident_notifications": 47,
                      "frame_detections": 88, "rule_hit_basis": 90}
    assert {t: n for t, n in totals.items() if t in ("rule_hits", "mission_incidents")} == {
        "rule_hits": manifest["totals"]["rule_hits"], "mission_incidents": manifest["totals"]["incidents"]}
    # Changing the analysis settings changes the expectation: it is not a fixed table of totals.
    other = cli.expected_records(Settings(incident_close_after_minutes=15), cli.fleet_recordings())
    assert other != expected


def test_required_parents_are_exactly_the_schema_foreign_keys_that_cannot_be_null(cli, tmp_path):
    path = str(tmp_path / "schema.db")
    build_video_intelligence(database_path=path).close()
    assert set(cli.REQUIRED_PARENTS) == set(cli.SEED_TABLES)
    with closing(sqlite3.connect(path)) as db:
        for table in cli.SEED_TABLES:
            never_null = {r[1] for r in db.execute(f"PRAGMA table_info({table})") if r[3] or r[5]}
            keys: dict[int, list] = {}
            for fk in db.execute(f"PRAGMA foreign_key_list({table})"):
                keys.setdefault(fk[0], []).append(fk)
            # A (composite) key with a column that may be NULL is not enforced for that row.
            required = {cols[0][2] for cols in keys.values() if all(c[3] in never_null for c in cols)}
            assert set(cli.REQUIRED_PARENTS[table]) == required, table


def test_record_state_tells_absent_orphaned_complete_and_partial_apart(cli, expected):
    syn_002, syn_001 = expected["AEGIS-SYN-002"], expected["AEGIS-SYN-001"]
    assert cli.record_state(Counter(), syn_002) == "absent"
    assert cli.record_state(Counter(syn_002), syn_002) == "complete"
    assert cli.record_state(Counter(rule_hits=3), syn_002) == "orphaned"
    assert cli.record_state(syn_002 - Counter(incident_notifications=6), syn_002) == "partial"
    # A zero-incident mission is complete with its legitimately empty tables...
    assert all(syn_001[t] == 0 for t in ("rule_hits", "mission_incidents", "incident_evidence",
                                          "incident_notifications", "rule_hit_basis"))
    assert cli.record_state(Counter(syn_001), syn_001) == "complete"
    # ...but never when a table it should leave empty holds rows.
    assert cli.record_state(syn_001 + Counter(mission_incidents=1), syn_001) == "partial"
    assert cli.record_state(syn_001 - Counter(mission_analyses=1, analysed_frames=23), syn_001) == "partial"


@pytest.mark.parametrize("mission_id, table, limit", [
    ("AEGIS-SYN-002", "analysed_frames", None),
    ("AEGIS-SYN-002", "frame_detections", None),
    ("AEGIS-SYN-002", "rule_hits", None),
    ("AEGIS-SYN-002", "rule_hit_basis", None),
    ("AEGIS-SYN-002", "mission_incidents", None),
    ("AEGIS-SYN-002", "incident_evidence", None),
    ("AEGIS-SYN-002", "incident_notifications", None),
    ("AEGIS-SYN-002", "incident_notifications", 1),
    ("AEGIS-SYN-002", "rule_hit_basis", 1),
    ("AEGIS-SYN-012", "frame_detections", None),            # zero incidents, one detection
    ("AEGIS-SYN-007", "rule_hits", None),                   # the FAILED mission
])
def test_missing_analysis_records_are_partial_although_frames_and_telemetry_are_complete(
        cli, settings, tmp_path, capsys, expected, mission_id, table, limit):
    path = seeded_file(cli, settings, tmp_path)
    assert delete_fleet_rows(cli, path, mission_id, table, limit) >= 1
    with closing(build_video_intelligence(database_path=path)) as store:
        counts = cli.batch_records(store, FLEET_IDS)[mission_id]
    want = expected[mission_id]
    assert all(counts[t] == want[t] for t in OLD_TABLES)         # what the old check looked at: all fine
    assert counts[table] < want[table]
    assert cli.record_state(counts, want) == "partial"
    capsys.readouterr()
    before = dump(path)

    assert cli.main(["--check", "--database", path], settings=settings) == 1
    out, err = capsys.readouterr()
    assert "NOT safe to seed" in out
    assert f"    {mission_id}: PARTIAL (" in out and f"{table} {counts[table]}/{want[table]}" in out
    assert f"  {mission_id}: an analysis is stored but its records differ" in out
    assert out.count(": complete (all 12 seed tables match") == 11
    assert err.startswith(f"Refused: The stored analysis of mission {mission_id} ")   # failed validation
    assert "does not match" in err or "failed validation" in err
    # --apply never overwrites or "completes" a damaged analysis: refused before any write.
    assert cli.main(["--apply", "--database", path], settings=settings) == 1
    assert dump(path) == before


@pytest.mark.parametrize("mission_id", ["AEGIS-SYN-001", "AEGIS-SYN-012"])
def test_a_zero_incident_mission_is_complete_and_partial_without_its_analysis(cli, settings, tmp_path,
                                                                             capsys, mission_id, expected):
    path = seeded_file(cli, settings, tmp_path)
    capsys.readouterr()
    assert cli.main(["--check", "--database", path], settings=settings) == 0
    out = capsys.readouterr().out
    assert f"    {mission_id}: complete (all 12 seed tables match the generated mission, " in out
    assert "PARTIAL" not in out and "missions to insert: 0, already seeded (verify only): 12" in out

    frames = expected[mission_id]["video_frames"]
    assert delete_fleet_rows(cli, path, mission_id, "mission_analyses") == 1   # cascades
    assert cli.main(["--check", "--database", path], settings=settings) == 0
    out = capsys.readouterr().out
    detections = expected[mission_id]["frame_detections"]
    match = 10 if detections == 0 else 9
    shown = f", frame_detections 0/{detections}" if detections else ""
    assert (f"    {mission_id}: PARTIAL ({match} of 12 seed tables match; found/expected: mission_analyses "
            f"0/1, analysed_frames 0/{frames}{shown})") in out
    assert "Partial missions left by an interrupted run are finished by re-running --apply" in out
    assert cli.main(["--apply", "--database", path], settings=settings) == 0   # resumes: analysis created
    assert cli.main(["--check", "--database", path], settings=settings) == 0
    assert f"    {mission_id}: complete (all 12" in capsys.readouterr().out


def test_the_failed_mission_is_complete_once_seeded_and_resumes_from_before_its_fail_step(
        cli, settings, tmp_path, capsys, expected):
    path, dry, applied = str(tmp_path / "aegis.db"), tmp_path / "dry.json", tmp_path / "applied.json"
    plan, rec = next((p, r) for p, r in cli.fleet_recordings() if p.mission_id == "AEGIS-SYN-007")
    assert plan.failure_reason is not None
    store = build_video_intelligence(database_path=path)          # stopped before "fail"
    store.ingestion.create_mission(rec.mission)
    store.ingestion.start_mission(plan.mission_id, rec.started_at)
    for frame in sorted(rec.frames, key=lambda f: f.frame_number):
        store.ingestion.ingest_frame(frame)
    store.ingestion.ingest_telemetry(plan.mission_id, rec.telemetry)
    store.close()
    want = expected[plan.mission_id]
    assert cli.main(["--check", "--database", path], settings=settings) == 0
    out = capsys.readouterr().out
    assert (f"    AEGIS-SYN-007: PARTIAL (3 of 12 seed tables match; found/expected: frame_telemetry "
            f"0/{want['frame_telemetry']}, mission_analyses 0/1, analysed_frames "
            f"0/{want['analysed_frames']}, rule_hits 0/{want['rule_hits']}, ") in out
    assert cli.main(["--manifest", str(dry)], settings=settings) == 0
    assert cli.main(["--apply", "--database", path, "--manifest", str(applied)], settings=settings) == 0
    assert applied.read_text(encoding="utf-8") == dry.read_text(encoding="utf-8")
    entry = next(m for m in json.loads(applied.read_text(encoding="utf-8"))["missions"]
                 if m["mission_id"] == "AEGIS-SYN-007")
    assert entry["status"] == "FAILED" and entry["failure_reason"] == plan.failure_reason
    capsys.readouterr()
    assert cli.main(["--check", "--database", path], settings=settings) == 0
    out = capsys.readouterr().out
    assert "    AEGIS-SYN-007: complete (all 12 seed tables match the generated mission, " in out
    assert out.count(": complete (all 12 seed tables match") == 12


def test_an_apply_fails_verification_when_a_mission_is_not_complete_in_every_table(
        cli, settings, tmp_path, capsys, monkeypatch, expected):
    path = str(tmp_path / "aegis.db")
    production_like(path)
    stricter = {mid: Counter(c) for mid, c in expected.items()}
    stricter["AEGIS-SYN-004"]["incident_notifications"] += 1      # what an incomplete store would look like
    monkeypatch.setattr(cli, "expected_records", lambda *_: stricter)
    assert cli.main(["--apply", "--database", path], settings=settings) == 1
    err = capsys.readouterr().err
    assert "AEGIS-SYN-004: partial (11 of 12 seed tables match; found/expected: incident_notifications 5/6)" \
        in err


@pytest.mark.parametrize("simulated, metadata", [
    (False, {}),                                                  # a real mission
    (True, {"data_origin": "simulated"}),                         # simulated, but not this batch
])
def test_an_existing_mission_id_that_is_not_this_batch_stops_the_run_before_any_write(
        cli, settings, tmp_path, capsys, simulated, metadata):
    path = str(tmp_path / "aegis.db")
    production_like(path)
    store = build_video_intelligence(database_path=path)
    store.ingestion.create_mission(VideoMission(
        mission_id="AEGIS-SYN-003", mission_name="Someone's own mission", source_id="cam-9",
        drone_id="drone-9", property_id="demo-warehouse", simulated=simulated, metadata=metadata))
    store.close()
    before = dump(path)
    assert cli.main(["--apply", "--database", path], settings=settings) == 1
    assert "AEGIS-SYN-003" in capsys.readouterr().err
    assert dump(path) == before                                   # nothing written, nothing overwritten


def test_analysis_settings_that_differ_from_the_stored_demo_analysis_are_refused(cli, tmp_path, capsys):
    path = str(tmp_path / "aegis.db")
    production_like(path)
    before = dump(path)
    other = Settings(incident_close_after_minutes=15)
    assert cli.main(["--apply", "--database", path], settings=other) == 1
    assert "incident_close_after_minutes" in capsys.readouterr().err
    assert dump(path) == before


# ---------------------------------------------------------------- rollback
def seeded(cli, settings, tmp_path) -> tuple[str, Path]:
    path, manifest = str(tmp_path / "aegis.db"), tmp_path / "manifest.json"
    production_like(path)
    assert cli.main(["--apply", "--database", path, "--manifest", str(manifest)], settings=settings) == 0
    return path, manifest


def test_rollback_without_apply_only_reports_the_plan(cli, settings, tmp_path, capsys):
    path, manifest = seeded(cli, settings, tmp_path)
    capsys.readouterr()
    before = dump(path)
    assert cli.main(["--rollback", "--manifest", str(manifest), "--database", path], settings=settings) == 0
    out = capsys.readouterr().out
    assert "ROLLBACK PLAN (read-only)" in out and out.count(": remove") == 12
    assert dump(path) == before


def test_rollback_removes_exactly_the_manifest_and_nothing_else(cli, settings, tmp_path, capsys):
    path = str(tmp_path / "aegis.db")
    production_like(path)
    untouched = dump(path)
    manifest = tmp_path / "manifest.json"
    assert cli.main(["--apply", "--database", path, "--manifest", str(manifest)], settings=settings) == 0
    assert cli.main(["--rollback", "--apply", "--manifest", str(manifest), "--database", path],
                    settings=settings) == 0
    out = capsys.readouterr().out
    assert "removed 12 mission(s)" in out and "Records of the manifest missions left: 0" in out
    assert mission_ids(path) == [DEMO_MISSION_ID, SCRIPTED_MISSION_ID]
    assert dump(path) == untouched                                # byte-for-byte as before the seed
    assert integrity(path) == ([], "ok")
    # A second rollback finds nothing to remove and changes nothing.
    assert cli.main(["--rollback", "--apply", "--manifest", str(manifest), "--database", path],
                    settings=settings) == 0
    assert dump(path) == untouched


def test_rollback_refuses_when_a_seeded_incident_has_human_review(cli, settings, tmp_path, capsys):
    path, manifest = seeded(cli, settings, tmp_path)
    reviews = build_incident_reviews(database_path=path)
    reviews.service.change_status("AEGIS-SYN-002-I001", ReviewStatus.ACKNOWLEDGED, actor="operator")
    reviews.close()
    before = dump(path)
    assert cli.main(["--rollback", "--apply", "--manifest", str(manifest), "--database", path],
                    settings=settings) == 1
    assert "human work is never deleted" in capsys.readouterr().err
    assert dump(path) == before                                   # refused before removing anything


def test_rollback_refuses_a_manifest_that_does_not_match_what_is_stored(cli, settings, tmp_path, capsys):
    path, manifest = seeded(cli, settings, tmp_path)
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["missions"][4]["frame_ids"] = data["missions"][4]["frame_ids"][:-1]
    manifest.write_text(json.dumps(data), encoding="utf-8")
    before = dump(path)
    assert cli.main(["--rollback", "--apply", "--manifest", str(manifest), "--database", path],
                    settings=settings) == 1
    assert "differ from the manifest" in capsys.readouterr().err
    assert dump(path) == before


@pytest.mark.parametrize("change", [
    lambda d: d["missions"].append({"mission_id": DEMO_MISSION_ID}),
    lambda d: d.update(seed_batch="OTHER"),
    lambda d: d.update(missions="AEGIS-DEMO-001"),
])
def test_rollback_refuses_a_manifest_outside_the_fleet_or_batch(cli, settings, tmp_path, capsys, change):
    path, manifest = seeded(cli, settings, tmp_path)
    data = json.loads(manifest.read_text(encoding="utf-8"))
    change(data)
    manifest.write_text(json.dumps(data), encoding="utf-8")
    before = dump(path)
    assert cli.main(["--rollback", "--apply", "--manifest", str(manifest), "--database", path],
                    settings=settings) == 1
    assert dump(path) == before


# ---------------------------------------------------------------- usage
@pytest.mark.parametrize("argv", [
    ["--rollback"],
    ["--check", "--apply"],
    ["--apply", "--database", ":memory:"],
])
def test_usage_errors(cli, settings, argv):
    with pytest.raises(SystemExit) as exc:
        cli.main(argv, settings=settings)
    assert exc.value.code == 2
