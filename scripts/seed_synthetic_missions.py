"""Seed the SIMULATED synthetic fleet (AEGIS-SYN-001..012) through the normal evidence chain.

    python scripts/seed_synthetic_missions.py                          # dry run (in memory)
    python scripts/seed_synthetic_missions.py --manifest syn.json      # dry run, write the manifest
    python scripts/seed_synthetic_missions.py --check                  # read-only check of the target
    python scripts/seed_synthetic_missions.py --apply --manifest syn.json
    python scripts/seed_synthetic_missions.py --rollback --manifest syn.json            # read-only plan
    python scripts/seed_synthetic_missions.py --rollback --manifest syn.json --apply    # remove

Without ``--apply`` nothing is written anywhere. The default dry run builds the fleet in a
private in-memory database, imports and analyses it with the existing services and prints
the exact manifest and counts. ``--check`` and a rollback without ``--apply`` only READ
the target.

Target: ``--database FILE`` is a SQLite file; otherwise the configured database (Turso
when its credentials are configured, else AEGIS_DATABASE_PATH), exactly as the API uses it.
Nothing about the target (URL, token, path) is printed beyond its kind and file name.

Evidence chain. Each mission is stored with MissionIngestion (create, start, frames in
order, telemetry, complete or fail, correlate) and analysed with MissionAnalysis. Rule
hits and incidents come only from that analysis; no review, note or audit record is ever
written.

Safety:
  - only IDs of the ``AEGIS-SYN-`` fleet are written or removed;
  - before any write every fleet ID is checked: an existing mission that is not this
    seed batch's simulated mission (with identical details) stops the run, nothing written;
  - a mission already seeded is verified, not rewritten (repeat runs write nothing);
  - the analysis settings must match those of a stored AEGIS-DEMO-001 analysis, if any;
  - every other mission's records and all review tables are snapshotted before and
    compared after, and any difference is reported as a failure;
  - rollback removes only the manifest's missions, only if each is simulated, carries
    this seed batch, holds exactly the manifest's frames and telemetry, and has no
    review, note or audit record (human work is never deleted).

Failures. Each mission is stored in many small transactions (create, start, one per
frame, telemetry, complete or fail, correlation, analysis), so an interrupted apply keeps
the steps that succeeded. A refusal says where it stopped (mission and step), and for a
database failure a secret-safe diagnostic (stage, error class and code, redacted message)
and whether the failed operation stored nothing or its outcome is UNKNOWN (a commit the
database did not confirm). ``--check`` lists every fleet mission that already has records
in any table, as complete or PARTIAL. Re-running ``--apply`` resumes: every step is
idempotent, and an analysed mission is only verified.

Completeness. A mission is complete only when EVERY seed table (SEED_TABLES, analysis
records included) holds exactly what the generator's mission produces: the expected counts
come from the same fleet seeded and analysed in a private in-memory database with the same
analysis settings, so a table a mission legitimately leaves empty (a zero-incident mission's
rule hits, incidents, evidence and notifications) is expected to be empty. Otherwise it is
absent (no row anywhere), orphaned (rows whose parent rows are missing; refused before any
write) or partial (anything else; ``--check`` shows each table as found/expected). An apply
re-checks every mission this way after writing and fails verification if one is not complete.

Exit codes: 0 done, 1 refused or verification failed, 2 usage.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path
from typing import Any

from aegis.application.mission_analysis import AnalysisOutcome, MissionAnalysis
from aegis.application.video import IngestOutcome, MissionIngestion
from aegis.bootstrap.container import (
    DEMO_MISSION_ID,
    VideoIntelligence,
    build_mission_analysis,
    build_video_intelligence,
)
from aegis.core.config import IN_MEMORY_DATABASE, Settings
from aegis.core.exceptions import AegisError
from aegis.domain.telemetry import CorrelationQuality
from aegis.domain.video import MissionRecording, MissionStatus, VideoMission
from aegis.infrastructure.database.turso.database import NOT_WRITTEN, OUTCOME_UNKNOWN
from aegis.infrastructure.simulation.synthetic_fleet import (
    FLEET_IDS,
    SCENARIO,
    SEED_BATCH,
    SYNTHETIC_PREFIX,
    MissionPlan,
    fleet_fingerprint,
    fleet_recordings,
)

MANIFEST_VERSION = 1
PROTECTED_MISSIONS = ("AEGIS-DEMO-001", "AEGIS-SCRIPTED-DAY")
# Tables whose rows belong to a mission through a mission_id column.
MISSION_TABLES = ("missions", "video_frames", "telemetry", "frame_telemetry", "mission_analyses",
                  "analysed_frames", "rule_hits", "mission_incidents", "incident_evidence",
                  "incident_notifications")
# Tables whose rows belong to a mission through a frame_id that starts with the mission ID.
FRAME_TABLES = ("frame_detections", "rule_hit_basis")
# Every table the seed writes, and for each the tables its rows cannot exist without: its
# foreign keys whose columns are never NULL (NOT NULL or primary key), always to the same
# mission's rows. A row whose parent table holds nothing for that mission is an orphan.
SEED_TABLES = MISSION_TABLES + FRAME_TABLES
REQUIRED_PARENTS: dict[str, tuple[str, ...]] = {
    "missions": (),
    "video_frames": ("missions",),
    "telemetry": ("missions",),
    "frame_telemetry": ("missions", "video_frames"),
    "mission_analyses": ("missions",),
    "analysed_frames": ("mission_analyses", "video_frames"),
    "rule_hits": ("analysed_frames",),
    "mission_incidents": ("mission_analyses",),
    "incident_evidence": ("mission_incidents", "rule_hits"),
    "incident_notifications": ("mission_incidents", "incident_evidence"),
    "frame_detections": ("analysed_frames",),
    "rule_hit_basis": ("rule_hits",),           # its analysed_frames key includes a nullable column
}
# Never written by this script, whatever the mission.
UNTOUCHED_TABLES = ("frames", "detections", "incident_reviews", "incident_notes", "incident_audit")
REVIEW_TABLES = ("incident_reviews", "incident_notes", "incident_audit")


class Refused(Exception):
    """A safety check failed; nothing (further) was written."""


class SeedProgress:
    """How far a seed run got, so a failure can say what was done and what was not.
    (A plain class: the tests load this script without registering it as a module.)"""

    def __init__(self, total: int) -> None:
        self.total = total
        self.step = "not started"
        self.mission_id: str | None = None
        self.done: list[str] = []                       # missions seeded or verified in this run

    def at(self, step: str) -> None:
        self.step = step

    def describe(self) -> str:
        where = f"{self.mission_id} ({self.step})" if self.mission_id else self.step
        return (f"Stopped at {where}; {len(self.done)} of {self.total} missions seeded or verified "
                "in this run.")


# ---------------------------------------------------------------- target
def open_target(settings: Settings, database: str | None) -> tuple[VideoIntelligence, str]:
    """The store to seed and a printable description that reveals no secret or full path."""
    if database is not None:
        store = build_video_intelligence(settings, database_path=database)
        return store, f"SQLite file {Path(database).name}"
    store = build_video_intelligence(settings)
    kind = "configured Turso database" if settings.uses_turso else \
        f"configured SQLite file {Path(store.database_path).name}"
    return store, kind


def _db(store: VideoIntelligence) -> Any:
    return store._database


def _placeholders(values: Sequence[object]) -> str:
    return ",".join("?" * len(values))


def _ids_of(store: VideoIntelligence, table: str, column: str, mission_id: str, order: str) -> list[str]:
    rows = _db(store).query(f"SELECT {column} FROM {table} WHERE mission_id = ? ORDER BY {order}",
                            (mission_id,))
    return [str(r[0]) for r in rows]


def _digest(rows: Sequence[Sequence[object]]) -> str:
    text = json.dumps([[None if v is None else str(v) for v in row] for row in rows], separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def protected_snapshot(store: VideoIntelligence, batch: Sequence[str]) -> dict[str, Any]:
    """Counts and digests of every record that is NOT one of `batch`'s missions.

    Taken before and after a write; any difference means something outside the batch changed.
    """
    db, ids = _db(store), list(batch)
    if len({len(i) for i in ids}) > 1:
        raise Refused("Fleet IDs must all have the same length.")
    marks = _placeholders(ids)
    prefixes = [f"{i}-" for i in ids]
    prefix_len = len(prefixes[0]) if prefixes else 1
    snap: dict[str, Any] = {}
    for table in MISSION_TABLES:
        snap[f"{table}.rows"] = int(db.query(
            f"SELECT COUNT(*) FROM {table} WHERE mission_id NOT IN ({marks})", ids)[0][0])
    for table in FRAME_TABLES:
        snap[f"{table}.rows"] = int(db.query(
            f"SELECT COUNT(*) FROM {table} WHERE substr(frame_id, 1, ?) NOT IN ({marks})",
            [prefix_len, *prefixes])[0][0])
    for table in UNTOUCHED_TABLES:
        snap[f"{table}.rows"] = int(db.query(f"SELECT COUNT(*) FROM {table}")[0][0])
    snap["missions.digest"] = _digest(db.query(
        "SELECT mission_id, mission_name, source_id, drone_id, property_id, status, started_at, ended_at,"
        " failure_reason, simulated, metadata, created_at, updated_at FROM missions"
        f" WHERE mission_id NOT IN ({marks}) ORDER BY mission_id", ids))
    snap["mission_analyses.digest"] = _digest(db.query(
        "SELECT mission_id, analysis_version, config_fingerprint, evidence_fingerprint, analysed_at,"
        f" incident_count FROM mission_analyses WHERE mission_id NOT IN ({marks}) ORDER BY mission_id", ids))
    snap["mission_incidents.digest"] = _digest(db.query(
        "SELECT incident_id, level, auto_status, opened_at, last_seen, closed_at, rule_ids"
        f" FROM mission_incidents WHERE mission_id NOT IN ({marks}) ORDER BY incident_id", ids))
    snap["frame_telemetry.digest"] = _digest(db.query(
        "SELECT frame_id, telemetry_id, match_quality, correlated_at FROM frame_telemetry"
        f" WHERE mission_id NOT IN ({marks}) ORDER BY frame_id", ids))
    snap["incident_reviews.digest"] = _digest(db.query(
        "SELECT incident_reference, status, assignee, version, updated_at FROM incident_reviews"
        " ORDER BY incident_reference"))
    snap["incident_audit.max_id"] = db.query("SELECT COALESCE(MAX(id), 0) FROM incident_audit")[0][0]
    snap["protected_missions_present"] = sorted(
        str(r[0]) for r in db.query(
            f"SELECT mission_id FROM missions WHERE mission_id IN ({_placeholders(PROTECTED_MISSIONS)})",
            list(PROTECTED_MISSIONS)))
    return snap


def snapshot_differences(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    return [k for k in sorted(set(before) | set(after)) if before.get(k) != after.get(k)]


def review_references(store: VideoIntelligence, mission_id: str) -> int:
    """Review, note and audit records that refer to one of the mission's incidents."""
    prefix = f"{mission_id}-"
    return sum(int(_db(store).query(
        f"SELECT COUNT(*) FROM {table} WHERE substr(incident_reference, 1, ?) = ?",
        (len(prefix), prefix))[0][0]) for table in REVIEW_TABLES)


