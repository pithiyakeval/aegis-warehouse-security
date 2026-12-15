"""Dashboard regression tests (headless, via Streamlit AppTest).

These render the real dashboard entry script (aegis/interfaces/dashboard/app.py), so they catch broken pages,
broken buttons and evidence that no longer matches the backend.
"""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

pytestmark = pytest.mark.dashboard

APP = str(Path(__file__).resolve().parents[2] / "src" / "aegis" / "interfaces" / "dashboard" / "app.py")
PAGES = ("Overview", "Command center", "Live operations", "Video intelligence", "Warehouse map",
         "Incident center", "AI agents", "Analytics", "AI copilot", "Event explorer", "System settings")


def run(at: AppTest) -> AppTest:
    at.run(timeout=60)
    assert not at.exception, [e.value for e in at.exception]
    return at


@pytest.fixture
def app() -> AppTest:
    return run(AppTest.from_file(APP, default_timeout=60))


def click(at: AppTest, *, key: str | None = None, label: str | None = None) -> AppTest:
    btn = next(b for b in at.button if (key and b.key == key) or (label and b.label == label))
    btn.click()
    return run(at)


def frames_of(df) -> "object":
    return getattr(df, "data", df)          # show_table passes a pandas Styler


# ---- every workspace renders -------------------------------------------------

@pytest.mark.parametrize("page", PAGES)
def test_page_renders_with_the_full_day(app, page):
    app.session_state["nav"] = page
    run(app)


@pytest.mark.parametrize("page", PAGES)
def test_page_renders_after_reset_to_an_empty_system(app, page):
    click(app, label="Reset")
    assert app.session_state["pipeline"].frames == []
    app.session_state["nav"] = page
    run(app)


# ---- data shown matches the backend -----------------------------------------

def test_loads_the_scripted_day(app):
    brain = app.session_state["pipeline"]
    assert brain.stats() == {"frames": 11, "raw_rule_hits": 9, "incidents": 5, "notifications_sent": 6}


def test_incident_evidence_lists_exactly_the_recorded_frames(app):
    brain = app.session_state["pipeline"]
    person = next(i for i in brain.incidents.incidents if i.key == "person:Gate A")
    app.session_state["nav"] = "Incident center"
    app.session_state["sel_inc"] = person.id
    run(app)
    tables = [frames_of(d.value) for d in app.dataframe]
    evidence = next(t for t in tables if "Observation ID" in t.columns)
    assert list(evidence["Observation ID"]) == [f"OBS-{fid}" for fid in person.evidence_frame_ids]
    assert set(evidence["Drone at"]) == {"Gate A"}


def test_severity_card_filters_incidents(app):
    app.session_state["nav"] = "Command center"          # the landing page is now Overview
    run(app)
    click(app, key="btn_sev_CRITICAL")
    assert app.session_state["level"] == "CRITICAL"
    click(app, key="btn_sev_CRITICAL")                       # second click removes it
    assert app.session_state["level"] is None


def test_copilot_chip_answers_with_evidence(app):
    app.session_state["nav"] = "AI copilot"
    run(app)
    click(app, key="ex_2")                                    # suspicious activity near Gate A
    res = app.session_state["answer"]
    assert "Gate A" in res.answer and res.rows
    assert all(r["Location"] == "Gate A" for r in res.rows)


def test_manual_observation_is_processed(app):
    app.text_input[0].set_value("Smoke rising near the gate")   # sidebar "Camera sees"
    next(b for b in app.button if b.label == "Send to the brain").click()
    run(app)
    brain = app.session_state["pipeline"]
    assert len(brain.frames) == 12
    assert brain.frames[-1].hits[0].rule_name == "Smoke or fire"


def test_empty_manual_observation_is_rejected(app):
    next(b for b in app.button if b.label == "Send to the brain").click()
    run(app)
    assert len(app.session_state["pipeline"].frames) == 11
    assert any("Describe what the camera sees" in e.value for e in app.error)


# ---- interactions exercised after the dashboard was split into modules ------

