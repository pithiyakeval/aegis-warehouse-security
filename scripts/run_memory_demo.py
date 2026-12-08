"""Demo: the brain REMEMBERS, then the owner asks questions.

Run:  python scripts/run_memory_demo.py
"""
from datetime import datetime

from aegis.infrastructure.database.sqlite.observation_repository import SQLiteObservationRepository
from aegis.infrastructure.perception.keyword_reader import read_observation
from aegis.infrastructure.simulation.demo_scenario import build_day_story


def name(d) -> str:
    return " ".join(w for w in (d.colour, d.label) if w)


def show(title: str, rows: list[dict]) -> None:
    print(f"\n  {title}")
    if not rows:
        print("    (nothing found)")
    for r in rows:
        who = " ".join(w for w in (r["colour"], r["label"]) if w)
        flag = " [UNIDENTIFIED]" if r["unidentified"] else ""
        print(f"    {r['ts'][5:16].replace('T', ' ')}  {r['location']:<7} {who}{flag}")


def main() -> None:
    # In-memory notebook; SQLiteObservationRepository("brain.db") would keep it on disk.
    mem = SQLiteObservationRepository()

    print("=" * 78)
    print(" PART 1 - THE DAY HAPPENS (brain saves + remembers each frame)")
    print("=" * 78)
    for obs in build_day_story():
        parsed = read_observation(obs)
        sightings = mem.save(parsed)
        stamp = f"{parsed.timestamp:%d %b %H:%M}"
        if not sightings:
            print(f"{stamp}  {parsed.location:<7} quiet frame - indexed, nothing to remember")
            continue
        for s in sightings:
            note = f"{name(s.detection)}: visit #{s.visit_no} today"
            if s.is_new_visit and s.visit_no > 1:
                note += f"  <-- REPEAT (last seen {s.previously_seen:%H:%M})"
            elif not s.is_new_visit:
                note += f"  (still here, {s.dwell_minutes:.0f} min so far)"
            print(f"{stamp}  {parsed.location:<7} {note}")

    print("\n" + "=" * 78)
    print(" PART 2 - THE OWNER ASKS QUESTIONS NEXT MORNING")
    print("=" * 78)
    show('"Show all truck events"', mem.search(label="truck"))
    show('"Show all vehicles that entered yesterday"',
         mem.search(object_type="vehicle", start=datetime(2026, 12, 6),
                    end=datetime(2026, 12, 6, 23, 59)))
    show('"Was there any suspicious activity near Gate A?"',
         mem.search(location="Gate A", object_type="person"))
    show('"What happened between midnight and 2 AM?"',
         mem.search(start=datetime(2026, 12, 7, 0, 0), end=datetime(2026, 12, 7, 2, 0)))

    print(f"\n  \"What objects were in the video?\"\n    {mem.object_summary()}")
    print(f"\n  Frames indexed in total (quiet ones too): {len(mem.frames())}")
    print("=" * 78)


if __name__ == "__main__":
    main()