def batch_records(store: VideoIntelligence, batch: Sequence[str]) -> dict[str, Counter[str]]:
    """Read-only. Rows per batch mission in EVERY table the seed writes (MISSION_TABLES by
    mission_id, FRAME_TABLES by frame ID prefix), so partial records are never invisible."""
    db, ids = _db(store), list(batch)
    if len({len(i) for i in ids}) > 1:
        raise Refused("Fleet IDs must all have the same length.")
    found: dict[str, Counter[str]] = {mid: Counter() for mid in ids}
    marks = _placeholders(ids)
    for table in MISSION_TABLES:
        for mid, count in db.query(f"SELECT mission_id, COUNT(*) FROM {table}"
                                   f" WHERE mission_id IN ({marks}) GROUP BY mission_id", ids):
            found[str(mid)][table] = int(count)
    owner = {f"{i}-": i for i in ids}
    prefix_len = len(next(iter(owner))) if owner else 1
    for table in FRAME_TABLES:
        for prefix, count in db.query(f"SELECT substr(frame_id, 1, ?), COUNT(*) FROM {table}"
                                      f" WHERE substr(frame_id, 1, ?) IN ({marks}) GROUP BY 1",
                                      [prefix_len, prefix_len, *owner]):
            found[owner[str(prefix)]][table] = int(count)
    return found


