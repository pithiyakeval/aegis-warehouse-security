"""Tests for the follow-up question answerer."""
from datetime import datetime

import pytest

from aegis.application.copilot import answer, summarize
from aegis.bootstrap.container import build_pipeline
from aegis.domain.observations import Observation
from aegis.infrastructure.simulation.demo_scenario import build_day_story


@pytest.fixture
def brain():
    b = build_pipeline()
    b.run(build_day_story())
    return b


def test_what_objects_were_in_the_video(brain):
    a = answer("What objects were in the video?", brain)
    for word in ("truck", "person", "animal", "smoke"):
        assert word in a


def test_show_all_vehicles_that_entered_yesterday(brain):
    a = answer("Show all vehicles that entered yesterday", brain)
    assert "09:00" in a and "14:00" in a
    assert a.count("Blue truck") == 2


def test_show_all_truck_events(brain):
    a = answer("show all truck events", brain)
    assert "2 event(s)" in a and "Gate B" in a


def test_suspicious_activity_near_gate_a(brain):
    a = answer("Was there any suspicious activity near Gate A?", brain)
    assert "CRITICAL" in a and "Gate A" in a and "Verify" in a
    assert "Gate B" not in a and "Zone C" not in a


def test_location_is_case_insensitive(brain):
    a = answer("anything alarming at gate a?", brain)
    assert "Gate A" in a and "Unidentified person" in a
    assert "No incidents" in answer("any alert near zone d yesterday?", brain)


def test_between_midnight_and_2am(brain):
    a = answer("What happened between midnight and 2 AM?", brain)
    assert "Gate A" in a and "Zone C" in a
    assert "Gate B" not in a
    assert "00:30" in a and "frames" in a           # 4 frames merged into one event


def test_time_window_can_wrap_midnight(brain):
    a = answer("What happened between 10 pm and 2 am?", brain)
    assert "Gate A" in a and "Zone C" in a          # the 8 PM animal is NOT in 10pm-2am
    assert "Animal" not in a


def test_how_many_times_did_the_blue_truck_come(brain):
    a = answer("How many times did the truck come?", brain)
    assert "2 separate visit(s)" in a
    assert "09:00" in a and "14:00" in a


def test_battery_question(brain):
    a = answer("What is the drone battery?", brain)
    assert "15%" in a and "low-battery incident" in a


def test_summary_is_one_sentence(brain):
    s = summarize(brain)
    assert "11 frames" in s and "5 incidents" in s and "2 critical" in s
    assert s.endswith(".") and s.count(". ") == 0


def test_summary_when_nothing_happened():
    b = build_pipeline()
    b.run([Observation(timestamp=datetime(2026, 12, 6, 11, 0), drone_location="Zone D",
                       altitude_m=20, battery_pct=90, camera_text="Boundary wall clear")])
    assert "nothing needed attention" in summarize(b)


def test_unknown_object_falls_back_to_help_not_a_wrong_answer(brain):
    # "elephant" is not in the reader's vocabulary, so the brain must not invent anything
    a = answer("show all elephant events", brain)
    assert "Try asking" in a and "Blue truck" not in a


def test_gibberish_gets_help(brain):
    assert "Try asking" in answer("blah blah", brain)


def test_empty_brain_is_handled():
    assert "not processed any frames" in answer("anything?", build_pipeline())


def test_answers_respect_the_replay_position():
    b = build_pipeline()
    b.run(build_day_story()[:3])                    # only 09:00, 11:00, 14:00 so far
    a = answer("any suspicious activity?", b)
    assert a.startswith("1 incident(s)") and "Blue truck" in a    # the future smoke is unknown yet
    assert "smoke" not in answer("What objects were in the video?", b)


# ---- dashboard entry point: sentence + evidence table ------------------------

def test_answer_question_returns_text_and_evidence_rows(brain):
    from aegis.application.copilot import answer_question
    r = answer_question(brain, "Was there any suspicious activity near Gate A?")
    assert r.question == "Was there any suspicious activity near Gate A?"
    assert "CRITICAL" in r.answer
    assert len(r.rows) == 1 and r.rows[0]["Location"] == "Gate A"
    assert r.rows[0]["Level"] == "CRITICAL"


def test_answer_question_event_rows_merge_frames(brain):
    from aegis.application.copilot import answer_question
    r = answer_question(brain, "show all vehicles yesterday")
    assert [row["From"] for row in r.rows] == ["06 Dec 09:00", "06 Dec 14:00"]
    person = answer_question(brain, "show person events").rows
    assert len(person) == 1 and person[0]["Frames"] == 4


def test_answer_question_no_rows_for_help_or_empty_brain():
    from aegis.application.copilot import answer_question
    assert answer_question(build_pipeline(), "anything?").rows == []
