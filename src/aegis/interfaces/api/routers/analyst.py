"""The AI analyst: a language model that investigates a mission with nine read-only evidence tools.

Both routes are mounted only when the API is bound to a loopback address and accept only local
clients (like the analysis write, decision D8). The API has no authentication, and every
question spends language-model compute (or paid tokens on a remote provider), so it is never
offered to other machines. The analyst reads evidence; it writes nothing to the database.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from aegis.application.analyst.llm import ChatModel
from aegis.core.exceptions import LLMUnavailableError
from aegis.domain.llm import ModelStatus
from aegis.interfaces.api.dependencies import AnalystDep, SettingsDep, get_chat_model, require_local_client
from aegis.interfaces.api.schemas.analyst import AnalystAnswerResponse, AnalystQuestion, AnalystStatusResponse
from aegis.interfaces.api.schemas.common import MissionIdPath, errors

router = APIRouter(tags=["AI Analyst"], dependencies=[Depends(require_local_client)])


def _optional_model(request: Request) -> ChatModel | LLMUnavailableError:
    """The configured model, or the reason there is none (the status route reports it, not 503)."""
    try:
        return get_chat_model(request)
    except LLMUnavailableError as exc:
        return exc


@router.get(
    "/analyst/status",
    response_model=AnalystStatusResponse,
    summary="Language model status (localhost only)",
    responses=errors(403),
)
def analyst_status(
    settings: SettingsDep, model: Annotated[ChatModel | LLMUnavailableError, Depends(_optional_model)]
) -> AnalystStatusResponse:
    """Probes the configured provider now (Ollama: reachable, model installed, tool calling
    declared; Groq / Gemini: API key set and accepted, model offered). With automatic fallback
    the active provider is reported, with the other one under `fallback`. Nothing is assumed: `ready` is true
    only when every check holds. With `AEGIS_LLM_PROVIDER=none` the analyst is reported as not
    configured."""
    if isinstance(model, LLMUnavailableError):
        return AnalystStatusResponse.of(
            ModelStatus(
                provider=settings.llm_provider,
                model=settings.llm_model,
                endpoint="",
                configured=False,
                reachable=False,
                model_available=False,
                supports_tools=False,
                detail=str(model),
            )
        )
    return AnalystStatusResponse.of(model.status())


@router.post(
    "/missions/{mission_id}/analyst/questions",
    response_model=AnalystAnswerResponse,
    summary="Ask the AI analyst about a mission (localhost only)",
    responses=errors(403, 404, 422, 502, 503),
)
def ask_analyst(
    mission_id: MissionIdPath, body: AnalystQuestion, analyst: AnalystDep
) -> AnalystAnswerResponse:
    """The model investigates the mission by calling evidence tools (at most 4 rounds and 8 tool
    executions), then answers in a fixed JSON structure. Every cited evidence ID is checked against
    what the tools actually returned; anything else is removed and listed in `removed_citations`.
    Findings are interpretation; `evidence` entries, `incidents` and `tool_trace` are stored facts.

    Send the returned `conversation` with the next question for a follow-up. **503**
    `LLM_UNAVAILABLE` when the model is disabled, unreachable, missing or too slow
    (`AEGIS_LLM_TIMEOUT_SECONDS`); **502** `LLM_BAD_RESPONSE` when its reply is unusable. A
    question can take minutes on a CPU-only machine."""
    response, conversation = analyst.ask(mission_id, body.question, body.conversation)
    return AnalystAnswerResponse(response=response, conversation=conversation)
