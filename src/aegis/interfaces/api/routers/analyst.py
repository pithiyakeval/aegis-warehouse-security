"""The AI analyst: a language model that investigates a mission with nine read-only evidence tools.

Every question spends language-model compute (or paid tokens on a remote provider), so these
routes are never open to anonymous callers: with authentication enabled (``AEGIS_API_KEY``) they
need the OPERATOR key and are rate limited; without it they exist only on a loopback-bound API
and accept only local clients (like the analysis write, decision D8). The analyst reads
evidence. Authenticated history is stored in a separate journal.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request

from aegis.application.analyst.llm import ChatModel
from aegis.core.analyst_diagnostics import event, fields
from aegis.core.exceptions import LLMUnavailableError
from aegis.domain.llm import ModelStatus
from aegis.interfaces.api.dependencies import AnalystDep, SettingsDep, get_chat_model, require_trusted_caller
from aegis.interfaces.api.investigations import Run
from aegis.interfaces.api.schemas.analyst import AnalystAnswerResponse, AnalystQuestion, AnalystStatusResponse
from aegis.interfaces.api.schemas.common import MissionIdPath, errors

router = APIRouter(tags=["AI Analyst"], dependencies=[Depends(require_trusted_caller)])
InvestigationIdPath = Annotated[str, Path(pattern=r"^[0-9a-f]{32}$", description="From an interrupted "
                                          "or unanswered investigation (`investigation_id`).")]


def _optional_model(request: Request) -> ChatModel | LLMUnavailableError:
    """The configured model, or the reason there is none (the status route reports it, not 503)."""
    try:
        return get_chat_model(request)
    except LLMUnavailableError as exc:
        return exc


@router.get(
    "/analyst/status",
    response_model=AnalystStatusResponse,
    summary="Language model status (operator key; localhost only without authentication)",
    responses=errors(403),
)
def analyst_status(
    request: Request, settings: SettingsDep,
    model: Annotated[ChatModel | LLMUnavailableError, Depends(_optional_model)]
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
                detail="Provider unavailable." if request.state.user else str(model),
            )
        )
    status = AnalystStatusResponse.of(model.status())
    if request.state.user:
        status.endpoint = ""
        status.notice = None
        status.detail = "Provider ready." if status.ready else "Provider unavailable."
        if status.fallback:
            status.fallback.detail = "Provider ready." if status.fallback.ready else "Provider unavailable."
    return status


@router.post(
    "/missions/{mission_id}/analyst/questions",
    response_model=AnalystAnswerResponse,
    summary="Ask the AI analyst about a mission (operator key; localhost only without authentication)",
    responses=errors(401, 403, 404, 422, 429, 502, 503),
)
def ask_analyst(
    request: Request, mission_id: MissionIdPath, body: AnalystQuestion, analyst: AnalystDep
) -> AnalystAnswerResponse:
    """The model investigates the mission by calling evidence tools (at most 4 rounds and 8 tool
    executions), then answers in a fixed JSON structure. Every cited evidence ID is checked against
    what the tools actually returned; anything else is removed and listed in `removed_citations`.
    Findings are interpretation; `evidence` entries, `incidents` and `tool_trace` are stored facts.

    Send the returned `conversation` with the next question for a follow-up. **503**
    `LLM_UNAVAILABLE` when the model is disabled, unreachable, missing or too slow
    (`AEGIS_LLM_TIMEOUT_SECONDS`); **502** `LLM_BAD_RESPONSE` when its reply is unusable. A
    question can take minutes on a CPU-only machine.

    If every provider becomes unavailable AFTER evidence was retrieved, the **503** carries
    `details.partial_response` (the tool trace and the stored evidence retrieved, no interpretation)
    and `details.investigation_id`; while `details.resumable` is true, `POST
    .../analyst/investigations/{investigation_id}/resume` writes the answer from that evidence
    without re-running any tool. The same applies to `status: NO_VALID_ANSWER` responses."""
    with fields(request_id=request.state.request_id, action="ask"):
        event("request_accepted")
        if request.state.user:
            run = Run(request, mission_id)
            prior = run.prior(body.conversation)
            with run.execute():
                return run.finish(*analyst.ask(mission_id, body.question, prior))
        response, conversation = analyst.ask(mission_id, body.question, body.conversation)
    return AnalystAnswerResponse(response=response, conversation=conversation)


@router.post(
    "/missions/{mission_id}/analyst/investigations/{investigation_id}/resume",
    response_model=AnalystAnswerResponse,
    summary="Write the final answer of an interrupted investigation (no tool runs again)",
    responses=errors(401, 403, 404, 422, 429, 502, 503),
)
def resume_investigation(
    request: Request, mission_id: MissionIdPath, investigation_id: InvestigationIdPath, analyst: AnalystDep
) -> AnalystAnswerResponse:
    """The final answer of an investigation that no model could finish, written now from the evidence
    it had already retrieved. No discovery tool runs. Citation validation can recheck IDs.
    The original subject, mission and execution deadline apply after restart.
    **404** for unavailable or consumed checkpoints, **503** again,
    with the investigation still kept, if no model is available yet."""
    with fields(request_id=request.state.request_id, action="resume"):
        event("request_accepted")
        if request.state.user:
            run = Run(request, mission_id)
            with run.execute(investigation_id):
                return run.finish(*analyst.resume(mission_id, investigation_id))
        response, conversation = analyst.resume(mission_id, investigation_id)
    return AnalystAnswerResponse(response=response, conversation=conversation)
