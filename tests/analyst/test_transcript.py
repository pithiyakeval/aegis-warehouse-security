"""infrastructure/llm/transcript.py: the flattened history for the structured final answer (F1/D1).

The agent never appends the model's READY reply, so after tool rounds the flattened history ends
with the evidence block. The model must still be asked, explicitly, for the final answer; when
the agent ends the request with its own instruction (a correction, the simpler retry), that
instruction is the last word and nothing is added after it.
"""

from __future__ import annotations

from aegis.application.analyst.agent import SIMPLE_FINAL_INSTRUCTION
from aegis.domain.llm import ChatMessage, ToolCall
from aegis.infrastructure.llm.transcript import EVIDENCE_HEADER, FINALIZE_REQUEST, final_answer_messages

SYSTEM = ChatMessage(role="system", content="rules")
QUESTION = ChatMessage(role="user", content="Question: what happened?")


def call(name: str, call_id: str, **arguments: object) -> ChatMessage:
    return ChatMessage(
        role="assistant", tool_calls=(ToolCall(name=name, arguments=arguments, call_id=call_id),)
    )


def result(name: str, call_id: str, content: str) -> ChatMessage:
    return ChatMessage(role="tool", tool_name=name, tool_call_id=call_id, content=content)


TOOL_ROUNDS = [
    SYSTEM,
    QUESTION,
    call("search_incidents", "c1", limit=3),
    result("search_incidents", "c1", '{"ids": ["M-I001"]}'),
    call("get_incident_details", "c2", incident_id="M-I001"),
    result("get_incident_details", "c2", '{"incident": "M-I001", "level": "HIGH"}'),
]
EVIDENCE = (
    EVIDENCE_HEADER
    + '\n\nTool: search_incidents\nArguments: {"limit": 3}\nResult:\n{"ids": ["M-I001"]}'
    + '\n\nTool: get_incident_details\nArguments: {"incident_id": "M-I001"}\nResult:\n'
    + '{"incident": "M-I001", "level": "HIGH"}'
)


def shape(messages: list[ChatMessage]) -> list[tuple[str, str]]:
    return [(m.role, m.content) for m in messages]


def test_a_trailing_evidence_block_is_followed_by_the_final_answer_request() -> None:
    assert shape(final_answer_messages(TOOL_ROUNDS)) == [
        ("system", "rules"),
        ("user", "Question: what happened?"),
        ("user", EVIDENCE),  # every call and result, in order, nothing dropped
        ("user", FINALIZE_REQUEST),  # the explicit request: the model writes the answer now
    ]


def test_an_unanswered_trailing_call_is_still_shown_then_the_answer_is_requested() -> None:
    flat = final_answer_messages([SYSTEM, QUESTION, call("search_frames", "c9", query="van")])
    assert flat[-2].content.endswith('Tool: search_frames\nArguments: {"query": "van"}\nResult:\n'
                                     "(no result was returned)")  # fmt: skip
    assert flat[-1] == ChatMessage(role="user", content=FINALIZE_REQUEST)


def test_the_agents_correction_stays_the_last_word() -> None:
    """``_final_answer``'s retry: the rejected reply, then the agent's own correction."""
    correction = ChatMessage(
        role="user", content="Your answer could not be used (...). Return only the JSON."
    )
    history = [*TOOL_ROUNDS, ChatMessage(role="assistant", content='{"answer": "x"}'), correction]
    assert shape(final_answer_messages(history)) == [
        ("system", "rules"),
        ("user", "Question: what happened?"),
        ("user", EVIDENCE),
        ("assistant", '{"answer": "x"}'),
        ("user", correction.content),
    ]


def test_the_simpler_retry_instruction_stays_the_last_word() -> None:
    history = [*TOOL_ROUNDS, ChatMessage(role="user", content=SIMPLE_FINAL_INSTRUCTION)]
    assert shape(final_answer_messages(history)) == [
        ("system", "rules"),
        ("user", "Question: what happened?"),
        ("user", EVIDENCE),
        ("user", SIMPLE_FINAL_INSTRUCTION),
    ]


def test_trailing_assistant_text_still_gets_the_final_answer_request() -> None:
    history = [*TOOL_ROUNDS, ChatMessage(role="assistant", content="Thinking aloud.")]
    assert shape(final_answer_messages(history))[-2:] == [
        ("assistant", "Thinking aloud."),
        ("user", FINALIZE_REQUEST),
    ]


def test_a_history_without_tools_is_unchanged() -> None:
    assert shape(final_answer_messages([SYSTEM, QUESTION])) == shape([SYSTEM, QUESTION])
    assert shape(final_answer_messages([])) == [("user", FINALIZE_REQUEST)]


def test_an_evidence_block_inside_the_history_gets_no_request() -> None:
    """Only the trailing block is asked to be answered: an earlier block is followed by the
    model's own words and its next tool calls, as in the investigation."""
    history = [
        SYSTEM,
        QUESTION,
        call("search_incidents", "c1"),
        result("search_incidents", "c1", "{}"),
        ChatMessage(
            role="assistant",
            content="Now the frame.",
            tool_calls=(ToolCall(name="get_frame_details", arguments={"frame_id": "F1"}, call_id="c2"),),
        ),
        result("get_frame_details", "c2", "{}"),
    ]
    flat = final_answer_messages(history)
    assert [m.role for m in flat] == ["system", "user", "user", "assistant", "user", "user"]
    assert [m.content for m in flat].count(FINALIZE_REQUEST) == 1 and flat[-1].content == FINALIZE_REQUEST
    assert flat[2].content.startswith(EVIDENCE_HEADER) and flat[4].content.startswith(EVIDENCE_HEADER)


def test_the_callers_history_is_not_modified() -> None:
    before = [m.model_dump() for m in TOOL_ROUNDS]
    final_answer_messages(TOOL_ROUNDS)
    assert [m.model_dump() for m in TOOL_ROUNDS] == before
