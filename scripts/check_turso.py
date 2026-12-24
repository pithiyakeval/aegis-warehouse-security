"""Check a Turso database for AEGIS before and after deployment.

Credentials come from TURSO_DATABASE_URL and TURSO_AUTH_TOKEN in the environment. They
are never printed, and neither is the database host.

    python scripts/check_turso.py              # READ-ONLY: reachability, latency, schema version, every
                                               # table/index/trigger and its SQL definition against the
                                               # SQLite migrations, foreign keys of existing rows
    python scripts/check_turso.py --workflow   # WRITES: provisions an EMPTY database and runs the SIMULATED
                                               # demo mission end to end. Use a throwaway database.

``--workflow`` refuses any database that already holds missions. Run it against a new,
empty database (``turso db create aegis-compat-check``) rather than production. It
confirms on real Turso what the local tests can only simulate: the schema's SQL (CHECK
with printf, composite foreign keys, triggers), foreign-key enforcement, rollback, and how
long the dashboard's writes take at this network distance.
"""
from __future__ import annotations

import argparse
import sqlite3
import statistics
import sys
import time
from collections.abc import Callable
from typing import Any

from aegis.core.config import Settings
from aegis.core.exceptions import AegisError
from aegis.infrastructure.database.sqlite.schema import LATEST_VERSION
from aegis.infrastructure.database.turso.database import (
    METADATA_TABLE,
    _load_driver,
    expected_schema,
    schema_differences,
)

failures: list[str] = []
DEMO_LOAD_REQUESTS = 170        # HTTP requests to load the demo mission (24 frames, 45 telemetry records)


