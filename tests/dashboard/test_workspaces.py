"""Navigation and per-workspace interactions (headless, via Streamlit AppTest).

Complements test_dashboard.py: proves each sidebar destination renders its own
content (not a blank page), that drill-downs carry their filters, and that
filters, search, detail views, review actions and error states work.
"""
from html import escape
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from aegis.interfaces.dashboard.constants import NAVIGATION, PAGES, WORKSPACES
from aegis.interfaces.dashboard.workspaces import RENDERERS

pytestmark = pytest.mark.dashboard

DASHBOARD = Path(__file__).resolve().parents[2] / "src" / "aegis" / "interfaces" / "dashboard"
APP = str(DASHBOARD / "app.py")
DEMO = "AEGIS-DEMO-001"

# A piece of content only that workspace renders.
MARKER = {
    "Overview": "System health", "Command center": "Live picture", "Live operations": "Status board",
    "Warehouse map": "not to scale and not georeferenced", "Incident center": "incident(s)** of",
    "Event explorer": "matching observation(s)", "Video intelligence": "STORED MISSIONS",
    "AI analyst": "checks every evidence ID the model cites",
    "AI copilot": "deterministic keyword retrieval", "AI agents": "Rule catalogue",
    "Analytics": "Detection distribution", "System settings": "Configuration",
    "Incident intelligence": "No missions are stored.",
}


def run(at: AppTest) -> AppTest:
    at.run(timeout=60)
    assert not at.exception, [e.value for e in at.exception]
    return at


def click(at: AppTest, key: str) -> AppTest:
    at.button(key=key).click()
    return run(at)


def go(at: AppTest, page: str) -> AppTest:
    at.session_state["nav"] = page
    return run(at)


def text_of(at: AppTest) -> str:
    parts = [m.value for m in at.markdown] + [c.value for c in at.caption] + [t.value for t in at.text]
    return "\n".join(parts)


def frames_of(df):
    return getattr(df, "data", df)


def tables_with(at: AppTest, column: str) -> list:
    return [frames_of(d.value) for d in at.dataframe if column in frames_of(d.value).columns]


@pytest.fixture
def app() -> AppTest:
    return run(AppTest.from_file(APP, default_timeout=60))


# ---- navigation ---------------------------------------------------------------

def test_no_pages_folder_next_to_the_entry_script():
    """Streamlit auto-discovers dashboard/pages/ and lists each module as a blank page (the original bug)."""
    assert not (DASHBOARD / "pages").exists()


def test_navigation_declares_every_workspace_once_with_a_renderer():
    titles = [w.title for group in NAVIGATION.values() for w in group]
    assert titles == list(PAGES) == list(RENDERERS)
    assert len({w.url_path for w in WORKSPACES.values()}) == len(PAGES)


def test_landing_page_is_the_overview(app):
    assert app.session_state["nav"] == "Overview"
    assert "System health" in text_of(app)


@pytest.mark.parametrize("page", PAGES)
def test_each_destination_renders_its_own_content(app, page):
    go(app, page)
    assert app.session_state["nav"] == app.session_state["_nav_rendered"] == page
    body = text_of(app)
    assert f'<div class="title">{escape(WORKSPACES[page].display)}</div>' in body   # the header names it
    assert MARKER[page] in body
    assert len(app.markdown) > 5                                # a real page, not an empty shell


class _Session(dict):
    __getattr__ = dict.get

    def __setattr__(self, key, value):
        self[key] = value


