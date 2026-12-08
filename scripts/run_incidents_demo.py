"""Demo: the complete brain. This is what the warehouse owner actually sees.

Run:  python scripts/run_incidents_demo.py
"""
from aegis.bootstrap.container import build_pipeline
from aegis.infrastructure.simulation.demo_scenario import build_day_story


def main() -> None:
    brain = build_pipeline()

    print("=" * 78)
    print(" PART 1 - NOTIFICATIONS THE OWNER RECEIVES (only when something is NEW)")
    print("=" * 78)
    for obs in build_day_story():
        result = brain.process(obs)
        stamp = f"{obs.timestamp:%d %b %H:%M}"
        if not result.notifications:
            note = "ok" if not result.hits else "(same incident, no new message)"
            print(f"{stamp}  {obs.drone_location:<7} {note}")
            continue
        for n in result.notifications:
            print(f"{stamp}  {obs.drone_location:<7} {n.kind:<9} {n.headline()}")
            print(f"{'':22}why: {n.reason}")
            print(f"{'':22}do : {n.recommendation}")

    print("\n" + "=" * 78)
    print(" PART 2 - INCIDENT BOARD")
    print("=" * 78)
    for inc in brain.incidents.incidents:
        print(f"#{inc.id} [{inc.level.name:<8}] {inc.status:<6} {inc.location:<7} "
              f"{inc.opened_at:%d %b %H:%M}  ({inc.observations} frame(s), "
              f"{inc.duration_minutes:.0f} min)")
        for line in inc.timeline:
            print(f"      {line}")

    s = brain.stats()
    print("\n" + "=" * 78)
    print(f" {s['frames']} frames -> {s['raw_rule_hits']} raw rule hits -> "
          f"{s['incidents']} incidents -> {s['notifications_sent']} notifications")
    print("=" * 78)


if __name__ == "__main__":
    main()
