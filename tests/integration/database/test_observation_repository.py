"""Tests for memory: repeat visits, dwell time, indexing and queries."""
from datetime import datetime

import pytest

from aegis.domain.observations import Observation
from aegis.infrastructure.database.sqlite.observation_repository import SQLiteObservationRepository
from aegis.infrastructure.perception.keyword_reader import read_observation
from aegis.infrastructure.simulation.demo_scenario import build_day_story


def obs(day_time: str, loc: str, text: str, batt: int = 90) -> Observation:
    return Observation(timestamp=datetime.fromisoformat(day_time),
                       drone_location=loc, altitude_m=20,
                       battery_pct=batt, camera_text=text)


@pytest.fixture
def mem_with_story():
    mem = SQLiteObservationRepository()
    results = [mem.save(read_observation(o)) for o in build_day_story()]
    return mem, results


# ---- "truck logged correctly" + repeat visits -------------------------------

def test_first_truck_visit_is_visit_one():
    mem = SQLiteObservationRepository()
    (s,) = mem.save(read_observation(
        obs("2026-12-06 09:00", "Gate B", "A blue truck entering the warehouse")))
    assert s.visit_no == 1
    assert s.is_new_visit is True
    assert s.previously_seen is None


def test_afternoon_truck_is_second_visit(mem_with_story):
    _, results = mem_with_story
    truck_sightings = [s for r in results for s in r
                       if s.detection.label == "truck"]
    assert [s.visit_no for s in truck_sightings] == [1, 2]
    assert truck_sightings[1].is_new_visit is True
    # memory knows WHEN it saw this truck before
    assert truck_sightings[1].previously_seen == datetime(2026, 12, 6, 9, 0)


def test_frames_close_together_are_one_visit_not_two():
    mem = SQLiteObservationRepository()
    a = mem.save(read_observation(obs("2026-12-06 09:00", "Gate B", "A blue truck entering")))[0]
    b = mem.save(read_observation(obs("2026-12-06 09:20", "Gate B", "A blue truck entering")))[0]
    assert a.visit_no == b.visit_no == 1
    assert b.is_new_visit is False


def test_different_colour_is_a_different_vehicle():
    mem = SQLiteObservationRepository()
    mem.save(read_observation(obs("2026-12-06 09:00", "Gate B", "A blue truck entering")))
    (red,) = mem.save(read_observation(obs("2026-12-06 14:00", "Gate B", "A red truck entering")))
    assert red.visit_no == 1          # first RED truck, not 2nd truck


def test_visit_count_resets_next_day():
    mem = SQLiteObservationRepository()
    mem.save(read_observation(obs("2026-12-06 09:00", "Gate B", "A blue truck entering")))
    (s,) = mem.save(read_observation(obs("2026-12-07 09:00", "Gate B", "A blue truck entering")))
    assert s.visit_no == 1


# ---- dwell time (needed for the loitering rule) -----------------------------

def test_person_standing_is_one_presence_with_growing_dwell(mem_with_story):
    _, results = mem_with_story
    person = [s for r in results for s in r if s.detection.object_type == "person"]
    assert len(person) == 4
    assert {s.visit_no for s in person} == {1}          # ONE incident-worth of presence
    assert [round(s.dwell_minutes) for s in person] == [0, 1, 2, 6]


# ---- frame-by-frame index ---------------------------------------------------

def test_every_frame_is_indexed_including_quiet_ones(mem_with_story):
    mem, _ = mem_with_story
    assert len(mem.frames()) == 11


def test_frames_queryable_by_time_range(mem_with_story):
    mem, _ = mem_with_story
    night = mem.frames(start=datetime(2026, 12, 7, 0, 0),
                       end=datetime(2026, 12, 7, 2, 0))
    assert len(night) == 5            # 4 person frames + smoke


# ---- the owner's questions --------------------------------------------------

def test_show_all_truck_events(mem_with_story):
    mem, _ = mem_with_story
    events = mem.search(label="truck")
    assert [e["ts"] for e in events] == ["2026-12-06T09:00:00", "2026-12-06T14:00:00"]
    assert all(e["location"] == "Gate B" for e in events)


def test_show_all_vehicles_yesterday(mem_with_story):
    mem, _ = mem_with_story
    events = mem.search(object_type="vehicle",
                        start=datetime(2026, 12, 6, 0, 0),
                        end=datetime(2026, 12, 6, 23, 59))
    assert len(events) == 2


def test_suspicious_activity_near_gate_a(mem_with_story):
    mem, _ = mem_with_story
    events = mem.search(location="Gate A", object_type="person")
    assert len(events) == 4
    assert events[0]["ts"] == "2026-12-07T00:30:00"
    assert all(e["unidentified"] == 1 for e in events)


def test_what_happened_between_midnight_and_2am(mem_with_story):
    mem, _ = mem_with_story
    events = mem.search(start=datetime(2026, 12, 7, 0, 0),
                        end=datetime(2026, 12, 7, 2, 0))
    assert {e["object_type"] for e in events} == {"person", "smoke"}


