"""Tests for the keyword reader: the 5 warehouse moments + tricky wording."""
import pytest

from aegis.infrastructure.perception.keyword_reader import read_camera_text, read_observation
from aegis.infrastructure.simulation.demo_scenario import build_day_story

# ---- the five core moments -------------------------------------------------

def test_moment1_blue_truck_logged_correctly():
    (d,) = read_camera_text("A blue truck entering the warehouse")
    assert d.object_type == "vehicle"
    assert d.label == "truck"
    assert d.colour == "blue"
    assert d.activity == "entering"


def test_moment2_returning_truck_reads_same_as_first():
    # the camera cannot know it is a repeat; that is the brain's job
    (d,) = read_camera_text("A blue truck returning to the warehouse")
    assert (d.object_type, d.colour) == ("vehicle", "blue")


def test_moment3_animal_detected():
    (d,) = read_camera_text("A stray animal inside the grain storage area")
    assert d.object_type == "animal"


def test_moment4_unidentified_person():
    (d,) = read_camera_text("An unidentified person standing at the gate")
    assert d.object_type == "person"
    assert d.unidentified is True
    assert d.activity == "standing"


def test_moment5_smoke():
    (d,) = read_camera_text("Smoke rising near the grain storage building")
    assert d.object_type == "smoke"
    assert d.activity == "rising"


# ---- quiet frames must stay quiet ------------------------------------------

@pytest.mark.parametrize("text", [
    "Boundary wall clear, nothing unusual",
    "Main gate quiet, no activity",
    "No smoke and no fire visible",
    "Gate area without any person or vehicle",
])
def test_quiet_frames_produce_nothing(text):
    assert read_camera_text(text) == []


def test_negation_stops_at_comma():
    # "no smoke" must not hide the person in the next clause
    dets = read_camera_text("No smoke, a person standing at the gate")
    assert [d.object_type for d in dets] == ["person"]


# ---- messy / natural wording -----------------------------------------------

def test_synonyms_and_word_order():
    (d,) = read_camera_text("Red lorry leaving through the gate")
    assert (d.object_type, d.label, d.colour, d.activity) == \
        ("vehicle", "lorry", "red", "leaving")


def test_suspicious_individual_wandering():
    (d,) = read_camera_text(
        "A suspicious-looking individual is wandering around the grain storage entrance")
    assert d.object_type == "person"
    assert d.activity == "loitering"
    assert d.unidentified is True


def test_two_objects_in_one_frame():
    dets = read_camera_text("A person walking next to a white van")
    assert {d.object_type for d in dets} == {"person", "vehicle"}
    van = next(d for d in dets if d.object_type == "vehicle")
    assert van.colour == "white"


def test_flames_counts_as_fire():
    (d,) = read_camera_text("Flames visible at the storage wall")
    assert d.object_type == "fire"


# ---- whole story through the reader ----------------------------------------

def test_full_day_story_reads_without_crashing():
    parsed = [read_observation(o) for o in build_day_story()]
    assert len(parsed) == 11
    assert all(p.reader == "keyword" for p in parsed)
    # telemetry is carried across untouched
    assert parsed[-1].battery_pct == 15
    # quiet frames are really empty, event frames are really not
    empty = [p for p in parsed if not p.detections]
    assert len(empty) == 3          # 11:00, 17:00, 03:00
    assert all(p.detections for p in parsed if p not in empty)
