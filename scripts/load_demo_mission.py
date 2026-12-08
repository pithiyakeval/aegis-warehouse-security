"""Load the SIMULATED demo mission (AEGIS-DEMO-001) into a SQLite database file.

    python scripts\\load_demo_mission.py --database data\\aegis.db
    python scripts\\load_demo_mission.py --database data\\aegis.db --reset

Without --database, AEGIS_DATABASE_PATH is used. Loading is repeatable: running it
again writes nothing new. --reset first deletes the demo mission (and only the
demo mission: it is refused for any record not marked simulated).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from aegis.application.video import IngestOutcome
from aegis.bootstrap.container import DEMO_MISSION_ID, build_video_intelligence
from aegis.core.config import IN_MEMORY_DATABASE, Settings
from aegis.core.exceptions import AegisError


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Load the simulated AEGIS demo mission.")
    parser.add_argument("--database", help="SQLite file (default: AEGIS_DATABASE_PATH)")
    parser.add_argument("--reset", action="store_true", help="remove the demo mission before loading it")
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
        if args.reset:
            removed = store.remove_demo_mission()
            print(f"Reset: {'removed' if removed else 'no'} simulated mission {DEMO_MISSION_ID}.")
        report = store.load_demo_mission()
    except AegisError as exc:
        print(f"Not loaded: {exc}", file=sys.stderr)
        return 1
    finally:
        store.close()

    c = report.correlation
    print(f"Database: {path}")
    print(f"Mission {report.mission.mission_id} [SIMULATED]: {report.mission_outcome.value.lower()}, "
          f"status {report.mission.status.value}")
    print(f"Frames:    {report.frames[IngestOutcome.INSERTED]} inserted, "
          f"{report.frames[IngestOutcome.DUPLICATE]} already stored")
    print(f"Telemetry: {report.telemetry.inserted} inserted, {report.telemetry.duplicates} already stored")
    if c is not None:
        quality = ", ".join(f"{q.value} {n}" for q, n in c.counts.items())
        print(f"Correlation (tolerance {c.tolerance_seconds:.0f}s): {quality}; "
              f"{c.location_conflicts} location conflict(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