def test_out_of_order_observation_is_rejected(app):
    from datetime import time
    app.text_input[0].set_value("A white van at the gate")
    app.time_input[0].set_value(time(2, 0))                      # before the 03:00 frame
    next(b for b in app.button if b.label == "Send to the brain").click()
    run(app)
    assert len(app.session_state["pipeline"].frames) == 11
    assert any("Frames must arrive in time order" in e.value for e in app.error)


def test_rule_thresholds_change_the_result(app):
    assert app.session_state["pipeline"].stats()["raw_rule_hits"] == 9
    next(s for s in app.slider if s.key == "cfg_loiter").set_value(15)
    click(app, label="Apply and re-run the day")
    pipeline = app.session_state["pipeline"]
    assert pipeline.rule_config.loiter_minutes == 15
    assert pipeline.stats()["raw_rule_hits"] == 8                # 6-minute stay no longer loiters


def test_replay_rebuilds_the_same_day(app):
    before = app.session_state["pipeline"].stats()
    next(b for b in app.button if b.label.endswith("Replay the day")).click()
    run(app)
    after = app.session_state["pipeline"]
    assert after.stats() == before
    assert after is not None and len(after.frames) == 11


def test_warehouse_map_inspect_filters_the_command_center(app):
    app.session_state["nav"] = "Warehouse map"
    run(app)
    click(app, key="map_GateA")
    assert app.session_state["loc"] == "Gate A"
    assert app.session_state["nav"] == "Command center"


def test_review_note_and_acknowledgement_are_persisted_with_an_audit_trail(app):
    """Review actions on scripted session incidents are recorded with an audit trail in the
    SIMULATION review store (in memory for this browser session, UI-1); see
    test_review_isolation.py for the proof that they never reach the configured database."""
    from aegis.application.incidents import get_incident
    from aegis.domain.incidents.review import AuditAction, ReviewStatus, incident_reference

    app.session_state["nav"] = "Incident center"
    app.session_state["sel_inc"] = 3
    run(app)
    app.text_input(key="operator").set_value("Asha (shift lead)")
    app.text_area(key="rv_note_3").set_value("Guard checked the gate")
    click(app, key="rv_note_btn_3")
    app.selectbox(key="rv_target_3").set_value(ReviewStatus.ACKNOWLEDGED)
    click(app, key="rv_apply_3")

    ref = incident_reference(get_incident(app.session_state["pipeline"], 3))
    record = app.session_state["reviews"].service.record(ref)      # read back from the store
    assert record.review.status is ReviewStatus.ACKNOWLEDGED
    assert [n.text for n in record.notes] == ["Guard checked the gate"]
    assert [(a.action, a.actor) for a in record.audit] == [(AuditAction.NOTE_ADDED, "Asha (shift lead)"),
                                                           (AuditAction.STATUS_CHANGED, "Asha (shift lead)")]
    assert record.audit[1].from_status is ReviewStatus.NEW
    assert record.audit[1].to_status is ReviewStatus.ACKNOWLEDGED


def test_settings_reset_empties_the_system(app):
    app.session_state["nav"] = "System settings"
    run(app)
    click(app, key="settings_reset")
    assert app.session_state["pipeline"].stats()["frames"] == 0


# ---- video intelligence (stored missions) -----------------------------------

DEMO = "AEGIS-DEMO-001"


def tables_with(at: AppTest, column: str) -> list:
    return [frames_of(d.value) for d in at.dataframe if column in frames_of(d.value).columns]


def table_with(at: AppTest, column: str):
    return tables_with(at, column)[0]


@pytest.fixture
def video(app) -> AppTest:
    app.session_state["nav"] = "Video intelligence"
    return run(app)


@pytest.fixture
def demo(video) -> AppTest:
    return click(video, key="vi_load_demo")


def test_video_page_starts_empty_and_offers_the_simulated_demo(video):
    assert video.session_state["video"].queries.list_missions().total == 0
    assert any(b.key == "vi_load_demo" for b in video.button)
    assert not any("Frame ID" in frames_of(d.value).columns for d in video.dataframe)


