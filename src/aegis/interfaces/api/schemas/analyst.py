"""API schemas for the AI analyst (the tool-using investigation agent)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from aegis.application.analyst import MAX_QUESTION_CHARS, MAX_ROUNDS, MAX_TOOL_CALLS, TOOL_NAMES
from aegis.application.analyst.schemas import AgentResponse, Conversation
from aegis.domain.llm import ModelStatus


class AnalystFallbackStatus(BaseModel):
    """The automatic fallback provider (the next one in the chain). Never includes a key."""

    provider: str = Field(description="`groq` or `gemini`.")
    model: str
    configured: bool = Field(description="Its API key is set (the key itself is never shown).")
    reachable: bool
    model_available: bool
    supports_tools: bool | None = Field(description="Native function calling (null: not verified).")
    ready: bool
    detail: str

    @classmethod
    def of(cls, status: ModelStatus) -> AnalystFallbackStatus:
        return cls(**status.model_dump(exclude={"fallback", "notice", "endpoint"}), ready=status.ready)


class AnalystStatusResponse(BaseModel):
    provider: str = Field(
        description="The ACTIVE provider: `ollama`, `groq`, `gemini`, or `none` when the analyst is disabled."
    )
    model: str
    endpoint: str = Field(description="The configured provider base URL (never the API key).")
    configured: bool
    reachable: bool = Field(description="The endpoint answered just now.")
    model_available: bool = Field(description="The model is installed at the endpoint.")
    supports_tools: bool | None = Field(
        description="The model declares native tool calling (null: the endpoint does not report it)."
    )
    ready: bool = Field(description="Configured, reachable, installed and not known to lack tool calling.")
    detail: str
    tools: list[str] = Field(description="The evidence tools the model may call.")
    max_rounds: int = Field(description="Tool-calling rounds per question.")
    max_tool_calls: int = Field(description="Tool executions per question.")
    fallback: AnalystFallbackStatus | None = Field(
        default=None,
        description="With automatic fallback (AEGIS_LLM_PROVIDER=groq or gemini): the other cloud provider.",
    )
    notice: str | None = Field(default=None, description="e.g. that the primary provider is cooling down.")

    @classmethod
    def of(cls, status: ModelStatus) -> AnalystStatusResponse:
        return cls(
            **status.model_dump(exclude={"fallback"}),
            fallback=AnalystFallbackStatus.of(status.fallback) if status.fallback else None,
            ready=status.ready,
            tools=list(TOOL_NAMES),
            max_rounds=MAX_ROUNDS,
            max_tool_calls=MAX_TOOL_CALLS,
        )


class AnalystQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(
        min_length=1,
        max_length=MAX_QUESTION_CHARS,
        examples=["What happened near Gate A during this mission?"],
    )
    conversation: Conversation | None = Field(
        default=None,
        description="The `conversation` returned by the previous answer, for a follow-up question. "
        "Evidence IDs from earlier turns are re-verified against the database before reuse.",
    )


class InvestigationSummary(BaseModel):
    investigation_id: str
    conversation_id: str
    question: str
    status: str
    saved_at: float
    expires_at: float
    recover_until: float | None


class AnalystAnswerResponse(BaseModel):
    session_only: bool = Field(default=False, description="Available only until process exit or eviction.")
    stored: bool = Field(default=False, description="Committed to the durable private journal.")
    response: AgentResponse = Field(
        description="The validated answer. Every evidence ID was retrieved by a tool in this or a verified "
        "earlier turn; unverifiable citations are listed in `removed_citations`."
    )
    conversation: Conversation = Field(description="Send back with the next question to ask a follow-up.")
