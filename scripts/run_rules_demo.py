"""Demo: the rules judge the drone's day.

Run:  python scripts/run_rules_demo.py
"""
from aegis.domain.security_rules.engine import evaluate
from aegis.infrastructure.database.sqlite.observation_repository import SQLiteObservationRepository
from aegis.infrastructure.perception.keyword_reader import read_observation
from aegis.infrastructure.simulation.demo_scenario import build_day_story


def main() -> None:
    mem = SQLiteObservationRepository()
    total = 0

    print("=" * 78)
    print(" THE DAY, JUDGED BY THE 7 RULES (raw hits - incidents will merge them)")
    print("=" * 78)
    for obs in build_day_story():
        parsed = read_observation(obs)
        hits = evaluate(parsed, mem.save(parsed))
        stamp = f"{parsed.timestamp:%d %b %H:%M}"
        if not hits:
            seen = ", ".join(d.label for d in parsed.detections) or "nothing unusual"
            print(f"{stamp}  {parsed.location:<7} ok - {seen}")
            continue
        for h in hits:
            total += 1
            print(f"{stamp}  {parsed.location:<7} [{h.level.name:<8}] rule {h.rule_id}: {h.title}")
            print(f"{'':22}why: {h.reason}")
            print(f"{'':22}do : {h.recommendation}")
    print("=" * 78)
    print(f" {total} raw hits. Notice the person at Gate A fired 4 times (00:30-00:36).")
    print(" Step 5 (incidents) will turn that into ONE alert that escalates.")
    print("=" * 78)


if __name__ == "__main__":
    main()