def expected_records(settings: Settings,
                     fleet: Sequence[tuple[MissionPlan, MissionRecording]]) -> dict[str, Counter[str]]:
    """What each fleet mission holds in EVERY seed table once complete, counted from the generator's
    own missions imported and analysed with the existing services in a private in-memory database,
    with the same analysis settings (nothing is written anywhere). A table a mission legitimately
    leaves empty (no rule hit, so no incident, evidence or notification) is expected to hold 0."""
    scratch = build_video_intelligence(settings, database_path=IN_MEMORY_DATABASE)
    try:
        seed(scratch, fleet)
        return batch_records(scratch, [plan.mission_id for plan, _ in fleet])
    finally:
        scratch.close()


def orphaned_tables(counts: Counter[str]) -> list[str]:
    """'<table> without <parent>' for every seed table holding rows whose parent table holds none."""
    return [f"{table} without {parent}" for table in SEED_TABLES if counts[table]
            for parent in REQUIRED_PARENTS[table] if not counts[parent]]


def record_state(counts: Counter[str], expected: Counter[str]) -> str:
    """'absent' (no row in any seed table), 'orphaned' (rows without their parent rows),
    'complete' (every seed table holds exactly the expected count, zeros included) or 'partial'."""
    if not any(counts[table] for table in SEED_TABLES):
        return "absent"
    if orphaned_tables(counts):
        return "orphaned"
    return "complete" if all(counts[t] == expected[t] for t in SEED_TABLES) else "partial"


def incomplete_missions(records: dict[str, Counter[str]], expected: dict[str, Counter[str]]) -> list[str]:
    """After an apply: every fleet mission that is not complete in every seed table."""
    return [f"{mid}: {record_state(records[mid], expected[mid])} "
            f"({describe_records(records[mid], expected[mid])})"
            for mid in expected if record_state(records[mid], expected[mid]) != "complete"]