def test_loading_the_demo_shows_mission_timeline_and_telemetry(demo):
    assert demo.session_state["vi_mission"] == DEMO
    assert any("SIMULATED DATA" in w.value for w in demo.warning)
    timeline = table_with(demo, "Event")
    frames = timeline[timeline["Event"] == "Frame"]
    assert len(frames) == 24 and frames["Frame ID"].iloc[0] == "AEGIS-DEMO-001-F000001"
    assert list(timeline["Event"].iloc[[0, -1]]) == ["Mission Started", "Mission Completed"]
    assert set(frames["Match"]) == {"EXACT", "APPROXIMATE", "MISSING"}
    assert sorted(len(t) for t in tables_with(demo, "Telemetry ID")) == [1, 45]   # inspector row, full log
    gaps = table_with(demo, "No telemetry for")
    assert list(gaps["From"]) == ["00:43:30"] and list(gaps["To"]) == ["00:46:30"]


def test_loading_the_demo_twice_adds_nothing(demo):
    assert not any(b.key == "vi_load_demo" for b in demo.button)       # offered only when not loaded
    demo.session_state["video"].load_demo_mission()
    run(demo)
    s = demo.session_state["video"].queries.get_mission(DEMO)
    assert (s.mission.frame_count, s.telemetry_count) == (24, 45)


def test_frame_inspector_shows_the_stored_correlation(demo):
    demo.selectbox(key="vi_frame").set_value("AEGIS-DEMO-001-F034051")      # 00:48:55, location conflict
    run(demo)
    texts = [t.value for t in demo.text]
    assert "Boundary fence intact, nothing unusual" in texts
    assert any("Frame says Zone D, telemetry says Zone C" in t for t in texts)


def test_search_filters_by_location_and_description(demo):
    demo.selectbox(key="vi_s_loc").set_value("Zone C")
    run(demo)
    found = next(t for t in tables_with(demo, "Frame ID") if "Event" not in t.columns)   # not the timeline
    expected = demo.session_state["video"].queries.search_frames(mission_id=DEMO, location_id="Zone C")
    assert list(found["Frame ID"]) == [v.frame.frame_id for v in expected.items]
    assert len(found) == 6 and set(found["Location"]) == {"Zone C"}
    demo.selectbox(key="vi_s_loc").set_value("All")
    demo.text_input(key="vi_s_text").set_value("white van")
    run(demo)
    assert any("3 matching frame(s)" in m.value for m in demo.markdown)


def test_selecting_another_mission_shows_its_own_empty_state(demo):
    from datetime import datetime

    from aegis.domain.video import VideoMission
    store = demo.session_state["video"]
    store.ingestion.create_mission(VideoMission(mission_id="MSN-REAL", mission_name="Day patrol",
                                                source_id="cam-1", drone_id="drone-02", property_id="site-1"))
    store.ingestion.start_mission("MSN-REAL", datetime(2026, 12, 9, 10, 0))
    run(demo)
    demo.selectbox(key="vi_mission").set_value("MSN-REAL")
    run(demo)
    assert any("Recorded mission" in i.value for i in demo.info)
    assert any("no stored frames" in m.value for m in demo.markdown)
    assert any("No telemetry is stored" in m.value for m in demo.markdown)


def test_rerunning_correlation_keeps_the_results(demo):
    click(demo, key="vi_correlate")
    s = demo.session_state["video"].queries.get_mission(DEMO)
    assert s.correlation_up_to_date and s.correlated_frames == 24


def test_removing_the_demo_returns_to_the_empty_state_and_spares_real_missions(demo):
    from aegis.domain.video import VideoMission
    store = demo.session_state["video"]
    store.ingestion.create_mission(VideoMission(mission_id="MSN-REAL", mission_name="Day patrol",
                                                source_id="cam-1", drone_id="drone-02", property_id="site-1"))
    click(demo, key="vi_reset_demo")
    assert [m.mission_id for m in store.queries.list_missions().items] == ["MSN-REAL"]
    assert demo.session_state["vi_mission"] == "MSN-REAL"
    assert any(b.key == "vi_load_demo" for b in demo.button)          # the demo can be loaded again
