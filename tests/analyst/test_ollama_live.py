"""Live smoke test against the REAL configured model (Ollama). Opt-in, never part of the default run.

    $env:AEGIS_LIVE_LLM_TESTS = "1"; $env:AEGIS_LLM_TIMEOUT_SECONDS = "300"
    python -m pytest -q tests/analyst/test_ollama_live.py

Requires Ollama running with the configured model (default ministral-3:3b). On a CPU-only
machine the agent test takes several minutes.
"""

from __future__ import annotations

import os
from typing import Any

import pytest

from aegis.bootstrap.container import (
    build_analyst,
    build_chat_model,
    build_mission_analysis,
    build_video_intelligence,
)
from aegis.core.config import Settings
from aegis.domain.llm import ChatMessage

pytestmark = pytest.mark.skipif(
    os.environ.get("AEGIS_LIVE_LLM_TESTS") != "1",
    reason="live LLM test: set AEGIS_LIVE_LLM_TESTS=1 with Ollama running",
)
DEMO = "AEGIS-DEMO-001"

BATTERY_TOOL = {
    "type": "function",
    "function": {
        "name": "get_battery_level",
        "description": "Battery percentage of a drone at a time.",
        "parameters": {
            "type": "object",
            "properties": {"drone_id": {"type": "string"}, "time": {"type": "string"}},
            "required": ["drone_id", "time"],
        },
    },
}


@pytest.fixture(scope="module")
def settings() -> Settings:
    return Settings.from_env({**os.environ, "AEGIS_DATABASE_PATH": ":memory:"})  # never the real database


def test_model_is_ready(settings: Settings) -> None:
    status = build_chat_model(settings).status()
    assert status.ready, status.detail


def test_native_tool_call_round_trip(settings: Settings) -> None:
    model = build_chat_model(settings)
    messages = [
        ChatMessage(role="system", content="Use the tools to answer. Do not guess."),
        ChatMessage(role="user", content="What was the battery level of drone D-7 at 2026-12-08T01:30:00?"),
    ]
    first = model.chat(messages, [BATTERY_TOOL], max_tokens=256)
    (call,) = first.message.tool_calls
    assert call.name == "get_battery_level" and call.arguments.get("drone_id") == "D-7"
    messages += [first.message, ChatMessage(role="tool", tool_name=call.name, content='{"battery_pct": 37}')]
    second = model.chat(messages, [BATTERY_TOOL])
    assert "37" in second.message.content


def test_the_agent_investigates_gate_a(settings: Settings) -> None:
    store: Any = build_video_intelligence(settings)
    try:
        store.load_demo_mission()
        build_mission_analysis(store).analyse(DEMO)
        response, _ = build_analyst(store).ask(
            DEMO, "Investigate Gate A. What happened there and how serious was it?"
        )
    finally:
        store.close()
    assert any(t.requested_by == "model" and t.ok for t in response.tool_trace)  # the model really used tools
    cited = set(response.evidence_ids)
    assert cited and all(i.startswith(DEMO) for i in cited)  # every citation verified
    assert response.findings