def fleet_record_report(settings: Settings, fleet: Sequence[tuple[MissionPlan, MissionRecording]],
                        records: dict[str, Counter[str]]) -> list[str]:
    """The --check lines on fleet records already stored: none, or one line per mission that has
    any (complete, PARTIAL or ORPHANED, every differing table as found/expected) and what to do
    about it. Orphaned records are refused by the preflight, which says which tables they are in."""
    present = [plan.mission_id for plan, _ in fleet if any(records[plan.mission_id].values())]
    if not present:
        return ["  fleet records already stored: none (checked in every table the seed writes)"]
    rows = sum(sum(records[mid].values()) for mid in present)
    tables = len({t for mid in present for t, n in records[mid].items() if n})
    lines = [f"  fleet records already stored: {rows} row(s) in {tables} table(s) for {len(present)} "
             "mission(s)",
             f"  expected per mission: all {len(SEED_TABLES)} seed tables, counted from a private "
             "in-memory dry run with these analysis settings"]
    expected = expected_records(settings, fleet)
    unfinished: list[str] = []                 # partial, not analysed: an interrupted run
    analysed: list[str] = []                   # partial, yet an analysis is stored
    for mid in present:
        state = record_state(records[mid], expected[mid])
        label = {"complete": "complete", "partial": "PARTIAL"}.get(state, state.upper())
        lines.append(f"    {mid}: {label} ({describe_records(records[mid], expected[mid])})")
        if state == "partial":
            (analysed if records[mid]["mission_analyses"] else unfinished).append(mid)
    if unfinished:
        lines.append("  Partial missions left by an interrupted run are finished by re-running --apply "
                     "(every step is idempotent). Rollback refuses a mission whose frames or telemetry "
                     "differ from its manifest.")
    if analysed:
        lines.append(f"  {', '.join(analysed)}: an analysis is stored but its records differ from what these "
                     "analysis settings produce. An interrupted run cannot cause this (each analysis is "
                     "stored in one transaction) and --apply never overwrites it: inspect it first.")
    return lines


def describe_records(counts: Counter[str], expected: Counter[str]) -> str:
    """Complete: the total. Otherwise every table that differs, as found/expected."""
    differ = [f"{t} {counts[t]}/{expected[t]}" for t in SEED_TABLES if counts[t] != expected[t]]
    if not differ:
        return f"all {len(SEED_TABLES)} seed tables match the generated mission, {sum(counts.values())} rows"
    return (f"{len(SEED_TABLES) - len(differ)} of {len(SEED_TABLES)} seed tables match; "
            f"found/expected: {', '.join(differ)}")


# ---------------------------------------------------------------- seeding
def _is_batch_mission(mission: VideoMission) -> bool:
    return (mission.simulated and mission.mission_id.startswith(SYNTHETIC_PREFIX)
            and mission.metadata.get("seed_batch") == SEED_BATCH
            and mission.metadata.get("data_origin") == "simulated")


def preflight(store: VideoIntelligence, analysis: MissionAnalysis,
              fleet: Sequence[tuple[MissionPlan, MissionRecording]]) -> dict[str, str]:
    """Read-only. Plan per mission ("insert" or "verify"); Refused if anything is unsafe."""
    ingestion = store.ingestion
    plan_of: dict[str, str] = {}
    records = batch_records(store, FLEET_IDS)
    problems = [f"{mid}: orphaned records ({', '.join(tables)}); never seeded over, inspect them first"
                for mid in FLEET_IDS if (tables := orphaned_tables(records[mid]))]
    for plan, rec in fleet:
        mid = plan.mission_id
        if not mid.startswith(SYNTHETIC_PREFIX) or mid not in FLEET_IDS:
            problems.append(f"{mid}: outside the {SYNTHETIC_PREFIX} fleet namespace")
            continue
        stored = ingestion._missions.get(mid)
        if stored is None:
            plan_of[mid] = "insert"
            continue
        if not _is_batch_mission(stored):
            problems.append(f"{mid}: an existing mission that is not seed batch {SEED_BATCH}; "
                            "never overwritten")
            continue
        identity = ("mission_name", "source_id", "drone_id", "property_id", "simulated", "metadata")
        if any(getattr(stored, f) != getattr(rec.mission, f) for f in identity):
            problems.append(f"{mid}: stored with different details than this generator produces")
            continue
        stored_analysis = analysis.get(mid)
        if stored_analysis is not None and \
                stored_analysis.config_fingerprint != analysis.settings.fingerprint():
            problems.append(f"{mid}: already analysed with different analysis settings")
            continue
        plan_of[mid] = "verify"
    reference = analysis.get(DEMO_MISSION_ID)
    if reference is not None:
        ours = {k: v for k, v in analysis.settings.as_dict().items() if k != "analysis_version"}
        theirs = {k: v for k, v in reference.settings.items() if k != "analysis_version"}
        if ours != theirs:
            changed = sorted(k for k in set(ours) | set(theirs) if ours.get(k) != theirs.get(k))
            problems.append(f"analysis settings differ from the stored {DEMO_MISSION_ID} analysis "
                            f"({', '.join(changed)}); seeded incidents would not be comparable")
    if problems:
        raise Refused("; ".join(problems))
    return plan_of


