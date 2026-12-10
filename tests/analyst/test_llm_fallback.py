"""Automatic provider fallback (Groq first, Gemini second) behind the ChatModel port.

Unit tests drive ``FallbackChatModel`` with scripted providers and a fake clock. The end-to-end
tests run the real InvestigationAgent over the real Groq adapter (faked HTTP) and the real
Gemini adapter (faked SDK client), with Groq hitting its rate limit in the middle of an
investigation. No network.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

import pytest

from aegis.application.analyst import AnalystTools, InvestigationAgent
from aegis.core.exceptions import (
    LLMResponseError,
    LLMStructuredOutputError,
    LLMTemporarilyUnavailableError,
    LLMUnavailableError,
)
from aegis.domain.llm import ChatMessage, ChatReply, ModelStatus
from aegis.infrastructure.llm import groq, router
from aegis.infrastructure.llm.gemini import GeminiChatModel
from aegis.infrastructure.llm.groq import GroqChatModel
from aegis.infrastructure.llm.router import FallbackChatModel, Provider, ProviderHealth
from aegis.infrastructure.llm.transcript import FINALIZE_REQUEST

USER = [ChatMessage(role="user", content="q")]
SWITCH = "Groq rate limit reached. Continuing investigation with Gemini."


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class Scripted:
    """A provider that plays back replies or raises scripted errors, recording what it was sent."""

    def __init__(self, label: str, *script: Any, ready: bool = True) -> None:
        self.name = f"{label}-model"
        self.label = label
        self.script = list(script)
        self.sent: list[list[ChatMessage]] = []
        self.ready = ready

    def chat(
        self,
        messages: Sequence[ChatMessage],
        tools: Sequence[dict[str, Any]] = (),
        response_format: dict[str, Any] | None = None,
        max_tokens: int | None = None,
    ) -> ChatReply:
        self.sent.append(list(messages))
        step = self.script.pop(0)
        if isinstance(step, BaseException):
            raise step
        return ChatReply(
            message=ChatMessage(role="assistant", content=step), model=self.name, provider=self.label
        )

    def status(self) -> ModelStatus:
        return ModelStatus(
            provider=self.label,
            model=self.name,
            endpoint=f"https://{self.label}",
            configured=True,
            reachable=self.ready,
            model_available=self.ready,
            supports_tools=True,
            detail=f"{self.label} ok" if self.ready else f"{self.label} down",
        )


def chain(
    primary: Scripted, fallback: Scripted, *, fallback_configured: bool = True, clock: Clock | None = None
) -> tuple[FallbackChatModel, ProviderHealth]:
    health = ProviderHealth(clock=clock or Clock())
    providers = [
        Provider("groq", "Groq", primary, True, "GROQ_API_KEY"),
        Provider("gemini", "Gemini", fallback, fallback_configured, "GEMINI_API_KEY"),
    ]
    return FallbackChatModel(providers, health=health), health


def rate_limited(after: float | None = 30) -> LLMTemporarilyUnavailableError:
    return LLMTemporarilyUnavailableError(
        "Groq rate limit reached (HTTP 429)", retry_after=after, rate_limited=True
    )


# ---------------------------------------------------------------- routing
def test_groq_answers_without_touching_gemini() -> None:
    groq_m, gemini_m = Scripted("groq", "hello"), Scripted("gemini")
    chat, health = chain(groq_m, gemini_m)
    reply = chat.chat(USER)
    assert (reply.message.content, reply.provider, reply.notice) == ("hello", "groq", None)
    assert gemini_m.sent == [] and health.remaining("groq") == 0
    assert chat.name == "groq-model"


def test_a_groq_rate_limit_switches_the_same_request_to_gemini() -> None:
    groq_m, gemini_m = Scripted("groq", rate_limited(30)), Scripted("gemini", "from gemini")
    chat, health = chain(groq_m, gemini_m)
    reply = chat.chat(USER, max_tokens=256)
    assert (reply.message.content, reply.provider, reply.notice) == ("from gemini", "gemini", SWITCH)
    assert gemini_m.sent == groq_m.sent == [USER]  # the same request, sent once to each
    assert health.remaining("groq") == 30 and chat.name == "gemini-model"


def test_an_outage_switches_with_its_own_wording() -> None:
    groq_m = Scripted("groq", LLMTemporarilyUnavailableError("Groq is temporarily unavailable (HTTP 503)"))
    chat, _ = chain(groq_m, Scripted("gemini", "ok"))
    assert chat.chat(USER).notice == "Groq temporarily unavailable. Continuing investigation with Gemini."


@pytest.mark.parametrize(
    "error",
    [
        LLMUnavailableError("Groq rejected the API key (HTTP 401): check GROQ_API_KEY."),
        LLMUnavailableError("The model 'x' is not available on Groq. Check AEGIS_GROQ_MODEL."),
        LLMResponseError("Groq sent tool arguments that are not JSON."),
        LLMStructuredOutputError("Groq could not produce the structured answer", code="json_validate_failed"),
    ],
)
def test_auth_config_and_bad_output_never_fall_back(error: Exception) -> None:
    gemini_m = Scripted("gemini", "should not be used")
    chat, health = chain(Scripted("groq", error), gemini_m)
    with pytest.raises(type(error)) as caught:
        chat.chat(USER)
    assert caught.value is error and gemini_m.sent == [] and health.remaining("groq") == 0


def test_application_bugs_propagate() -> None:
    chat, _ = chain(Scripted("groq", KeyError("bug")), Scripted("gemini", "x"))
    with pytest.raises(KeyError):
        chat.chat(USER)


def test_both_providers_down_is_a_clear_actionable_error() -> None:
    gemini_down = LLMTemporarilyUnavailableError(
        "Gemini rate limit or quota reached (HTTP 429)", retry_after=12
    )
    chat, _ = chain(Scripted("groq", rate_limited(40)), Scripted("gemini", gemini_down))
    with pytest.raises(LLMTemporarilyUnavailableError) as caught:
        chat.chat(USER)
    message = str(caught.value)
    assert "No cloud language model is available" in message
    assert "Groq rate limit reached" in message and "Gemini rate limit or quota reached" in message
    assert "Try again in about 12 s" in message and "AEGIS_LLM_PROVIDER=ollama" in message
    assert caught.value.retry_after == 12


def test_no_gemini_key_means_no_silent_switch_and_says_so() -> None:
    gemini_m = Scripted("gemini", "x")
    chat, _ = chain(Scripted("groq", rate_limited(20)), gemini_m, fallback_configured=False)
    with pytest.raises(LLMTemporarilyUnavailableError, match="GEMINI_API_KEY is not set"):
        chat.chat(USER)
    assert gemini_m.sent == []


def test_an_unconfigured_primary_is_skipped_for_a_configured_fallback() -> None:
    health = ProviderHealth(clock=Clock())
    groq_m, gemini_m = Scripted("groq", "x"), Scripted("gemini", "ok")
    chat = FallbackChatModel(
        [
            Provider("groq", "Groq", groq_m, False, "GROQ_API_KEY"),
            Provider("gemini", "Gemini", gemini_m, True, "K"),
        ],
        health=health,
    )
    assert chat.chat(USER).provider == "gemini" and groq_m.sent == []


# ---------------------------------------------------------------- cooldown and Retry-After
def test_cooldown_skips_groq_until_its_retry_after_has_passed() -> None:
    clock = Clock()
    groq_m = Scripted("groq", rate_limited(30), "groq again")
    gemini_m = Scripted("gemini", "g1", "g2", "g3")
    chat, health = chain(groq_m, gemini_m, clock=clock)
    chat.chat(USER)
    clock.now += 10
    second = chat.chat(USER)
    assert second.provider == "gemini" and len(groq_m.sent) == 1  # Groq not even tried while cooling
    assert second.notice is None  # one notice per switch, not one per round
    fresh = FallbackChatModel(chat.providers, health=health)  # e.g. the next API request
    cooling = "Groq is cooling down (20 s left). Continuing investigation with Gemini."
    assert fresh.chat(USER).notice == cooling
    clock.now += 21
    third = chat.chat(USER)
    assert (third.provider, third.notice) == ("groq", None) and health.remaining("groq") == 0


@pytest.mark.parametrize(
    ("retry_after", "cooldown"),
    [
        (None, router.DEFAULT_COOLDOWN_SECONDS),
        (1, router.MIN_COOLDOWN_SECONDS),
        (86_400, router.MAX_COOLDOWN_SECONDS),
    ],
)
def test_cooldowns_are_bounded(retry_after: float | None, cooldown: float) -> None:
    chat, health = chain(Scripted("groq", rate_limited(retry_after)), Scripted("gemini", "ok"))
    chat.chat(USER)
    assert health.remaining("groq") == cooldown


def test_nothing_waits_when_every_provider_is_cooling() -> None:
    clock = Clock()
    gemini_down = LLMTemporarilyUnavailableError("Gemini down", retry_after=50)
    groq_m, gemini_m = Scripted("groq", rate_limited(30)), Scripted("gemini", gemini_down)
    chat, _ = chain(groq_m, gemini_m, clock=clock)
    with pytest.raises(LLMTemporarilyUnavailableError):
        chat.chat(USER)
    with pytest.raises(LLMTemporarilyUnavailableError, match="Try again in about 30 s"):
        chat.chat(USER)  # fails at once: neither provider is asked again
    assert len(groq_m.sent) == len(gemini_m.sent) == 1


def test_groq_does_not_sleep_on_retry_after_inside_a_chain(monkeypatch: pytest.MonkeyPatch, llm: Any) -> None:
    """The factory gives Groq a zero wait when Gemini can take over, so the user is not blocked."""
    from aegis.bootstrap.container import build_chat_model
    from aegis.core.config import Settings

    chat = build_chat_model(Settings(llm_provider="groq", groq_api_key="g", gemini_api_key="k"))
    assert isinstance(chat, FallbackChatModel)
    groq_model = chat.providers[0].model
    assert isinstance(groq_model, GroqChatModel)
    sleeps: list[float] = []
    groq_model._sleep = sleeps.append
    fake = llm.FakeHTTP(llm.http_error(429, "Rate limit reached", retry_after="3"))
    monkeypatch.setattr(groq.urllib.request, "urlopen", fake)
    with pytest.raises(LLMTemporarilyUnavailableError):
        groq_model.chat(USER)
    assert sleeps == [] and len(fake.requests) == 1


# ---------------------------------------------------------------- status
def test_status_reports_the_active_provider_and_the_fallback() -> None:
    chat, _ = chain(Scripted("groq", ready=True), Scripted("gemini", ready=True))
    status = chat.status()
    assert (status.provider, status.ready, status.notice) == ("groq", True, None)
    assert status.fallback is not None and (status.fallback.provider, status.fallback.ready) == (
        "gemini",
        True,
    )


def test_status_while_groq_cools_down_shows_gemini_active() -> None:
    chat, _ = chain(Scripted("groq", rate_limited(45), ready=True), Scripted("gemini", "ok", ready=True))
    chat.chat(USER)
    status = chat.status()
    assert status.provider == "gemini" and status.ready
    assert status.notice == "Groq is cooling down after: rate limit reached (45 s left); Gemini is active."
    assert status.fallback is not None and status.fallback.provider == "groq"


def test_status_when_nothing_is_ready() -> None:
    chat, _ = chain(Scripted("groq", ready=False), Scripted("gemini", ready=False))
    status = chat.status()
    assert status.provider == "groq" and not status.ready and status.notice == "No provider is ready."


def test_the_fallback_model_is_exposed_for_direct_use() -> None:
    gemini_m = Scripted("gemini")
    chat, _ = chain(Scripted("groq"), gemini_m)
    assert chat.fallback_model is gemini_m
    no_key, _ = chain(Scripted("groq"), gemini_m, fallback_configured=False)
    assert no_key.fallback_model is None


# ---------------------------------------------------------------- end to end: switch mid-investigation
SECRET = "groq private reasoning, never for gemini or the user"


def _real_chain(
    monkeypatch: pytest.MonkeyPatch, llm: Any, groq_replies: list[Any], gemini: Any
) -> tuple[Any, Any]:
    http = llm.FakeHTTP(*groq_replies)
    monkeypatch.setattr(groq.urllib.request, "urlopen", http)
    groq_model = GroqChatModel("gsk_test", rate_limit_wait_seconds=0)
    gemini_model = GeminiChatModel("AIza_test", client=gemini)
    chat = FallbackChatModel(
        [
            Provider("groq", "Groq", groq_model, True, "GROQ_API_KEY"),
            Provider("gemini", "Gemini", gemini_model, True, "GEMINI_API_KEY"),
        ],
        health=ProviderHealth(clock=Clock()),
    )
    return chat, http


def test_groq_rate_limit_mid_investigation_continues_on_gemini(
    monkeypatch: pytest.MonkeyPatch, llm: Any, tools: AnalystTools, kit: Any
) -> None:
    fabricated = "AEGIS-DEMO-001-I999"
    retrieved: list[str] = []

    def final(contents: list[Any], config: Any) -> Any:
        assert config.tools is None and config.response_json_schema is not None
        assert llm.parts_of(contents)[-1] == ("user", "text", FINALIZE_REQUEST)
        evidence = llm.parts_of(contents)[-2][2]
        incident = next(i for i in kit.ids_in([evidence]) if "-I" in i)  # found by GROQ's tool round
        retrieved.append(incident)
        finding = {
            "title": "t",
            "explanation": "e",
            "severity": "HIGH",
            "evidence_ids": [incident, fabricated],
        }
        return llm.gemini_reply(llm.text(kit.answer([finding], answer="Completed on Gemini.")))

    gemini = llm.FakeGemini(
        llm.gemini_reply(llm.function_call("get_mission_details", {}, "g2", b"sig-g2")),
        llm.gemini_reply(llm.text("Enough evidence.")),
        final,
    )
    chat, http = _real_chain(
        monkeypatch,
        llm,
        [
            llm.groq_completion(
                None, [llm.groq_call("call_inc", "search_incidents", '{"limit": 3}')], reasoning=SECRET
            ),
            llm.http_error(429, "Rate limit reached for model openai/gpt-oss-20b", retry_after="40"),
        ],
        gemini,
    )
    executed: list[str] = []
    original = tools.execute

    def counting(name: str, arguments: dict[str, Any], *, mission_id: str) -> Any:
        executed.append(name)
        return original(name, arguments, mission_id=mission_id)

    monkeypatch.setattr(tools, "execute", counting)
    response, _ = InvestigationAgent(chat, tools).ask(kit.DEMO, "What were the most serious incidents?")

    # Each tool ran exactly once: nothing was repeated because the provider changed.
    assert executed == ["get_mission_summary", "search_incidents", "get_mission_details"]
    assert [t.tool for t in response.tool_trace] == executed
    assert len(http.requests) == 2  # Groq: round 1, then the rate-limited round 2

    # Gemini received the same history Groq would have: Groq's call and its real result.
    sent = gemini.requests[0]["contents"]
    assert llm.parts_of(sent)[-2:] == [
        ("model", "call", ("call_inc", "search_incidents")),
        ("user", "response", ("call_inc", "search_incidents")),
    ]
    assert sent[-2].parts[0].thought_signature == b"skip_thought_signature_validator"
    groq_result = next(m for m in http.requests[1]["body"]["messages"] if m["role"] == "tool")["content"]
    assert sent[-1].parts[0].function_response.response == json.loads(groq_result)
    assert all(SECRET not in repr(r) for r in gemini.requests)  # Groq reasoning never sent to Gemini

    # The answer: evidence from before the switch survives, citation checks still apply.
    assert response.answer == "Completed on Gemini."
    assert response.findings[0].evidence_ids == retrieved and response.removed_citations == [fabricated]
    assert response.notices == [SWITCH]
    assert response.model == "gemini-3.8-flash"
    assert SECRET not in response.model_dump_json()


def test_both_providers_failing_mid_investigation_returns_a_useful_error(
    monkeypatch: pytest.MonkeyPatch, llm: Any, tools: AnalystTools, kit: Any
) -> None:
    from google.genai import errors as genai_errors

    quota = genai_errors.ClientError(
        429, {"error": {"code": 429, "message": "Quota exceeded", "status": "x"}}
    )
    chat, _ = _real_chain(
        monkeypatch,
        llm,
        [
            llm.groq_completion(None, [llm.groq_call("c1", "search_incidents", "{}")]),
            llm.http_error(429, "Rate limit reached", retry_after="40"),
        ],
        llm.FakeGemini(quota),
    )
    with pytest.raises(LLMTemporarilyUnavailableError) as caught:
        InvestigationAgent(chat, tools).ask(kit.DEMO, "Anything serious?")
    message = str(caught.value)
    assert "Groq rate limit reached" in message and "Gemini rate limit or quota reached" in message
    assert "Try again in about" in message
