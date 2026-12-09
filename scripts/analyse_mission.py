"""Analyse a stored, finished mission and persist its security evidence chain.

    python scripts\\analyse_mission.py --mission AEGIS-DEMO-001 --database data\\aegis.db

Without --database, AEGIS_DATABASE_PATH is used. The mission's frames go through
the keyword reader, the rules engine and incident correlation. Detections, rule
hits, incidents and their evidence are stored with deterministic IDs.

Repeatable: analysing the same mission again with the same settings and evidence
writes nothing. If the settings or the evidence changed, the analysis is refused
and the stored records are kept.

Exit codes: 0 analysed or unchanged; 1 refused (not found, not ready, conflict,
database problem); 2 usage error.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from aegis.application.mission_analysis import AnalysisOutcome
from aegis.bootstrap.container import build_mission_analysis, build_video_intelligence
from aegis.core.config import IN_MEMORY_DATABASE, Settings
from aegis.core.exceptions import AegisError
from aegis.domain.incidents.records import FrameEvaluation, MissionSecurityAnalysis


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Analyse a stored mission and persist its evidence chain.")
    parser.add_argument("--mission", required=True, help="mission ID, e.g. AEGIS-DEMO-001")
    parser.add_argument("--database", help="SQLite file (default: AEGIS_DATABASE_PATH)")
    args = parser.parse_args(argv)

    settings = Settings.from_env()
    path = args.database or settings.database_path
    if path == IN_MEMORY_DATABASE:
        print("Give a database file with --database (or set AEGIS_DATABASE_PATH); an in-memory "
              "database holds no missions and would be discarded when this script exits.", file=sys.stderr)
        return 2
    if not Path(path).is_file():
        print("No database file was found at the given path. Load or import a mission first.",
              file=sys.stderr)
        return 1

    store = build_video_intelligence(settings, database_path=path)
    try:
        result = build_mission_analysis(store).analyse(args.mission)
    except AegisError as exc:
        print(f"Not analysed: {exc}", file=sys.stderr)
        return 1
    finally:
        store.close()

    verb = "analysed and stored" if result.outcome is AnalysisOutcome.CREATED else \
        "already analysed with the same settings and evidence; nothing written"
    print(f"Mission {args.mission}: {verb}.")
    _report(result.analysis)
    return 0


def _report(a: MissionSecurityAnalysis) -> None:
    if not a.frames:
        print("WARNING: the mission has no frames, so nothing was evaluated. No incidents here does NOT "
              "mean nothing happened.")
    partial = a.frames_with(FrameEvaluation.PARTIAL)
    skipped = a.frames_with(FrameEvaluation.NOT_EVALUATED)
    print(f"Frames: {len(a.frames)} analysed ({len(partial)} partially evaluated, "
          f"{len(skipped)} not evaluated); {a.detection_count} detection(s) from text descriptions")
    for f in (*partial, *skipped):
        print(f"  {f.frame_id} {f.timestamp:%H:%M:%S} {f.evaluation.value}: {' '.join(f.limitations)}")
    print(f"Rule hits: {len(a.hits)}")
    for h in a.hits:
        print(f"  {h.hit_id}  rule {h.rule_id} [{h.level.name}] {h.title}")
    print(f"Incidents: {len(a.incidents)}")
    for i in a.incidents:
        closed = f", closed {i.closed_at:%H:%M:%S}" if i.closed_at else ""
        print(f"  {i.incident_id} [{i.level.name}] {i.title} ({i.auto_status.value}{closed}; "
              f"rules {', '.join(map(str, i.rule_ids))}; evidence {', '.join(i.evidence_hit_ids)})")
    # ASCII only: a Windows console may not be able to print other characters.
    print(f"Settings fingerprint {a.config_fingerprint[:12]}..., evidence fingerprint "
          f"{a.evidence_fingerprint[:12]}...")


if __name__ == "__main__":
    raise SystemExit(main())
