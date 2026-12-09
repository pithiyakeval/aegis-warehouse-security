"""Load the dashboard's scripted day as a SIMULATED mission (AEGIS-SCRIPTED-DAY).

    python scripts\\load_scripted_mission.py --database data\\aegis.db
    python scripts\\load_scripted_mission.py --database data\\aegis.db --analyse

Without --database, AEGIS_DATABASE_PATH is used. Each of the scripted day's eleven
text observations becomes one stored frame and one telemetry record (same time, so
the correlation is EXACT). Nothing is invented: no position, heading or image.

Loading is explicit and repeatable: running it again writes nothing new. --analyse
also runs the mission security analysis (also repeatable). The dashboard's session
replay of the scripted day and its reviews are not changed or merged (D6).

Exit codes: 0 loaded (and analysed); 1 refused (conflict, database problem); 2 usage error.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from aegis.application.mission_analysis import AnalysisOutcome
from aegis.application.video import IngestOutcome
from aegis.bootstrap.container import SCRIPTED_MISSION_ID, build_mission_analysis, build_video_intelligence
from aegis.core.config import IN_MEMORY_DATABASE, Settings
from aegis.core.exceptions import AegisError


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Load the scripted day as a simulated mission.")
    parser.add_argument("--database", help="SQLite file (default: AEGIS_DATABASE_PATH)")
    parser.add_argument("--analyse", action="store_true", help="also run the mission security analysis")
    args = parser.parse_args(argv)

    settings = Settings.from_env()
    path = args.database or settings.database_path
    if path == IN_MEMORY_DATABASE:
        print("Give a database file with --database (or set AEGIS_DATABASE_PATH); "
              "an in-memory database would be discarded when this script exits.", file=sys.stderr)
        return 2
    Path(path).parent.mkdir(parents=True, exist_ok=True)

    store = build_video_intelligence(settings, database_path=path)
    try:
        report = store.load_scripted_mission()
        analysis = build_mission_analysis(store).analyse(SCRIPTED_MISSION_ID) if args.analyse else None
    except AegisError as exc:
        print(f"Not loaded: {exc}", file=sys.stderr)
        return 1
    finally:
        store.close()

    print(f"Database: {path}")
    print(f"Mission {report.mission.mission_id} [SIMULATED, scripted text observations]: "
          f"{report.mission_outcome.value.lower()}, status {report.mission.status.value}")
    print(f"Frames:    {report.frames[IngestOutcome.INSERTED]} inserted, "
          f"{report.frames[IngestOutcome.DUPLICATE]} already stored")
    print(f"Telemetry: {report.telemetry.inserted} inserted, {report.telemetry.duplicates} already stored")
    if analysis is not None:
        a = analysis.analysis
        verb = "analysed and stored" if analysis.outcome is AnalysisOutcome.CREATED else \
            "already analysed; nothing written"
        print(f"Analysis (version {a.analysis_version}): {verb}. {len(a.hits)} rule hit(s), "
              f"{len(a.incidents)} incident(s), {len(a.notifications)} notification(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