def seed_mission(ingestion: MissionIngestion, analysis: MissionAnalysis, plan: MissionPlan,
                 rec: MissionRecording, tolerance: timedelta,
                 progress: SeedProgress | None = None) -> dict[str, Any]:
    """Import and analyse one mission with the existing services. Safe to repeat or resume:
    each step is idempotent, and an analysed mission is only re-verified (its correlation
    is not recomputed, so a repeat run writes nothing)."""
    progress = progress or SeedProgress(total=1)
    mid = plan.mission_id
    progress.at("create")
    created = ingestion.create_mission(rec.mission)
    progress.at("start")
    ingestion.start_mission(mid, rec.started_at)
    progress.at("frames")
    frames: Counter[IngestOutcome] = Counter(
        ingestion.ingest_frame(f).outcome for f in sorted(rec.frames, key=lambda f: f.frame_number))
    progress.at("telemetry")
    telemetry = ingestion.ingest_telemetry(mid, rec.telemetry)
    if plan.failure_reason is not None:
        progress.at("fail")
        ingestion.fail_mission(mid, rec.ended_at, plan.failure_reason)
    else:
        progress.at("complete")
        ingestion.complete_mission(mid, rec.ended_at)
    correlated = False
    if analysis.get(mid) is None:
        progress.at("correlate")
        ingestion.correlate_mission(mid, tolerance)
        correlated = True
    progress.at("analyse")
    result = analysis.analyse(mid)
    return {"mission": created.outcome.value, "frames_inserted": frames[IngestOutcome.INSERTED],
            "frames_already_stored": frames[IngestOutcome.DUPLICATE],
            "telemetry_inserted": telemetry.inserted, "telemetry_already_stored": telemetry.duplicates,
            "correlated": correlated, "analysis": result.outcome.value}


def mission_entry(store: VideoIntelligence, analysis: MissionAnalysis, plan: MissionPlan) -> dict[str, Any]:
    """What is stored for one fleet mission, read back from the database."""
    mid = plan.mission_id
    mission = store.ingestion._missions.get(mid)
    stored = analysis.get(mid)
    if mission is None or stored is None:
        raise Refused(f"{mid}: not stored and analysed")
    quality = Counter(str(r[0]) for r in _db(store).query(
        "SELECT match_quality FROM frame_telemetry WHERE mission_id = ?", (mid,)))
    conflicts = int(_db(store).query(
        "SELECT COUNT(*) FROM frame_telemetry WHERE mission_id = ? AND location_conflict = 1", (mid,))[0][0])
    return {
        "mission_id": mid, "mission_name": mission.mission_name, "scenario": plan.scenario,
        "status": mission.status.value, "simulated": mission.simulated, "drone_id": mission.drone_id,
        "started_at": mission.started_at.isoformat() if mission.started_at else None,
        "ended_at": mission.ended_at.isoformat() if mission.ended_at else None,
        "failure_reason": mission.failure_reason,
        "seed_batch": mission.metadata.get("seed_batch"),
        "frames": mission.frame_count,
        "telemetry": len(_ids_of(store, "telemetry", "telemetry_id", mid, "sequence")),
        "correlation": {q.value: quality.get(q.value, 0) for q in CorrelationQuality},
        "location_conflicts": conflicts,
        "expected_rules": sorted(plan.expected_rules),
        "rules_fired": sorted({h.rule_id for h in stored.hits}),
        "rule_hits": len(stored.hits),
        "incidents": [{"incident_id": i.incident_id, "level": i.level.name, "key": i.incident_key,
                       "rules": sorted(i.rule_ids)} for i in stored.incidents],
        "notifications": len(stored.notifications),
        "evidence_fingerprint": stored.evidence_fingerprint,
        "frame_ids": _ids_of(store, "video_frames", "frame_id", mid, "frame_number"),
        "telemetry_ids": _ids_of(store, "telemetry", "telemetry_id", mid, "sequence"),
    }


