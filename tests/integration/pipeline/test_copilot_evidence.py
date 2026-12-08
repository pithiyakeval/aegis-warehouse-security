"""Copilot answers carry evidence IDs and limitations, and can answer about stored missions and frames."""
import pytest

from aegis.application.copilot import NO_LLM, answer_question
from aegis.bootstrap.container import (
    build_demo_pipeline,
    build_frame_insights,
    build_video_intelligence,
    demo_observations,
)


@pytest.fixture(scope="module")
def day():
    p = build_demo_pipeline()
    p.run(demo_observations())
    return p


@pytest.fixture
def store():
    s = build_video_intelligence()
    yield s
    s.close()


def test_incident_answers_cite_incident_and_observation_ids(day):
    r = answer_question(day, "Was there any suspicious activity near Gate A?")
    incident = next(i for i in day.incidents.incidents if i.key == "person:Gate A")
    assert r.rows[0]["ID"] == f"INC-{incident.id}"
    assert r.evidence_ids == [f"INC-{incident.id}", *(f"OBS-{f}" for f in incident.evidence_frame_ids)]
    assert r.limitations[0] == NO_LLM


def test_event_rows_cite_the_observations_they_merge(day):
    r = answer_question(day, "show person events")
    assert len(r.rows[0]["Evidence"].split(", ")) == r.rows[0]["Frames"] == 4
    assert set(r.evidence_ids) == set(r.rows[0]["Evidence"].split(", "))


def test_relative_days_and_missing_evidence_are_stated(day):
    r = answer_question(day, "Show all vehicles that entered yesterday")
    assert any("relative to the latest observation" in x for x in r.limitations)
    none = answer_question(day, "any alert near zone d yesterday?")
    assert none.rows == [] and none.evidence_ids == []
    assert any("absence of matching records" in x for x in none.limitations)


def test_unsupported_question_and_empty_session_say_nothing_was_searched(day):
    unknown = answer_question(day, "blah blah")
    assert any("did not match a supported pattern" in x for x in unknown.limitations)
    empty = answer_question(build_demo_pipeline(), "anything?")
    assert any("No observations have been processed" in x for x in empty.limitations)


def test_battery_answer_cites_the_last_observation(day):
    r = answer_question(day, "What is the battery level?")
    assert r.evidence_ids == [f"OBS-{day.frames[-1].frame_id}"]
    assert any("not live telemetry" in x for x in r.limitations)


def test_mission_questions_use_the_mission_store(day, store):
    empty = answer_question(day, "Which missions are stored?", missions=store.queries)
    assert empty.answer.startswith("No missions") and empty.rows == []
    store.load_demo_mission()
    r = answer_question(day, "Which missions are stored?", missions=store.queries)
    assert r.evidence_ids == ["AEGIS-DEMO-001"] and r.rows[0]["Origin"] == "SIMULATED"
    assert any("SIMULATED missions" in x for x in r.limitations)


def test_frame_questions_cite_frame_ids_and_say_detections_come_from_text(day, store):
    store.load_demo_mission()
    r = answer_question(day, "Show video frames with a van at Gate A", missions=store.queries,
                        frames=build_frame_insights(store))
    assert r.rows and all(row["Location"] == "Gate A" for row in r.rows)
    assert all(i.startswith("AEGIS-DEMO-001-F") or i == "AEGIS-DEMO-001" for i in r.evidence_ids)
    assert any("not by computer vision" in x for x in r.limitations)


def test_without_a_mission_store_mission_words_fall_back_to_observations(day):
    r = answer_question(day, "Which missions are stored?")
    assert "mission" not in " ".join(r.evidence_ids).lower()