def test_what_objects_were_in_the_video(mem_with_story):
    mem, _ = mem_with_story
    assert mem.object_summary() == {"person": 4, "truck": 2, "animal": 1, "smoke": 1}


def test_search_with_no_match_returns_empty_list(mem_with_story):
    mem, _ = mem_with_story
    assert mem.search(label="elephant") == []


# ---- persistence ------------------------------------------------------------

def test_memory_survives_restart(tmp_path):
    path = str(tmp_path / "brain.db")
    m1 = SQLiteObservationRepository(path)
    m1.save(read_observation(obs("2026-12-06 09:00", "Gate B", "A blue truck entering")))
    m1.close()

    m2 = SQLiteObservationRepository(path)                       # "brain restarts"
    (s,) = m2.save(read_observation(obs("2026-12-06 14:00", "Gate B", "A blue truck entering")))
    assert s.visit_no == 2                  # it still remembers the morning


# ---- web frameworks use a different thread for every user action -------------

def test_memory_can_be_used_from_another_thread():
    import threading
    mem = SQLiteObservationRepository()
    mem.save(read_observation(obs("2026-12-06 09:00", "Gate B", "A blue truck entering")))
    out = {}

    def worker():
        try:
            out["rows"] = mem.search(label="truck")
        except Exception as e:          # pragma: no cover - the bug we are guarding against
            out["error"] = repr(e)

    t = threading.Thread(target=worker)
    t.start(); t.join()
    assert "error" not in out and len(out["rows"]) == 1


# ---- presence is per LOCATION (regression: false loitering across places) ----

def test_dwell_does_not_carry_across_locations():
    mem = SQLiteObservationRepository()
    mem.save(read_observation(obs("2026-12-06 10:00", "Gate A", "A worker walking near the gate")))
    (s,) = mem.save(read_observation(obs("2026-12-06 10:10", "Gate B", "A worker walking near the gate")))
    assert s.dwell_minutes == 0
    assert s.presence_start == datetime(2026, 12, 6, 10, 10)
    assert s.visit_no == 1 and not s.is_new_visit     # site-wide visit logic unchanged


def test_presence_continues_across_midnight():
    mem = SQLiteObservationRepository()
    mem.save(read_observation(obs("2026-12-06 23:50", "Gate A", "A person standing at the gate")))
    (s,) = mem.save(read_observation(obs("2026-12-07 00:05", "Gate A", "A person standing at the gate")))
    assert s.dwell_minutes == 15                      # not reset to 0 at midnight
    assert s.visit_no == 1 and s.is_new_visit         # visit numbers are still per day


def test_save_frame_returns_the_stored_frame_id():
    mem = SQLiteObservationRepository()
    fid1, _ = mem.save_frame(read_observation(obs("2026-12-06 09:00", "Gate B", "A blue truck")))
    fid2, (s,) = mem.save_frame(read_observation(obs("2026-12-06 09:05", "Gate B", "A blue truck")))
    assert (fid1, fid2) == (1, 2) and s.frame_id == fid2
    assert [f["id"] for f in mem.frames()] == [1, 2]


def test_old_database_file_is_migrated(tmp_path):
    """A DB written before presence_start existed must still open and work."""
    import sqlite3
    path = str(tmp_path / "old.db")
    old = sqlite3.connect(path)
    old.executescript("""
        CREATE TABLE frames (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, day TEXT NOT NULL,
            location TEXT NOT NULL, altitude_m REAL, battery_pct INTEGER, raw_text TEXT NOT NULL,
            reader TEXT NOT NULL);
        CREATE TABLE detections (id INTEGER PRIMARY KEY AUTOINCREMENT, frame_id INTEGER NOT NULL,
            ts TEXT NOT NULL, day TEXT NOT NULL, location TEXT NOT NULL, object_type TEXT NOT NULL,
            label TEXT NOT NULL, colour TEXT, activity TEXT, unidentified INTEGER NOT NULL DEFAULT 0,
            entity_key TEXT NOT NULL, visit_no INTEGER NOT NULL, visit_start TEXT NOT NULL);
        INSERT INTO frames VALUES (1, '2026-12-06T10:00:00', '2026-12-06', 'Gate A', 20, 90, 'x', 'keyword');
        INSERT INTO detections VALUES (1, 1, '2026-12-06T10:00:00', '2026-12-06', 'Gate A', 'person',
            'person', NULL, 'standing', 0, 'person:person:', 1, '2026-12-06T10:00:00');
    """)
    old.commit(); old.close()

    mem = SQLiteObservationRepository(path)
    (s,) = mem.save(read_observation(obs("2026-12-06 10:06", "Gate A", "A person standing at the gate")))
    assert s.dwell_minutes == 6                       # old row (no presence_start) is honoured