def build_manifest(store: VideoIntelligence, analysis: MissionAnalysis,
                   fleet: Sequence[tuple[MissionPlan, MissionRecording]]) -> dict[str, Any]:
    missions = [mission_entry(store, analysis, plan) for plan, _ in fleet]
    levels: Counter[str] = Counter(i["level"] for m in missions for i in m["incidents"])
    quality: Counter[str] = Counter()
    for m in missions:
        quality.update(m["correlation"])
    totals = {
        "missions": len(missions),
        "completed": sum(m["status"] == MissionStatus.COMPLETED.value for m in missions),
        "failed": sum(m["status"] == MissionStatus.FAILED.value for m in missions),
        "frames": sum(m["frames"] for m in missions),
        "telemetry": sum(m["telemetry"] for m in missions),
        "correlation": dict(sorted(quality.items())),
        "location_conflicts": sum(m["location_conflicts"] for m in missions),
        "rule_hits": sum(m["rule_hits"] for m in missions),
        "incidents": sum(len(m["incidents"]) for m in missions),
        "incidents_by_level": {lvl: levels.get(lvl, 0) for lvl in ("CRITICAL", "HIGH", "MEDIUM", "LOW")},
        "notifications": sum(m["notifications"] for m in missions),
        "incident_reviews": 0,
    }
    return {"manifest_version": MANIFEST_VERSION, "seed_batch": SEED_BATCH, "scenario": SCENARIO,
            "id_prefix": SYNTHETIC_PREFIX, "fleet_fingerprint": fleet_fingerprint(),
            "analysis_config_fingerprint": analysis.settings.fingerprint(),
            "analysis_settings": analysis.settings.as_dict(), "totals": totals, "missions": missions}


def seed(store: VideoIntelligence, fleet: Sequence[tuple[MissionPlan, MissionRecording]],
         progress: SeedProgress | None = None,
         ) -> tuple[dict[str, Any], list[dict[str, Any]], list[str]]:
    """Preflight, seed every mission, build the manifest from what is stored, and compare the
    protected snapshot. Returns (manifest, per-mission outcomes, snapshot differences).
    ``progress`` is kept up to date, so a caller can report where a failure stopped the run."""
    progress = progress or SeedProgress(total=len(fleet))
    progress.at("snapshot before seeding")
    analysis = build_mission_analysis(store)
    before = protected_snapshot(store, FLEET_IDS)
    progress.at("preflight")
    preflight(store, analysis, fleet)
    tolerance = store.settings.telemetry_tolerance
    outcomes = []
    for plan, rec in fleet:
        progress.mission_id = plan.mission_id
        outcomes.append({"mission_id": plan.mission_id,
                         **seed_mission(store.ingestion, analysis, plan, rec, tolerance, progress)})
        progress.done.append(plan.mission_id)
        progress.mission_id = None
    progress.at("manifest (reading back what is stored)")
    manifest = build_manifest(store, analysis, fleet)
    progress.at("snapshot after seeding")
    differences = snapshot_differences(before, protected_snapshot(store, FLEET_IDS))
    progress.at("finished")
    return manifest, outcomes, differences


def verify_manifest(manifest: dict[str, Any]) -> list[str]:
    """Checks every seeded fleet must pass (the dry run and an applied run alike)."""
    problems = []
    for m in manifest["missions"]:
        if not (m["simulated"] and m["seed_batch"] == SEED_BATCH
                and m["mission_id"].startswith(SYNTHETIC_PREFIX)):
            problems.append(f"{m['mission_id']}: not marked as this simulated seed batch")
        if m["rules_fired"] != m["expected_rules"]:
            problems.append(f"{m['mission_id']}: fired rules {m['rules_fired']}, designed for "
                            f"{m['expected_rules']}")
    return problems


# ---------------------------------------------------------------- rollback
def load_manifest(path: str) -> dict[str, Any]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise Refused(f"Manifest could not be read ({type(exc).__name__}).") from None
    if not isinstance(data, dict) or data.get("seed_batch") != SEED_BATCH \
            or data.get("manifest_version") != MANIFEST_VERSION or not isinstance(data.get("missions"), list):
        raise Refused(f"Not a version-{MANIFEST_VERSION} manifest of seed batch {SEED_BATCH}.")
    for m in data["missions"]:
        if not isinstance(m, dict) or m.get("mission_id") not in FLEET_IDS:
            raise Refused("The manifest names a mission outside the synthetic fleet.")
    return data


def rollback_plan(store: VideoIntelligence, manifest: dict[str, Any]) -> list[tuple[str, str]]:
    """Read-only. (mission ID, "remove" | "absent") per manifest mission; Refused on any doubt."""
    plan: list[tuple[str, str]] = []
    problems: list[str] = []
    for m in manifest["missions"]:
        mid = m["mission_id"]
        stored = store.ingestion._missions.get(mid)
        if stored is None:
            plan.append((mid, "absent"))
            continue
        if not _is_batch_mission(stored):
            problems.append(f"{mid}: stored mission is not seed batch {SEED_BATCH}")
            continue
        if _ids_of(store, "video_frames", "frame_id", mid, "frame_number") != m.get("frame_ids") or \
                _ids_of(store, "telemetry", "telemetry_id", mid, "sequence") != m.get("telemetry_ids"):
            problems.append(f"{mid}: stored frames or telemetry differ from the manifest")
            continue
        if review_references(store, mid):
            problems.append(f"{mid}: has review, note or audit records; human work is never deleted")
            continue
        plan.append((mid, "remove"))
    if problems:
        raise Refused("; ".join(problems))
    return plan