@pytest.mark.parametrize(("session", "switched_to"), [
    ({}, None),                                                        # fresh session at a deep link: stay
    ({"nav": None}, None),                                             # initialised but never rendered: stay
    ({"nav": "Analytics", "_nav_rendered": "Overview"}, "Analytics"),  # a callback asked for another page
    ({"nav": "Overview", "_nav_rendered": "Overview"}, None),          # sidebar link clicked: adopt it
])
def test_deep_links_are_kept_and_requests_are_followed(monkeypatch, session, switched_to):
    """Regression: a fresh session opened at /event-explorer was redirected to the Overview."""
    from aegis.interfaces.dashboard import app as dashboard_app
    switched: list[str] = []
    session = _Session(session)
    monkeypatch.setattr(dashboard_app, "ss", session)
    monkeypatch.setattr(dashboard_app.st, "switch_page", switched.append)
    pages = {title: title for title in PAGES}
    dashboard_app._follow_requested_navigation("Event explorer", pages)
    assert switched == ([switched_to] if switched_to else [])
    assert session["nav"] == session["_nav_rendered"] == "Event explorer"


def test_fresh_session_opened_at_a_workspace_url_stays_there(monkeypatch):
    from aegis.interfaces.dashboard import app as dashboard_app
    from aegis.interfaces.dashboard import state
    switched: list[str] = []
    session = _Session()
    monkeypatch.setattr(state, "ss", session)
    monkeypatch.setattr(dashboard_app, "ss", session)
    monkeypatch.setattr(dashboard_app.st, "switch_page", switched.append)
    state.init_session_state()                                         # first script run of the session
    dashboard_app._follow_requested_navigation("Event explorer", {title: title for title in PAGES})
    assert switched == [] and session["nav"] == "Event explorer"


def test_overview_shortcuts_navigate(app):
    click(app, "go_event-explorer")
    assert app.session_state["nav"] == "Event explorer" and "matching observation(s)" in text_of(app)


# ---- command center drill-down ------------------------------------------------

def test_open_incidents_card_opens_the_incident_center_filtered_to_open(app):
    go(app, "Command center")
    click(app, "btn_kpi_incidents_open")
    click(app, "cc_open_owner")
    assert app.session_state["nav"] == "Incident center"
    assert app.radio(key="inc_status").value == "Open"
    open_n = len(app.session_state["pipeline"].incidents.open_incidents())
    assert f"**{open_n} incident(s)** of" in text_of(app)


def test_rule_hits_card_opens_the_event_explorer_with_the_same_filters(app):
    go(app, "Command center")
    click(app, "btn_kpi_hits")
    click(app, "btn_loc_GateA")
    click(app, "cc_open_owner")
    assert app.session_state["nav"] == "Event explorer"
    assert (app.selectbox(key="ev_type").value, app.selectbox(key="ev_loc").value) == ("Rule hits", "Gate A")
    table = tables_with(app, "Observation ID")[0]
    assert set(table["Location"]) == {"Gate A"} and (table["Rule hits"] > 0).all()


# ---- event explorer -----------------------------------------------------------

def test_event_filters_search_and_detail(app):
    go(app, "Event explorer")
    assert len(tables_with(app, "Observation ID")[0]) == 11
    app.text_input(key="ev_text").set_value("smoke")
    run(app)
    table = tables_with(app, "Observation ID")[0]
    assert len(table) >= 1 and table["Camera observation"].str.lower().str.contains("smoke").all()
    assert app.session_state["ev_selected"] == int(table["Observation ID"].iloc[0].split("-")[1])
    assert any("smoke" in t.value.lower() for t in app.text)          # detail shows the raw observation


def test_event_detail_steps_and_opens_the_incident(app):
    go(app, "Event explorer")
    first = app.session_state["ev_selected"]
    click(app, "ev_next")
    assert app.session_state["ev_selected"] != first
    click(app, "ev_prev")
    assert app.session_state["ev_selected"] == first
    incident = next(i for i in app.session_state["pipeline"].incidents.incidents if i.key == "person:Gate A")
    app.selectbox(key="ev_selected").set_value(incident.evidence_frame_ids[0])
    run(app)
    click(app, f"ev_open_inc_{incident.id}")
    assert app.session_state["nav"] == "Incident center" and app.session_state["sel_inc"] == incident.id


