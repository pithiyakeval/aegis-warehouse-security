"""Demo: watch the drone's day go through the reader.

Run:  python scripts/run_demo.py
"""
from aegis.infrastructure.perception.keyword_reader import read_observation
from aegis.infrastructure.simulation.demo_scenario import build_day_story


def describe(parsed) -> str:
    if not parsed.detections:
        return "nothing unusual"
    parts = []
    for d in parsed.detections:
        words = [d.colour, d.label]
        text = " ".join(w for w in words if w)
        extras = []
        if d.activity:
            extras.append(d.activity)
        if d.unidentified:
            extras.append("UNIDENTIFIED")
        parts.append(text + (f" ({', '.join(extras)})" if extras else ""))
    return "; ".join(parts)


def main() -> None:
    print("=" * 78)
    print(" SMART WAREHOUSE SECURITY BRAIN - step 2: drone -> reader")
    print("=" * 78)
    print(f"{'TIME':<13}{'DRONE AT':<10}{'BATT':<6}{'CAMERA SAYS':<42}-> BRAIN READS")
    print("-" * 78)
    for obs in build_day_story():
        p = read_observation(obs)
        print(f"{p.timestamp:%d %b %H:%M}  {p.location:<10}{p.battery_pct:>3}%  "
              f"{p.raw_text[:40]:<42}-> {describe(p)}")
    print("=" * 78)


if __name__ == "__main__":
    main()
