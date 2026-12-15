"""Incident Intelligence (UI-1) end to end, headless (Streamlit AppTest), on the seeded fleet:
the analysed demo mission plus the 12 synthetic missions in a private SQLite copy.

Proves: the queue, filters, selection and deep link; the detail tabs; evidence inspection;
frame → rule hit → other incident navigation; the read-only stored review; the session-only
simulation review; zero writes to the configured database (a write spy and a byte-identical
dump); and the agreed query budgets (first load, reruns, opening an incident, opening a frame).
"""
import sqlite3
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from aegis.domain.incidents.review import ReviewStatus
from aegis.infrastructure.database.sqlite.database import SQLiteDatabase

pytestmark = pytest.mark.dashboard

APP = str(Path(__file__).resolve().parents[2] / "src" / "aegis" / "interfaces" / "dashboard" / "app.py")
PAGE = "Incident intelligence"
SHARED_FRAME = "AEGIS-SYN-010-F021601"           # carries hits of two incidents (smoke, then fire)

FIRST_LOAD_BUDGET = 8          # statements on the configured database for the page's stored data
RERUN_BUDGET = 0
OPEN_INCIDENT_BUDGET = 40
OPEN_FRAME_BUDGET = 20


class Statements:
    """Records every statement and write transaction run on ONE database file (by path)."""

    def __init__(self, monkeypatch, path: Path) -> None:
        self.path, self.reads, self.writes = str(path), [], []
        query, scalar, write = SQLiteDatabase.query, SQLiteDatabase.scalar, SQLiteDatabase.write

        def counted_query(db, sql, args=()):
            if db.path == self.path:
                self.reads.append(sql.split()[0].upper())
            return query(db, sql, args)

        def counted_scalar(db, sql, args=()):
            if db.path == self.path:
                self.reads.append(sql.split()[0].upper())
            return scalar(db, sql, args)

        def counted_write(db):
            if db.path == self.path:
                self.writes.append("WRITE")
            return write(db)

        monkeypatch.setattr(SQLiteDatabase, "query", counted_query)
        monkeypatch.setattr(SQLiteDatabase, "scalar", counted_scalar)
        monkeypatch.setattr(SQLiteDatabase, "write", counted_write)

    def take(self) -> list[str]:
        out, self.reads = self.reads, []
        return out


def dump(path: Path) -> str:
    con = sqlite3.connect(path)
    try:
        return "\n".join(con.iterdump())
    finally:
        con.close()


def run(at: AppTest) -> AppTest:
    at.run(timeout=90)
    assert not at.exception, [e.value for e in at.exception]
    return at


def body(at: AppTest) -> str:
    return "\n".join([m.value for m in at.markdown] + [c.value for c in at.caption])


@pytest.fixture
def fleet(fleet_database, monkeypatch) -> Path:
    monkeypatch.setenv("AEGIS_DATABASE_PATH", str(fleet_database))
    return fleet_database


@pytest.fixture
def app(fleet) -> AppTest:
    at = AppTest.from_file(APP, default_timeout=90)
    at.session_state["nav"] = PAGE
    return run(at)


def select(at: AppTest, key: str, value: str) -> AppTest:
    at.selectbox(key=key).set_value(value)
    return run(at)


def queue(at: AppTest):
    return next(d.value for d in at.dataframe if {"Incident", "Review"} <= set(d.value.columns))


# ---------------------------------------------------------------- queue and selection
def test_the_queue_lists_every_stored_incident_newest_review_first(app):
    df = queue(app)
    assert len(df) == 50
    assert list(df["Severity"].str.split().str[-1][:19]) == ["CRITICAL"] * 19     # all NEW: severity first
    assert app.session_state["ii_incident"] is None                 # nothing is opened (and read) uninvited
    assert "No incident is open." in body(app)
    text = body(app)
    assert '<div class="title">Incident Intelligence</div>' in text
    assert "<b>50</b> incident(s) across 13 mission(s)" in text and "<b>50</b> awaiting review" in text


def test_filters_narrow_the_queue_and_clear_restores_it(app):
    app.multiselect(key="ii_f_level").set_value(["LOW"])
    run(app)
    assert set(queue(app)["Severity"]) == {"○ LOW"} and len(queue(app)) == 3
    app.text_input(key="ii_f_text").input("SYN-002")
    run(app)
    assert set(queue(app)["Incident"].str[:13]) <= {"AEGIS-SYN-002"}
    app.button(key="ii_clear").click()
    run(app)
    assert len(queue(app)) == 50


def test_a_filter_that_matches_nothing_says_so(app):
    app.multiselect(key="ii_f_mission").set_value(["AEGIS-SYN-001"])          # analysed, no incident
    run(app)
    assert "No incident matches the filters." in body(app)


def test_selecting_an_incident_opens_its_dossier(app):
    select(app, "ii_incident", "AEGIS-SYN-006-I005")
    text = body(app)
    assert "AEGIS-SYN-006-I005" in text and "Drone battery low" in text
    assert [t.label for t in app.tabs][:8] == ["Summary", "Timeline", "Evidence", "Frames", "Telemetry",
                                               "Notifications", "Review", "Provenance"]
    assert "Simulated" in text and "Deterministic" in text                      # provenance tags
    assert "Dossier fingerprint" in text and "TEXT_DESCRIPTION" in text