def test_event_explorer_rejects_a_reversed_time_range(app):
    from datetime import date
    go(app, "Event explorer")
    app.date_input(key="ev_to_d").set_value(date(2026, 12, 1))
    run(app)
    assert any("before its start" in e.value for e in app.error)


# ---- incident center ----------------------------------------------------------

def test_review_without_an_operator_name_is_refused_and_not_stored(app):
    from aegis.domain.incidents.review import ReviewStatus
    go(app, "Incident center")
    app.session_state["sel_inc"] = 1
    run(app)
    app.selectbox(key="rv_target_1").set_value(ReviewStatus.ACKNOWLEDGED)
    click(app, "rv_apply_1")
    assert any("Operator name is required" in e.value for e in app.error)
    assert sum(app.session_state["reviews"].service.status_counts().values()) == 0


def test_review_status_filter_and_incident_text_search(app):
    from aegis.domain.incidents.review import ReviewStatus
    go(app, "Incident center")
    app.session_state["sel_inc"] = 2
    run(app)
    app.text_input(key="operator").set_value("Asha")
    app.selectbox(key="rv_target_2").set_value(ReviewStatus.INVESTIGATING)
    click(app, "rv_apply_2")
    assert any("moved to Investigating" in s.value for s in app.success)
    app.multiselect(key="inc_review").set_value([ReviewStatus.INVESTIGATING])
    run(app)
    assert "**1 incident(s)** of" in text_of(app)
    app.multiselect(key="inc_review").set_value([])
    app.text_input(key="inc_text").set_value("zzz-no-match")
    run(app)
    assert "No incident matches every filter." in text_of(app)


def test_incident_detail_states_that_no_video_frame_is_linked(app):
    go(app, "Incident center")
    app.session_state["sel_inc"] = 1
    run(app)
    assert "No video frame is linked." in text_of(app)


# ---- video intelligence -------------------------------------------------------

@pytest.fixture
def demo(app) -> AppTest:
    go(app, "Video intelligence")
    return click(app, "vi_load_demo")


def test_frame_explorer_object_filter_and_detections(demo):
    demo.selectbox(key="vi_s_obj").set_value("person")
    run(demo)
    table = next(t for t in tables_with(demo, "Frame ID") if "Event" not in t.columns)
    assert len(table) > 0 and table["Objects (from text)"].str.contains("person").all()
    assert "simulated perception, not computer vision" in text_of(demo)


def test_previous_next_frame_navigation(demo):
    first = demo.session_state["vi_frame"]
    assert demo.button(key="vi_prev").disabled
    click(demo, "vi_next")
    second = demo.session_state["vi_frame"]
    assert second != first and second == demo.session_state["_vi_result_ids"][1]
    click(demo, "vi_prev")
    assert demo.session_state["vi_frame"] == first


def test_frames_without_images_get_an_honest_placeholder_and_evidence_ids(demo):
    body = text_of(demo)
    assert "NO IMAGE STORED · SIMULATED TEXT FRAME" in body
    assert "Evidence references" in body and f"{DEMO}-F000001" in body


def test_demo_mission_is_discoverable_in_the_configured_database(tmp_path, monkeypatch):
    from aegis.bootstrap.container import build_video_intelligence
    path = tmp_path / "configured.db"
    seed = build_video_intelligence(database_path=str(path))
    seed.load_demo_mission()
    seed.close()
    monkeypatch.setenv("AEGIS_DATABASE_PATH", str(path))
    at = run(AppTest.from_file(APP, default_timeout=60))
    go(at, "Video intelligence")
    assert at.session_state["vi_mission"] == DEMO                     # no load button needed
    assert str(path) in text_of(at)


# ---- copilot ------------------------------------------------------------------

def test_copilot_shows_evidence_ids_and_limitations(app):
    go(app, "AI copilot")
    click(app, "ex_2")                                                 # suspicious activity near Gate A
    body = text_of(app)
    assert "Evidence IDs" in body and "INC-" in body and "OBS-" in body
    assert "no language model is configured" in body


