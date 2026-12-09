"""LLM security analyst: nine read-only evidence tools and a bounded investigation agent.

The model reasons and chooses tools; the tools read stored evidence through the
application services; the agent validates every citation before answering.
"""

from aegis.application.analyst.agent import (
    MAX_QUESTION_CHARS,
    MAX_ROUNDS,
    MAX_TOOL_CALLS,
    InvestigationAgent,
    answer_error,
)
from aegis.application.analyst.schemas import AgentResponse, Conversation, Finding
from aegis.application.analyst.tools import TOOL_NAMES, AnalystTools

__all__ = [
    "MAX_QUESTION_CHARS",
    "MAX_ROUNDS",
    "MAX_TOOL_CALLS",
    "TOOL_NAMES",
    "AgentResponse",
    "AnalystTools",
    "Conversation",
    "Finding",
    "InvestigationAgent",
    "answer_error",
]