def report(ok: bool, what: str, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {what}{f' - {detail}' if detail else ''}")
    if not ok:
        failures.append(what)


def note(what: str) -> None:
    """Information for the reader; never a failure."""
    print(f"NOTE  {what}")


def foreign_key_check(conn: Any) -> None:
    """READ-ONLY: rows whose parent is missing (written while enforcement was off, or imported)."""
    try:
        violations = conn.execute("PRAGMA foreign_key_check").fetchall()
    except Exception as exc:        # the server may not support it; that is not a data problem
        note(f"PRAGMA foreign_key_check could not run here ({type(exc).__name__}); existing rows not checked")
        return
    tables = sorted({str(v[0]) for v in violations})
    report(not violations, "existing rows satisfy every foreign key",
           f"{len(violations)} violation(s) in: {', '.join(tables[:8])}" if violations else "")


def safe(exc: BaseException, url: str) -> str:
    """An error message with the database address removed."""
    host = url.removeprefix("libsql://").split("/")[0]
    return f"{type(exc).__name__}: {str(exc).replace(host, '<database>')}"


def read_only_checks(url: str, token: str) -> dict[str, Any]:
    driver = _load_driver()                       # also bounds every request with a timeout
    conn = driver.connect(url, auth_token=token, isolation_level=None)
    try:
        times = []
        for _ in range(3):
            start = time.perf_counter()
            conn.execute("SELECT 1").fetchone()
            times.append(time.perf_counter() - start)
        latency = statistics.median(times)
        report(True, "database reachable with this token", f"median round trip {latency * 1000:.0f} ms")
        master = [tuple(r) for r in conn.execute("SELECT type, name, sql FROM sqlite_master").fetchall()]
        names = {(str(t), str(n)) for t, n, _sql in master}
        version = 0
        if ("table", METADATA_TABLE) in names:
            rows = conn.execute(f"SELECT id, schema_version FROM {METADATA_TABLE}").fetchall()
            report(len(rows) == 1 and int(rows[0][0]) == 1, f"{METADATA_TABLE} holds exactly one version row",
                   f"{len(rows)} row(s)")
            version = next((int(r[1]) for r in rows if int(r[0]) == 1), 0)
        raw_user_version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        explained = (" (expected: user_version is read-only on Turso Cloud, so AEGIS keeps the version in"
                     " its own table and the adapter answers PRAGMA user_version from it)")
        note(f"PRAGMA user_version reads {raw_user_version}; AEGIS records schema v{version} in "
             f"{METADATA_TABLE}" + (explained if raw_user_version != version else ""))
        others = sorted(n for _t, n in names if not n.startswith("sqlite_") and n != METADATA_TABLE)
        conn.execute("PRAGMA foreign_keys = ON")               # this connection only; no data changes
        foreign_keys = conn.execute("PRAGMA foreign_keys").fetchone()[0]
        report(foreign_keys == 1, "foreign-key enforcement can be enabled")
        if version == 0 and not others:
            report(True, "schema state", f"empty: AEGIS provisions schema v{LATEST_VERSION} on first start")
        elif version == LATEST_VERSION:
            diff = schema_differences(expected_schema(), master)
            report(not diff.missing, "schema objects present",
                   f"MISSING {len(diff.missing)}: {', '.join(diff.missing[:8])}" if diff.missing
                   else f"all {len(expected_schema())} tables, indexes and triggers")
            report(not diff.different, f"schema definitions match the SQLite migrations v1-v{LATEST_VERSION}",
                   f"DIFFERENT {len(diff.different)}: {', '.join(diff.different[:8])}" if diff.different
                   else "identical apart from whitespace")
            if diff.extra:
                note(f"objects not created by AEGIS (left untouched): {', '.join(diff.extra[:8])}")
            foreign_key_check(conn)
        elif version == 0:
            report(False, "schema state",
                   f"not empty and unversioned ({len(others)} objects): AEGIS will refuse it")
        else:
            report(False, "schema state", f"AEGIS schema v{version}; this code needs v{LATEST_VERSION}: "
                                          "AEGIS will refuse it (no automatic remote upgrade)")
        missions = 0
        if ("table", "missions") in names:
            missions = int(conn.execute("SELECT COUNT(*) FROM missions").fetchone()[0])
        return {"version": version, "others": others, "missions": missions, "latency": latency}
    finally:
        conn.close()


def timed(what: str, action: Callable[[], Any]) -> Any:
    start = time.perf_counter()
    result = action()
    seconds = time.perf_counter() - start
    report(True, what, f"{seconds:.1f} s" + ("  (slow: see the latency note below)" if seconds > 20 else ""))
    return result


def expect_refused(db: Any, what: str, sql: str, args: tuple[Any, ...]) -> None:
    try:
        with db.write() as tx:
            tx.execute(sql, args)
    except sqlite3.IntegrityError:
        report(True, what)
    else:
        report(False, what, "the database accepted it")


def workflow_checks() -> None:
    from aegis.bootstrap.container import (
        DEMO_MISSION_ID,
        build_evidence_service,
        build_incident_reviews,
        build_mission_analysis,
        build_video_intelligence,
        schema_version_of,
    )
    from aegis.domain.incidents.review import ReviewStatus

    settings = Settings.from_env()
    video = timed("open (and provision if empty)", lambda: build_video_intelligence(settings))
    reviews = build_incident_reviews(settings)
    try:
        report(reviews._database is video._database, "mission and review stores share one connection")
        report(schema_version_of(video) == LATEST_VERSION, f"schema version {LATEST_VERSION}")
        timed("load the SIMULATED demo mission", video.load_demo_mission)
        timed("correlate telemetry",
              lambda: video.ingestion.correlate_mission(DEMO_MISSION_ID, settings.telemetry_tolerance))
        analysis = timed("analyse the mission",
                         lambda: build_mission_analysis(video).analyse(DEMO_MISSION_ID))
        incidents = build_evidence_service(video).list_incidents(DEMO_MISSION_ID).items
        report(bool(incidents), "incidents stored and read back",
               f"{len(incidents)} incident(s), outcome {analysis.outcome}")
        if incidents:
            ref = incidents[0].incident.incident_id
            timed("review an incident", lambda: reviews.service.change_status(
                ref, ReviewStatus.ACKNOWLEDGED, actor="compat-check"))
        db = video._database
        expect_refused(db, "foreign keys enforced (detection of a missing frame refused)",
                       "INSERT INTO detections (frame_id, ts, day, location, object_type, label, entity_key, "
                       "visit_no, visit_start) VALUES (?, 't', 'd', 'l', 'o', 'l', 'k', 1, 't')",
                       (987654321,))
        expect_refused(db, "CHECK constraints enforced (empty note author refused)",
                       "INSERT INTO incident_notes (incident_reference, author, text, created_at) "
                       "VALUES (?, '', 'x', 't')", ("compat-check",))
        expect_refused(db, "append-only audit trigger enforced",
                       "DELETE FROM incident_audit WHERE id > ?", (0,))
        before = db.scalar("SELECT COUNT(*) FROM incident_notes")
        try:
            with db.write() as tx:
                tx.execute("INSERT INTO incident_notes (incident_reference, author, text, created_at) "
                           "VALUES ('compat-check', 'compat-check', 'rolled back', 't')")
                raise RuntimeError("rollback probe")
        except RuntimeError:
            pass
        report(db.scalar("SELECT COUNT(*) FROM incident_notes") == before, "a failed write is rolled back")
    finally:
        video.close()
        reviews.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check a Turso database for AEGIS.")
    parser.add_argument("--workflow", action="store_true",
                        help="also WRITE: provision an empty database and run the simulated demo mission")
    args = parser.parse_args(argv)
    try:
        settings = Settings.from_env()
    except AegisError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2
    url, token = settings.turso_database_url, settings.turso_auth_token
    if not url or not token:
        print("Set TURSO_DATABASE_URL and TURSO_AUTH_TOKEN first (they are not printed).", file=sys.stderr)
        return 2
    failures.clear()
    latency = None
    try:
        state = read_only_checks(url, token)
        latency = state["latency"]
        if args.workflow:
            if state["missions"]:
                print(f"Refusing --workflow: the database already holds {state['missions']} mission(s). "
                      "Use a new, empty database.", file=sys.stderr)
                return 2
            workflow_checks()
    except Exception as exc:            # report, never a stack trace with connection details
        report(False, "check aborted", safe(exc, url))
    if latency is not None:
        print(f"\nLatency note: one HTTPS request takes ~{latency * 1000:.0f} ms here, and loading the demo "
              f"mission sends about {DEMO_LOAD_REQUESTS}. If the timings above are too slow, host the "
              "database in a region close to the app.")
    print("\nRESULT:", ("FAILED - " + "; ".join(failures)) if failures else "all checks passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