def test_copilot_answers_about_stored_missions(app):
    go(app, "Video intelligence")
    click(app, "vi_load_demo")
    go(app, "AI copilot")
    click(app, "ex_5")                                                 # Which missions are stored?
    assert app.session_state["answer"].evidence_ids == [DEMO]


def test_copilot_rejects_an_empty_question(app):
    go(app, "AI copilot")
    click(app, "FormSubmitter:ask-Ask")
    assert any("Type a question first" in e.value for e in app.error)


# ---- other workspaces ---------------------------------------------------------

def test_live_operations_distinguishes_states(app):
    go(app, "Video intelligence")
    click(app, "vi_load_demo")
    go(app, "Live operations")
    body = text_of(app)
    for state in ("OFFLINE", "SIMULATED", "COMPLETED", "NOT CONFIGURED", "CONNECTED"):
        assert f">{state}<" in body, state


def test_warehouse_map_zone_details(app):
    go(app, "Warehouse map")
    click(app, "btn_map_sel_ZoneC")
    assert app.session_state["map_zone"] == "Zone C"
    assert set(tables_with(app, "Observation ID")[0]["Location"]) == {"Zone C"}
    click(app, "map_events")
    assert app.session_state["nav"] == "Event explorer" and app.selectbox(key="ev_loc").value == "Zone C"


def test_analytics_empty_states_after_reset(app):
    go(app, "System settings")
    click(app, "settings_reset")
    go(app, "Analytics")
    body = text_of(app)
    assert "No incidents in this session." in body and "No missions are stored." in body


def test_drone_panel_shows_the_last_reading_and_a_dash_when_there_is_none(app):
    panel = next(m.value for m in app.sidebar.markdown if "side-unit" in m.value)
    assert "🔋 15%" in panel and "↕ 25 m" in panel                    # scripted day ends at 15 % / 25 m
    go(app, "System settings")
    click(app, "settings_reset")
    panel = next(m.value for m in app.sidebar.markdown if "side-unit" in m.value)
    assert "🔋 —" in panel and "↕ —" in panel and "width:0%" in panel


def test_settings_show_configuration_and_never_other_environment_values(app, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-do-not-show-1234")
    go(app, "System settings")
    config = tables_with(app, "Environment variable")[0]
    assert "AEGIS_DATABASE_PATH" in set(config["Environment variable"])
    shown = text_of(app) + "".join(t.to_csv() for t in (frames_of(d.value) for d in app.dataframe))
    assert "sk-test-do-not-show-1234" not in shown and "ANTHROPIC_API_KEY" not in shown
    from aegis.bootstrap.container import LATEST_SCHEMA_VERSION
    expected = f"Schema version {LATEST_SCHEMA_VERSION} (this build expects {LATEST_SCHEMA_VERSION})."
    assert expected in text_of(app)                         # the store was migrated to this build's schema


# ---- error states -------------------------------------------------------------

def test_unexpected_error_is_shown_logged_and_contained(app, monkeypatch, caplog):
    def broken(ctx):
        raise RuntimeError("chart backend exploded")
    monkeypatch.setitem(RENDERERS, "Analytics", broken)
    app.session_state["nav"] = "Analytics"
    app.run(timeout=60)
    assert any("unexpected RuntimeError" in e.value for e in app.error)
    assert app.exception                                    # traceback shown outside production
    assert any("workspace failed" in r.getMessage() for r in caplog.records)
    go(app, "Overview")                                     # other workspaces unaffected


def test_refused_operation_shows_an_actionable_message(app, monkeypatch):
    from aegis.core.exceptions import DatabaseUnavailableError

    def busy(ctx):
        raise DatabaseUnavailableError("The database is unavailable or busy. Try again shortly.")
    monkeypatch.setitem(RENDERERS, "Analytics", busy)
    go(app, "Analytics")
    assert any("could not load" in e.value and "busy" in e.value for e in app.error)