def test_a_deep_link_opens_the_incident_and_an_unknown_one_is_reported(app):
    app.query_params["incident"] = "AEGIS-SYN-011-I002"
    run(app)
    assert app.session_state["ii_incident"] == "AEGIS-SYN-011-I002"
    app.query_params["incident"] = "AEGIS-NOPE-I001"
    run(app)
    assert "Incident AEGIS-NOPE-I001 from the link is not stored." in body(app)


def test_evidence_inspection_shows_the_hit_and_its_basis(app):
    select(app, "ii_incident", "AEGIS-SYN-006-I005")
    hit = app.session_state["evidence_reader"].dossier("AEGIS-SYN-006-I005").hits[0]
    select(app, "ii_node", hit.hit_id)
    text = body(app)
    assert hit.hit_id in text and "TELEMETRY" in text and "battery_pct" in text


def test_a_shared_frame_leads_to_the_other_incident(app):
    select(app, "ii_incident", "AEGIS-SYN-010-I003")
    select(app, "ii_frame", SHARED_FRAME)
    go = [b for b in app.button if b.key and b.key.startswith("ii_goto_")]
    assert [b.label for b in go] == ["Open incident AEGIS-SYN-010-I002"]
    go[0].click()
    run(app)
    assert app.session_state["ii_incident"] == "AEGIS-SYN-010-I002"


def test_the_stored_review_is_read_only_with_the_reason_shown(app):
    incident = "AEGIS-SYN-002-I001"
    select(app, "ii_incident", incident)
    apply = app.button(key=f"ii_stored_{incident}_apply")
    assert apply.disabled
    assert app.selectbox(key=f"ii_stored_{incident}_status").disabled
    assert "Review actions for stored incidents are disabled in this build" in body(app)


# ---------------------------------------------------------------- safety: no writes, session-only review
def test_a_full_session_writes_nothing_to_the_configured_database(fleet, monkeypatch):
    before = dump(fleet)
    stmts = Statements(monkeypatch, fleet)
    at = AppTest.from_file(APP, default_timeout=90)
    at.session_state["nav"] = PAGE
    run(at)
    incident = "AEGIS-SYN-010-I003"
    select(at, "ii_incident", incident)
    select(at, "ii_frame", SHARED_FRAME)
    at.multiselect(key="ii_f_level").set_value(["CRITICAL"])
    run(at)
    at.text_input(key=f"ii_sim_{incident}_actor").input("Night supervisor")
    at.selectbox(key=f"ii_sim_{incident}_status").set_value(ReviewStatus.ACKNOWLEDGED)
    at.text_area(key=f"ii_sim_{incident}_note").input("Checked the storage camera feed")
    next(b for b in at.button if b.label == "Record in this session").click()
    run(at)
    review = at.session_state["ii_sessions"][incident]
    assert review.status.value == "ACKNOWLEDGED" and review.steps[0].note == "Checked the storage camera feed"
    at.button(key="refresh").click()
    run(at)
    assert stmts.writes == []
    assert set(stmts.reads) <= {"SELECT", "PRAGMA"}
    assert dump(fleet) == before                                    # byte-identical content


def test_the_workspace_module_cannot_reach_a_writable_service():
    source = (Path(APP).parent / "workspaces" / "incident_intelligence.py").read_text(encoding="utf-8")
    for forbidden in ("IncidentReviewService", "review_store", "reviews(", "MissionIngestion",
                      "MissionAnalysis", "build_mission_analysis", "video_store", "build_incident_reviews"):
        assert forbidden not in source, forbidden


# ---------------------------------------------------------------- query budgets
def test_query_budgets_first_load_rerun_incident_and_frame(fleet, monkeypatch):
    at = AppTest.from_file(APP, default_timeout=90)
    at.session_state["nav"] = PAGE
    stmts = Statements(monkeypatch, fleet)
    run(at)
    first = stmts.take()
    assert len(first) <= FIRST_LOAD_BUDGET, first

    at.multiselect(key="ii_f_level").set_value(["HIGH"])           # a rerun: filters, no new data
    run(at)
    assert len(stmts.take()) == RERUN_BUDGET

    select(at, "ii_incident", "AEGIS-SYN-006-I005")                 # the largest dossier in the fleet
    opened = stmts.take()
    assert 0 < len(opened) <= OPEN_INCIDENT_BUDGET, opened

    select(at, "ii_frame", "AEGIS-SYN-006-F047011")
    frame = stmts.take()
    assert 0 < len(frame) <= OPEN_FRAME_BUDGET, frame

    select(at, "ii_incident", "AEGIS-SYN-010-I003")
    stmts.take()
    select(at, "ii_incident", "AEGIS-SYN-006-I005")                 # cached: no read on return
    assert stmts.take() == []

    at.button(key="refresh").click()                                # Refresh re-reads
    run(at)
    assert 0 < len(stmts.take()) <= FIRST_LOAD_BUDGET + OPEN_INCIDENT_BUDGET
