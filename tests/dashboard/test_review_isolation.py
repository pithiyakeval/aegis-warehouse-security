"""Review isolation (UI-1): reviews of scripted session incidents are held in memory for the
browser session and never reach the configured database; reviews already stored there are
shown read only and stay exactly as they were.
"""
import sqlite3
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from aegis.application.incident_review import IncidentReviewService
from aegis.core.config import IN_MEMORY_DATABASE
from aegis.core.exceptions import AegisError
from aegis.domain.incidents.review import ReviewStatus
from aegis.infrastructure.database.sqlite.database import SQLiteDatabase
from aegis.infrastructure.database.sqlite.incident_review_repository import SQLiteIncidentReviewRepository

pytestmark = pytest.mark.dashboard

APP = str(Path(__file__).resolve().parents[2] / "src" / "aegis" / "interfaces" / "dashboard" / "app.py")
STORED = "AEGIS-SYN-002-I001"


def run(at: AppTest) -> AppTest:
    at.run(timeout=90)
    assert not at.exception, [e.value for e in at.exception]
    return at


def dump(path: Path) -> str:
    con = sqlite3.connect(path)
    try:
        return "\n".join(con.iterdump())
    finally:
        con.close()


def text(at: AppTest) -> str:
    return "\n".join([m.value for m in at.markdown] + [c.value for c in at.caption])


@pytest.fixture
def reviewed_fleet(fleet_database, monkeypatch) -> Path:
    """The seeded fleet with one review already stored (as a deployment's existing reviews are)."""
    db = SQLiteDatabase(str(fleet_database))
    service = IncidentReviewService(SQLiteIncidentReviewRepository(db))
    service.change_status(STORED, ReviewStatus.ACKNOWLEDGED, "Existing operator", "stored before UI-1")
    db.close()
    monkeypatch.setenv("AEGIS_DATABASE_PATH", str(fleet_database))
    return fleet_database


def test_session_reviews_never_reach_the_configured_database(reviewed_fleet):
    before = dump(reviewed_fleet)
    at = AppTest.from_file(APP, default_timeout=90)
    at.session_state["nav"] = "Incident center"
    at.session_state["sel_inc"] = 3
    run(at)
    at.text_input(key="operator").set_value("Session operator")
    at.text_area(key="rv_note_3").set_value("Session-only note")
    at.button(key="rv_note_btn_3").click()
    run(at)
    at.selectbox(key="rv_target_3").set_value(ReviewStatus.INVESTIGATING)
    at.button(key="rv_apply_3").click()
    run(at)

    store = at.session_state["reviews"]
    assert store.database_path == IN_MEMORY_DATABASE and not store.is_persistent
    assert sum(store.service.status_counts().values()) == 1           # the session review exists ...
    assert dump(reviewed_fleet) == before                              # ... and the database is untouched
    assert "held in memory for this browser session only" in text(at)


def test_the_session_store_refuses_a_stored_mission_incident(reviewed_fleet):
    at = run(AppTest.from_file(APP, default_timeout=90))
    with pytest.raises(AegisError):
        at.session_state["reviews"].service.change_status(STORED, ReviewStatus.RESOLVED, "Someone")


def test_stored_reviews_are_shown_read_only_and_unchanged(reviewed_fleet):
    before = dump(reviewed_fleet)
    at = run(AppTest.from_file(APP, default_timeout=90))                # Overview
    body = text(at)
    assert "Latest stored operator actions" in body and STORED in body and "Existing operator" in body
    assert "Stored reviews (read only)" in body and "Simulation reviews (this session)" in body
    stored = at.session_state["stored_reviews"]
    assert {n for n in dir(stored) if not n.startswith("_")} == {"database_path", "is_persistent",
                                                                 "recent_activity", "status_counts"}

    at.session_state["nav"] = "Incident intelligence"
    run(at)
    at.selectbox(key="ii_incident").set_value(STORED)
    run(at)
    assert at.button(key=f"ii_stored_{STORED}_apply").disabled
    assert "stored before UI-1" in text(at)                             # the stored audit trail, verbatim
    assert dump(reviewed_fleet) == before