def rollback(store: VideoIntelligence, manifest: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Remove the manifest's missions (cascade). Returns (removed IDs, snapshot differences)."""
    plan = rollback_plan(store, manifest)
    ids = [m["mission_id"] for m in manifest["missions"]]
    before = protected_snapshot(store, ids)
    removed = [mid for mid, action in plan
               if action == "remove" and store.ingestion.remove_simulated_mission(mid)]
    return removed, snapshot_differences(before, protected_snapshot(store, ids))


def remaining_batch_rows(store: VideoIntelligence, ids: Sequence[str]) -> int:
    db, marks = _db(store), _placeholders(ids)
    total = sum(int(db.query(f"SELECT COUNT(*) FROM {t} WHERE mission_id IN ({marks})", list(ids))[0][0])
                for t in MISSION_TABLES)
    prefixes = [f"{i}-" for i in ids]
    total += sum(int(db.query(f"SELECT COUNT(*) FROM {t} WHERE substr(frame_id, 1, ?) IN ({marks})",
                              [len(prefixes[0]), *prefixes])[0][0]) for t in FRAME_TABLES)
    return total


# ---------------------------------------------------------------- output
def write_manifest(path: str, manifest: dict[str, Any]) -> None:
    text = json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
    target = Path(path)
    if target.exists() and target.read_text(encoding="utf-8") != text:
        raise Refused(f"Manifest {target.name} already exists with different content; not overwritten.")
    target.write_text(text, encoding="utf-8")


def print_summary(manifest: dict[str, Any]) -> None:
    t = manifest["totals"]
    print(f"Seed batch {manifest['seed_batch']} ({manifest['scenario']}), fleet fingerprint "
          f"{manifest['fleet_fingerprint'][:16]}, "
          f"analysis config {manifest['analysis_config_fingerprint'][:16]}")
    print(f"{'mission':<14} {'status':<9} {'frames':>6} {'telem':>5} {'hits':>4} {'inc':>3}  rules  scenario")
    for m in manifest["missions"]:
        rules = ",".join(map(str, m["rules_fired"])) or "-"
        print(f"{m['mission_id']:<14} {m['status']:<9} {m['frames']:>6} {m['telemetry']:>5} "
              f"{m['rule_hits']:>4} {len(m['incidents']):>3}  {rules:<6} "
              f"{m['scenario']}")
    print(f"Totals: {t['missions']} missions ({t['completed']} COMPLETED, {t['failed']} FAILED), "
          f"{t['frames']} frames, {t['telemetry']} telemetry, {t['rule_hits']} rule hits, "
          f"{t['incidents']} incidents, {t['notifications']} notifications, {t['incident_reviews']} reviews")
    print("Correlation: " + ", ".join(f"{k} {v}" for k, v in t["correlation"].items())
          + f"; {t['location_conflicts']} location conflict(s)")
    print("Incidents by level: " + ", ".join(f"{k} {v}" for k, v in t["incidents_by_level"].items()))


def _fail(message: str, exc: BaseException | None = None,
          progress: SeedProgress | None = None) -> int:
    """Print the refusal; for a database failure also its secret-safe diagnostic and what is known
    about the outcome; for an apply, where it stopped and how to resume."""
    print(f"Refused: {message}", file=sys.stderr)
    diagnostic = getattr(exc, "diagnostic", None)
    if isinstance(diagnostic, str):
        retried = ", after one retry" if getattr(exc, "retried", False) else ""
        stage = getattr(exc, "stage", "unknown stage")
        print(f"Diagnostic ({stage}{retried}): {diagnostic}", file=sys.stderr)
    outcome = getattr(exc, "outcome", None)
    if outcome == OUTCOME_UNKNOWN:
        print("Outcome: UNKNOWN. The database did not confirm the last save, so it may or may not be "
              "stored. Run --check (read-only) to see what is stored before anything else.", file=sys.stderr)
    elif outcome == NOT_WRITTEN:
        print("Outcome: the failed operation stored nothing (it was rolled back or never started).",
              file=sys.stderr)
    if progress is not None and progress.step not in ("not started", "finished"):
        print(progress.describe(), file=sys.stderr)
        if progress.done or progress.mission_id:
            print("Steps that succeeded before the failure stay stored. --check (read-only) lists every "
                  "fleet mission with records; re-running --apply resumes (every step is idempotent).",
                  file=sys.stderr)
    return 1


# ---------------------------------------------------------------- main
def main(argv: list[str] | None = None, settings: Settings | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seed the simulated synthetic fleet (dry run by default).")
    parser.add_argument("--apply", action="store_true", help="write to the target (default: dry run)")
    parser.add_argument("--check", action="store_true", help="read-only check of the target before seeding")
    parser.add_argument("--rollback", action="store_true", help="remove the missions listed in --manifest")
    parser.add_argument("--manifest", help="manifest JSON file to write (seed) or read (rollback)")
    parser.add_argument("--database", help="SQLite file target (default: the configured database)")
    args = parser.parse_args(argv)
    if args.rollback and not args.manifest:
        parser.error("--rollback needs --manifest")
    if args.check and (args.apply or args.rollback):
        parser.error("--check is read-only; it cannot be combined with --apply or --rollback")
    if args.database == IN_MEMORY_DATABASE and (args.apply or args.check or args.rollback):
        parser.error("an in-memory target would be discarded; the dry run already uses one")

    settings = settings or Settings.from_env()
    fleet = fleet_recordings()

    if not (args.apply or args.check or args.rollback):                       # ---- dry run
        scratch = build_video_intelligence(settings, database_path=IN_MEMORY_DATABASE)
        try:
            manifest, _, diff = seed(scratch, fleet)
        except (AegisError, Refused) as exc:
            return _fail(str(exc), exc)
        finally:
            scratch.close()
        print("DRY RUN: private in-memory database; nothing was written to any database.")
        print_summary(manifest)
        problems = verify_manifest(manifest) + [f"changed outside the batch: {k}" for k in diff]
        if args.manifest:
            try:
                write_manifest(args.manifest, manifest)
            except Refused as exc:
                return _fail(str(exc))
            print(f"Manifest written: {Path(args.manifest).name}")
        return _fail("; ".join(problems)) if problems else 0

    store: VideoIntelligence | None = None
    progress = SeedProgress(total=len(fleet))
    try:
        store, target = open_target(settings, args.database)       # a failure here is refused too
        if args.rollback:                                                     # ---- rollback
            manifest = load_manifest(args.manifest)
            if not args.apply:
                actions = rollback_plan(store, manifest)
                print(f"ROLLBACK PLAN (read-only) for the {target}:")
                for mid, action in actions:
                    print(f"  {mid}: {action}")
                return 0
            removed, diff = rollback(store, manifest)
            left = remaining_batch_rows(store, [m["mission_id"] for m in manifest["missions"]])
            print(f"Rollback on the {target}: removed {len(removed)} mission(s): {', '.join(removed) or '-'}")
            print(f"Records of the manifest missions left: {left}")
            if diff or left:
                return _fail(f"rollback verification failed ({', '.join(diff) or f'{left} rows left'})")
            print("Verified: no record outside the manifest changed.")
            return 0

        if args.check:                                                        # ---- read-only check
            analysis = build_mission_analysis(store)
            report = fleet_record_report(settings, fleet, batch_records(store, FLEET_IDS))
            try:
                steps = Counter(preflight(store, analysis, fleet).values())
            except (AegisError, Refused):
                print(f"CHECK (read-only) of the {target}: NOT safe to seed (reason below).")
                print("\n".join(report))                   # what is stored, even when refused
                raise
            snap = protected_snapshot(store, FLEET_IDS)
            print(f"CHECK (read-only) of the {target}: safe to seed.")
            print(f"  missions to insert: {steps['insert']}, "
                  f"already seeded (verify only): {steps['verify']}")
            print(f"  protected missions present: {', '.join(snap['protected_missions_present']) or 'none'}")
            print(f"  records outside the batch: missions {snap['missions.rows']}, frames "
                  f"{snap['video_frames.rows']}, telemetry {snap['telemetry.rows']}, incidents "
                  f"{snap['mission_incidents.rows']}, reviews {snap['incident_reviews.rows']}")
            print("\n".join(report))
            return 0

        manifest, outcomes, diff = seed(store, fleet, progress)               # ---- apply
        print(f"APPLIED to the {target}.")
        for o in outcomes:
            print(f"  {o['mission_id']}: mission {o['mission'].lower()}, frames +{o['frames_inserted']} "
                  f"(={o['frames_already_stored']}), telemetry +{o['telemetry_inserted']} "
                  f"(={o['telemetry_already_stored']}), analysis {o['analysis'].lower()}")
        print_summary(manifest)
        progress.at("completeness check (every seed table against the generated fleet)")
        problems = verify_manifest(manifest) + [f"changed outside the batch: {k}" for k in diff] \
            + incomplete_missions(batch_records(store, FLEET_IDS), expected_records(settings, fleet))
        if args.manifest:
            write_manifest(args.manifest, manifest)
            print(f"Manifest written: {Path(args.manifest).name}")
        if problems:
            return _fail("; ".join(problems))
        unchanged = all(o["analysis"] == AnalysisOutcome.UNCHANGED.value for o in outcomes)
        print("Verified: no record outside the batch changed."
              + (" Nothing new was written (already seeded)." if unchanged else ""))
        return 0
    except (AegisError, Refused) as exc:
        return _fail(str(exc), exc, progress)
    finally:
        if store is not None:
            store.close()


if __name__ == "__main__":
    raise SystemExit(main())
