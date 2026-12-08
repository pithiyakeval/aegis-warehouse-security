"""The simulated drone: one scripted day at the grain warehouse.

SCRIPTED DEMO DATA. These are hand-written text observations, not live input.

IMPORTANT: the camera text never says "same truck". The camera only says what
it sees. Working out "this is the 2nd visit" is the brain's job (memory).
"""
from __future__ import annotations

from datetime import datetime

from aegis.domain.observations import Observation

DAY1 = "2026-12-06"   # the day of the story
DAY2 = "2026-12-07"   # after midnight


def _obs(day: str, hhmm: str, loc: str, alt: float, batt: int, text: str) -> Observation:
    return Observation(
        timestamp=datetime.fromisoformat(f"{day} {hhmm}"),
        drone_location=loc,
        altitude_m=alt,
        battery_pct=batt,
        camera_text=text,
    )


def build_day_story() -> list[Observation]:
    """The five core moments + quiet frames + a loitering person + low battery."""
    story = [
        # --- Moment 1: truck enters ---
        _obs(DAY1, "09:00", "Gate B", 20, 95, "A blue truck entering the warehouse"),
        # quiet frame: the brain must NOT raise anything here
        _obs(DAY1, "11:00", "Zone D", 25, 88, "Boundary wall clear, nothing unusual"),
        # --- Moment 2: a blue truck again (brain must notice the repeat) ---
        _obs(DAY1, "14:00", "Gate B", 20, 80, "A blue truck entering the warehouse"),
        _obs(DAY1, "17:00", "Gate A", 20, 74, "Main gate quiet, no activity"),
        # --- Moment 3: animal ---
        _obs(DAY1, "20:00", "Zone C", 15, 70, "A stray animal inside the grain storage area"),
        # --- Moment 4: person at night, staying several minutes (incident!) ---
        _obs(DAY2, "00:30", "Gate A", 20, 66, "An unidentified person standing at the gate"),
        _obs(DAY2, "00:31", "Gate A", 20, 66, "An unidentified person standing at the gate"),
        _obs(DAY2, "00:32", "Gate A", 20, 66, "An unidentified person standing at the gate"),
        _obs(DAY2, "00:36", "Gate A", 20, 65, "An unidentified person standing at the gate"),
        # --- Moment 5: smoke ---
        _obs(DAY2, "01:15", "Zone C", 15, 65, "Smoke rising near the grain storage building"),
        # --- Telemetry-only problem: battery low ---
        _obs(DAY2, "03:00", "Zone D", 25, 15, "Boundary wall clear, nothing unusual"),
    ]
    return sorted(story, key=lambda o: o.timestamp)


if __name__ == "__main__":
    for o in build_day_story():
        print(f"{o.timestamp:%d %b %H:%M} | {o.drone_location:7} | "
              f"batt {o.battery_pct:3}% | {o.camera_text}")
