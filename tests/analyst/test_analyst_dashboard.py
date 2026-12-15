"""The AI analyst workspace (headless, via Streamlit AppTest) with a scripted model."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from streamlit.testing.v1 import AppTest

pytestmark = pytest.mark.dashboard

APP = str(Path(__file__).resolve().parents[2] / "src" / "aegis" / "interfaces" / "dashboard" / "app.py")
DEMO = "AEGIS-DEMO-001"
I_VAN, F_VAN = f"{DEMO}-I001", f"{DEMO}-F012811"


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("AEGIS_DATABASE_BACKEND", "sqlite")
    monkeypatch.setenv(
        "AEGIS_DATABASE_PATH",
        str(tmp_path / "aegis-analyst-dashboard.db"),
    )
    monkeypatch.setenv("AEGIS_LLM_PROVIDER", "none")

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


def text(at: AppTest) -> str:
    return "\n".join(
        [m.value for m in at.markdown]
        + [c.value for c in at.caption]
        + [w.value for w in at.warning]
        + [e.value for e in at.error]
    )


@pytest.fixture
def app() -> AppTest:
    at = run(AppTest.from_file(APP, default_timeout=60))
    go(at, "Video intelligence")
    click(at, "vi_load_demo")
    return go(at, "AI analyst")


def test_without_a_model_nothing_is_answered(app: AppTest) -> None:
    body = text(app)
    assert ">NOT CONFIGURED<" in body and "AEGIS_LLM_PROVIDER=none" in body
    assert "No answer is produced without the model" in body
    assert app.button(key="an_ex_0").disabled
    # the global status strip tells the truth too (it replaced the header chip in UI-1)
    assert '<span class="k">Analyst</span><b>not configured</b><span class="basis">probed</span>' in body


def test_the_mission_can_be_analysed_from_the_workspace(app: AppTest) -> None:
    assert ">NOT ANALYSED<" in text(app)
    click(app, "an_analyse")
    assert ">NOT ANALYSED<" not in text(app)


def test_a_question_and_a_follow_up_show_findings_evidence_and_tools(app: AppTest, kit: Any) -> None:
    click(app, "an_analyse")
    finding = {
        "title": "Unknown vehicle at Gate A",
        "explanation": "A van was described at Gate A.",
        "severity": "HIGH",
        "occurred_at": "2026-12-08T00:37:07",
        "evidence_ids": [I_VAN, F_VAN],
    }
    app.session_state["chat_model"] = kit.ScriptedModel(
        [
            [("search_incidents", {"location": "Gate A"}), ("get_incident_details", {"incident_id": I_VAN})],
            "READY",
            [("get_frame_details", {"frame_id": F_VAN})],
        ],
        [
            kit.answer([finding], answer="A HIGH incident: an unknown van at Gate A."),
            kit.answer(
                [{**finding, "title": "Frame evidence", "evidence_ids": [F_VAN]}], answer="Frame F012811."
            ),
        ],
    )
    click(app, "an_status")
    assert ">CONNECTED<" in text(app) and not app.button(key="an_ex_0").disabled

    click(app, "an_ex_0")  # scenario A
    body = text(app)
    assert "A HIGH incident: an unknown van at Gate A." in body
    assert "Unknown vehicle at Gate A" in body and f'<span class="ref">{I_VAN}</span>' in body
    tools = next(d.value for d in app.dataframe if "Tool" in d.value.columns)
    assert list(tools["Tool"]) == ["get_mission_summary", "search_incidents", "get_incident_details"]

    click(app, "an_ex_3")  # scenario D, a follow-up
    assert "**Conversation** · 2 answer(s)" in text(app)
    assert len(app.session_state["an_thread"]["conversation"].turns) == 2
    click(app, "an_new")
    assert "No question asked about this mission yet." in text(app)


def test_a_model_failure_is_shown_as_an_error_not_an_answer(app: AppTest) -> None:
    from aegis.core.exceptions import LLMUnavailableError

    class Down:
        name = "down"

        def status(self) -> Any:
            from aegis.domain.llm import ModelStatus

            return ModelStatus(
                provider="ollama",
                model="down",
                endpoint="http://x",
                configured=True,
                reachable=True,
                model_available=True,
                supports_tools=True,
                detail="ok",
            )

        def chat(self, *args: Any, **kwargs: Any) -> Any:
            raise LLMUnavailableError(
                "The model 'down' did not answer within 90 s (AEGIS_LLM_TIMEOUT_SECONDS)."
            )

    app.session_state["chat_model"] = Down()
    click(app, "an_status")
    click(app, "an_ex_2")
    assert any("did not answer within 90 s" in e.value for e in app.error)
    assert "No question asked about this mission yet." in text(app)
