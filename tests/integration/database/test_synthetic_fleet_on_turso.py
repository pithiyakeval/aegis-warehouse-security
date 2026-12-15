"""The synthetic fleet seed over the Turso adapter (the local stand-in server from conftest.py):
the same records as on SQLite, foreign keys enforced, repeat runs write nothing, an exact
rollback, and no credential in the output."""
import importlib.util
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from aegis.bootstrap import container
from aegis.bootstrap.container import DEMO_MISSION_ID, build_mission_analysis, build_video_intelligence
from aegis.core.config import Settings

pytest.importorskip("turso_serverless")

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "seed_synthetic_missions.py"
URL = "libsql://aegis-test.example.turso.io"        # the stand-in server checks these (conftest.py)
TOKEN = "test-token-not-a-secret"
TURSO_ENV = {"TURSO_DATABASE_URL": URL, "TURSO_AUTH_TOKEN": TOKEN}


def load_cli():
    spec = importlib.util.spec_from_file_location("seed_synthetic_missions_turso", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(autouse=True)
def no_shared_connections_leak():
    yield
    assert container._SHARED_TURSO._open == {}, "a test left a shared Turso connection open"


def remote_dump(turso) -> list[str]:
    with closing(turso.raw()) as db:
        return list(db.iterdump())


def test_seed_repeat_and_rollback_on_turso(turso, tmp_path, capsys):
    cli, settings = load_cli(), Settings.from_env(TURSO_ENV)
    video = build_video_intelligence(settings)                    # the protected demo mission, analysed
    try:
        video.load_demo_mission()
        build_mission_analysis(video).analyse(DEMO_MISSION_ID)
    finally:
        video.close()
    untouched = remote_dump(turso)
    dry, applied = tmp_path / "dry.json", tmp_path / "applied.json"

    assert cli.main(["--manifest", str(dry)], settings=Settings()) == 0
    assert cli.main(["--check"], settings=settings) == 0
    assert remote_dump(turso) == untouched                        # the check only reads
    assert cli.main(["--apply", "--manifest", str(applied)], settings=settings) == 0
    assert applied.read_text(encoding="utf-8") == dry.read_text(encoding="utf-8")
    with closing(turso.raw()) as db:
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert db.execute("SELECT COUNT(*) FROM missions").fetchone()[0] == 13
    assert [line for line in remote_dump(turso) if "AEGIS-SYN-" not in line] == untouched

    seeded = remote_dump(turso)
    assert cli.main(["--apply"], settings=settings) == 0
    assert remote_dump(turso) == seeded                           # a repeat run writes nothing

    assert cli.main(["--rollback", "--apply", "--manifest", str(applied)], settings=settings) == 0
    assert remote_dump(turso) == untouched
    out = capsys.readouterr()
    for secret in (TOKEN, URL, "aegis-test.example"):
        assert secret not in out.out and secret not in out.err
    assert "configured Turso database" in out.out
    totals = json.loads(applied.read_text(encoding="utf-8"))["totals"]
    counts = (totals["missions"], totals["frames"], totals["telemetry"], totals["incidents"])
    assert counts == (12, 371, 399, 47)


def test_foreign_keys_are_enforced_on_every_turso_stream_while_seeding(turso, tmp_path):
    cli, settings = load_cli(), Settings.from_env(TURSO_ENV)
    turso.expire_streams()
    assert cli.main(["--apply"], settings=settings) == 0
    with closing(turso.raw()) as db:
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    pragmas = [sql for kind, sql, _ in turso.requests if "foreign_keys" in sql.lower()]
    assert pragmas                                                # checked by the adapter, never assumed
    with closing(sqlite3.connect(turso.path)) as db:
        assert db.execute("SELECT COUNT(*) FROM video_frames").fetchone()[0] == 371


# ---------------------------------------------------------------- failures, diagnostics and resuming
UNAVAILABLE = "Refused: The database is unavailable or busy. Try again shortly."
NOT_STORED = "Outcome: the failed operation stored nothing (it was rolled back or never started)."


def production_like(turso, settings) -> list[str]:
    """Provisioned, with the protected demo mission analysed; returns the remote dump."""
    video = build_video_intelligence(settings)
    try:
        video.load_demo_mission()
        build_mission_analysis(video).analyse(DEMO_MISSION_ID)
    finally:
        video.close()
    return remote_dump(turso)


def once(predicate):
    """A stand-in failure that happens the first time `predicate(sql, args)` holds, never again."""
    fired = []

    def check(sql, args):
        if not fired and predicate(sql, args):
            fired.append(sql)
            return True
        return False
    return check


def fleet_rows(turso, mission_id: str, table: str) -> int:
    with closing(turso.raw()) as db:
        return db.execute(f"SELECT COUNT(*) FROM {table} WHERE mission_id = ?", (mission_id,)).fetchone()[0]


def assert_secret_free(*texts):
    for text in texts:
        for secret in (TOKEN, URL, "aegis-test.example", "eyJ", "Traceback"):
            assert secret not in text


def test_apply_with_a_read_only_token_stops_at_the_first_write_and_says_so(turso, capsys):
    cli, settings = load_cli(), Settings.from_env(TURSO_ENV)
    untouched = production_like(turso, settings)
    turso.read_only_token = True
    assert cli.main(["--check"], settings=settings) == 0              # a read-only token can check...
    capsys.readouterr()
    assert cli.main(["--apply"], settings=settings) == 1               # ...but not write
    out, err = capsys.readouterr()
    assert err.splitlines() == [
        UNAVAILABLE,
        "Diagnostic (begin, after one retry): OperationalError[SQLITE_AUTH]: Authorization forbidden: "
        "the token is read-only",
        NOT_STORED,
        "Stopped at AEGIS-SYN-001 (create); 0 of 12 missions seeded or verified in this run.",
        "Steps that succeeded before the failure stay stored. --check (read-only) lists every fleet mission "
        "with records; re-running --apply resumes (every step is idempotent).",
    ]
    assert remote_dump(turso) == untouched
    assert_secret_free(out, err)


def test_an_open_failure_is_refused_with_a_diagnostic_not_a_traceback(turso, capsys):
    cli, settings = load_cli(), Settings.from_env(TURSO_ENV)
    production_like(turso, settings)
    turso.transport_error = f"request to https://{URL[len('libsql://'):]}/v3/cursor failed: timed out"
    turso.fail_next += ["SELECT 1 FROM SQLITE_MASTER"] * 2
    assert cli.main(["--check"], settings=settings) == 1
    out, err = capsys.readouterr()
    assert err.splitlines() == [
        UNAVAILABLE,
        "Diagnostic (open, after one retry): OperationalError: request to <url> failed: timed out",
        NOT_STORED,
    ]
    assert_secret_free(out, err)


def test_an_apply_interrupted_mid_mission_is_visible_to_check_and_resumes_exactly(turso, tmp_path, capsys):
    cli, settings = load_cli(), Settings.from_env(TURSO_ENV)
    untouched = production_like(turso, settings)
    dry, applied = tmp_path / "dry.json", tmp_path / "applied.json"
    assert cli.main(["--manifest", str(dry)], settings=Settings()) == 0
    fleet = {plan.mission_id: rec for plan, rec in cli.fleet_recordings()}
    frames, telemetry = len(fleet["AEGIS-SYN-004"].frames), len(fleet["AEGIS-SYN-004"].telemetry)

    # The request that stores mission 4's analysis is lost: the stream and its transaction die.
    turso.fail_when = once(lambda sql, args: sql.startswith("INSERT INTO mission_analyses")
                           and args[:1] == ("AEGIS-SYN-004",))
    capsys.readouterr()
    assert cli.main(["--apply", "--manifest", str(applied)], settings=settings) == 1
    out, err = capsys.readouterr()
    assert err.splitlines()[:4] == [
        UNAVAILABLE,
        "Diagnostic (statement): OperationalError: request failed: timed out",
        NOT_STORED,
        "Stopped at AEGIS-SYN-004 (analyse); 3 of 12 missions seeded or verified in this run.",
    ]
    assert not applied.exists()                                        # no manifest for a failed run
    assert fleet_rows(turso, "AEGIS-SYN-004", "mission_analyses") == 0
    assert fleet_rows(turso, "AEGIS-SYN-004", "video_frames") == frames  # earlier steps stay stored

    # A read-only check shows exactly what is there, in every table, and changes nothing.
    turso.read_only_token = True
    before_check = remote_dump(turso)
    assert cli.main(["--check"], settings=settings) == 0
    out = capsys.readouterr().out
    turso.read_only_token = False
    assert remote_dump(turso) == before_check
    assert "missions to insert: 8, already seeded (verify only): 4" in out
    for mid in ("AEGIS-SYN-001", "AEGIS-SYN-002", "AEGIS-SYN-003"):
        assert f"    {mid}: complete (all 12 seed tables match the generated mission, " in out
        assert f"{mid}: PARTIAL" not in out
    # Frames, telemetry and correlations all stored, yet not complete: every analysis table is missing.
    assert ("    AEGIS-SYN-004: PARTIAL (4 of 12 seed tables match; found/expected: mission_analyses 0/1, "
            f"analysed_frames 0/{frames}, rule_hits 0/10, mission_incidents 0/5, incident_evidence 0/10, "
            "incident_notifications 0/5, frame_detections 0/6, rule_hit_basis 0/10)") in out
    assert "for 4 mission(s)" in out and "AEGIS-SYN-005" not in out
    assert "Partial missions left by an interrupted run are finished by re-running --apply" in out
    assert "an analysis is stored but" not in out

    # Re-running --apply resumes: stored steps are verified, the rest is written.
    assert cli.main(["--apply", "--manifest", str(applied)], settings=settings) == 0
    out = capsys.readouterr().out
    assert "  AEGIS-SYN-001: mission duplicate, frames +0 (=" in out and "analysis unchanged" in out
    assert (f"  AEGIS-SYN-004: mission duplicate, frames +0 (={frames}), telemetry +0 (={telemetry}), "
            "analysis created") in out
    assert "  AEGIS-SYN-005: mission inserted" in out
    assert applied.read_text(encoding="utf-8") == dry.read_text(encoding="utf-8")
    with closing(turso.raw()) as db:
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    assert [line for line in remote_dump(turso) if "AEGIS-SYN-" not in line] == untouched
    assert cli.main(["--rollback", "--apply", "--manifest", str(applied)], settings=settings) == 0
    assert remote_dump(turso) == untouched


def test_a_commit_with_an_unknown_outcome_is_reported_and_a_resume_completes_it(turso, tmp_path, capsys):
    cli, settings = load_cli(), Settings.from_env(TURSO_ENV)
    untouched = production_like(turso, settings)
    dry = tmp_path / "dry.json"
    assert cli.main(["--manifest", str(dry)], settings=Settings()) == 0
    rec = dict((plan.mission_id, rec) for plan, rec in cli.fleet_recordings())["AEGIS-SYN-002"]
    frames = sorted(rec.frames, key=lambda f: f.frame_number)
    armed = []

    def commit_of_fifth_frame(sql, args):           # stored by the server, but the answer is lost
        if sql.startswith("INSERT INTO video_frames") and args[:1] == (frames[4].frame_id,):
            armed.append(True)
        return bool(armed) and sql.strip().upper() == "COMMIT"

    turso.lose_response_when = once(commit_of_fifth_frame)
    capsys.readouterr()
    assert cli.main(["--apply"], settings=settings) == 1
    out, err = capsys.readouterr()
    assert err.splitlines()[:4] == [
        "Refused: The database did not confirm the save, so it may or may not have been stored. "
        "Reload to check before trying again.",
        "Diagnostic (commit): OperationalError: request failed: timed out",
        "Outcome: UNKNOWN. The database did not confirm the last save, so it may or may not be stored. "
        "Run --check (read-only) to see what is stored before anything else.",
        "Stopped at AEGIS-SYN-002 (frames); 1 of 12 missions seeded or verified in this run.",
    ]
    assert fleet_rows(turso, "AEGIS-SYN-002", "video_frames") == 5    # the unconfirmed commit WAS stored

    assert cli.main(["--check"], settings=settings) == 0
    out = capsys.readouterr().out
    assert (f"    AEGIS-SYN-002: PARTIAL (1 of 12 seed tables match; found/expected: video_frames "
            f"5/{len(frames)}, telemetry 0/{len(rec.telemetry)}, frame_telemetry 0/{len(frames)}, "
            f"mission_analyses 0/1, analysed_frames 0/{len(frames)}, rule_hits 0/11, mission_incidents 0/6, "
            "incident_evidence 0/11, incident_notifications 0/6, frame_detections 0/10, "
            "rule_hit_basis 0/12)") in out

    # Rollback protection is unchanged: a half-seeded mission is refused, nothing is removed.
    partial = remote_dump(turso)
    assert cli.main(["--rollback", "--manifest", str(dry)], settings=settings) == 1
    assert "AEGIS-SYN-002: stored frames or telemetry differ from the manifest" in capsys.readouterr().err
    assert cli.main(["--rollback", "--apply", "--manifest", str(dry)], settings=settings) == 1
    capsys.readouterr()
    assert remote_dump(turso) == partial

    applied = tmp_path / "applied.json"                                # resume, then roll back exactly
    assert cli.main(["--apply", "--manifest", str(applied)], settings=settings) == 0
    assert f"  AEGIS-SYN-002: mission duplicate, frames +{len(frames) - 5} (=5)" in capsys.readouterr().out
    assert applied.read_text(encoding="utf-8") == dry.read_text(encoding="utf-8")
    assert cli.main(["--rollback", "--apply", "--manifest", str(applied)], settings=settings) == 0
    assert remote_dump(turso) == untouched
