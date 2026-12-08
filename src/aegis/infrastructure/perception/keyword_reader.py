"""Keyword reader: camera sentence -> structured detections.

Implements the ``ObservationReader`` port. It reads TEXT descriptions only; it is
not computer vision and its detections carry no confidence score.

Simple, fast, offline, predictable. Every decision is a visible word list, so
it is easy to test and easy to explain.
"""
from __future__ import annotations

import re

from aegis.domain.observations import OBJECT_LABELS, Detection, Observation, ParsedObservation

COLOURS = {"blue", "red", "white", "black", "green", "yellow", "grey", "gray",
           "silver", "orange", "brown"}

# word -> normalised activity
ACTIVITY_WORDS = {
    "entering": "entering", "enters": "entering", "entered": "entering",
    "leaving": "leaving", "exiting": "leaving", "left": "leaving",
    "returning": "entering",
    "standing": "standing", "waiting": "standing",
    "loitering": "loitering", "wandering": "loitering", "lingering": "loitering",
    "hanging": "loitering",
    "rising": "rising", "spreading": "spreading", "burning": "burning",
    "running": "moving", "walking": "moving", "moving": "moving",
    "climbing": "climbing",
}

UNIDENTIFIED_WORDS = {"unidentified", "unknown", "suspicious", "unfamiliar",
                      "strange", "unauthorized", "unauthorised"}

NEGATIONS = {"no", "not", "without", "nothing", "none", "zero"}

WORD = re.compile(r"[a-z]+")


FILLER = {"a", "an", "the", "any", "or", "and", "other", "of", "visible"}
CLAUSE_SPLIT = re.compile(r"[,;.]| but | however ")


def _is_negated(tokens: list[str], i: int) -> bool:
    """'no smoke', 'without any person or vehicle' -> ignore the object.

    Walk backwards over filler words and other objects (a list like
    'person or vehicle'); if we reach a negation word the object is negated.
    """
    for w in reversed(tokens[:i]):
        if w in NEGATIONS:
            return True
        if w in FILLER or w in OBJECT_LABELS:
            continue
        return False
    return False


def read_camera_text(text: str) -> list[Detection]:
    detections: list[Detection] = []
    # a comma / "but" ends the reach of a "no" ("No smoke, a person standing")
    for clause in CLAUSE_SPLIT.split(text.lower()):
        detections.extend(_read_clause(WORD.findall(clause)))
    return detections


def _read_clause(tokens: list[str]) -> list[Detection]:
    detections: list[Detection] = []
    seen: set[tuple[str, str]] = set()

    for i, tok in enumerate(tokens):
        object_type = OBJECT_LABELS.get(tok)
        if object_type is None or _is_negated(tokens, i):
            continue
        if (object_type, tok) in seen:        # same word twice in one sentence
            continue
        seen.add((object_type, tok))

        # look a few words around the object for colour / activity / unknown
        before = tokens[max(0, i - 3):i]
        after = tokens[i + 1:i + 5]
        around = before + after

        colour = next((w for w in before if w in COLOURS), None)
        activity = next((ACTIVITY_WORDS[w] for w in after + before
                         if w in ACTIVITY_WORDS), None)
        unidentified = any(w in UNIDENTIFIED_WORDS for w in around)

        detections.append(Detection(
            object_type=object_type, label=tok, colour=colour,
            activity=activity, unidentified=unidentified,
        ))
    return detections


def read_observation(obs: Observation) -> ParsedObservation:
    return ParsedObservation(
        timestamp=obs.timestamp,
        location=obs.drone_location,
        altitude_m=obs.altitude_m,
        battery_pct=obs.battery_pct,
        detections=read_camera_text(obs.camera_text),
        raw_text=obs.camera_text,
        reader="keyword",
    )
