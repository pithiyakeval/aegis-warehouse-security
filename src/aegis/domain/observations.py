"""Observations and detections: what a source reports and what AEGIS reads from it.

``Observation``        one moment reported by a drone: WHEN, WHERE, telemetry, and
                       WHAT its camera describes (text for now, not video).
``Detection``          one thing read from an observation (a blue truck, a person).
``ParsedObservation``  the ONE common structure every reader must produce, so
                       memory, rules and incidents never care which reader ran.

These are Pydantic models because they sit on the ingestion boundary and their
field constraints (battery 0-100, known object types) are validation rules.
"""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

ObjectType = Literal["person", "vehicle", "animal", "smoke", "fire"]

# Every object label AEGIS knows -> its object type. Readers map text onto these
# labels and the copilot uses them to understand questions, so the vocabulary is
# part of the domain rather than of any one reader.
OBJECT_LABELS: dict[str, ObjectType] = {
    # people
    "person": "person", "man": "person", "woman": "person", "people": "person",
    "individual": "person", "intruder": "person", "worker": "person",
    "figure": "person", "persons": "person",
    # vehicles
    "truck": "vehicle", "lorry": "vehicle", "car": "vehicle", "van": "vehicle",
    "tractor": "vehicle", "vehicle": "vehicle", "pickup": "vehicle",
    "motorcycle": "vehicle", "bike": "vehicle",
    # animals
    "animal": "animal", "cow": "animal", "dog": "animal", "cat": "animal",
    "goat": "animal", "buffalo": "animal", "monkey": "animal", "rat": "animal",
    "bull": "animal",
    # hazards
    "smoke": "smoke", "fire": "fire", "flames": "fire", "flame": "fire",
    "blaze": "fire",
}


class Observation(BaseModel):
    """The note card a drone sends: one moment, one place."""

    timestamp: datetime
    drone_location: str                      # Gate A, Gate B, Zone C, Zone D
    altitude_m: float = Field(ge=0)
    battery_pct: int = Field(ge=0, le=100)
    camera_text: str                         # what the camera sees, in words


class Detection(BaseModel):
    object_type: ObjectType
    label: str                      # "truck", "cow", "person" ...
    colour: str | None = None       # "blue"
    activity: str | None = None     # entering, standing, loitering, rising ...
    unidentified: bool = False      # "unknown / unidentified / suspicious"

    @property
    def name(self) -> str:
        """Readable name: "blue truck", "person"."""
        return " ".join(w for w in (self.colour, self.label) if w)


class ParsedObservation(BaseModel):
    timestamp: datetime
    location: str                   # where the DRONE is (= what the camera covers)
    # None = not available (e.g. a stored video frame with no matching telemetry).
    # Never filled in with a guess: rules that need the value skip the frame, and
    # the caller records that they could not be evaluated. A typed Observation
    # always has both. Battery keeps the source's precision: an int stays an int
    # and a telemetry reading such as 19.7 stays 19.7.
    altitude_m: float | None
    battery_pct: int | float | None
    detections: list[Detection]     # empty list = quiet frame
    raw_text: str                   # keep the original, always
    reader: str                     # "keyword" or (later) "llm"
