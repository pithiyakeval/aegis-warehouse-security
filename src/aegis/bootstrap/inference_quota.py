"""Cross-process admission in the private SQLite journal. No content or identities."""

from __future__ import annotations

import json
import math
import uuid
from collections.abc import Sequence
from typing import Any

from aegis.application.analyst.llm import ChatModel
from aegis.core.exceptions import ConfigurationError, LLMTemporarilyUnavailableError
from aegis.domain.llm import ChatMessage, ChatReply, ModelStatus
from aegis.infrastructure.database.sqlite.investigation_journal import Journal

LIMITS = ((60, 10, 8000), (86400, 100, 200000))


class SharedAdmission:
    """One local rolling ledger per deployment across API and worker processes."""

    def __init__(self, journal: Journal, model: ChatModel):
        if journal.session_only or journal.persistent_dir is None:
            raise ConfigurationError("Compact cloud admission needs the shared private journal.")
        self.db = journal
        self.model = model

    @property
    def name(self) -> str:
        return self.model.name

    def status(self) -> ModelStatus:
        return self.model.status()

    def reserve(self, tokens: int) -> str:
        if not 1 <= tokens <= LIMITS[0][2]:
            raise LLMTemporarilyUnavailableError(
                "Request exceeds the token envelope.", rate_limited=True, retry_after=86400
            )
        uid = uuid.uuid4().hex
        delay = 0.0
        with self.db.transaction() as db:
            now = self.db.clock()
            db.execute("""CREATE TABLE IF NOT EXISTS compact_admission(
                id TEXT PRIMARY KEY, ts REAL NOT NULL, tokens INTEGER NOT NULL, pause REAL NOT NULL)""")
            db.execute("DELETE FROM compact_admission WHERE ts<=? AND pause<=?", (now - 86400, now))
            rows = db.execute("SELECT ts,tokens,pause FROM compact_admission ORDER BY ts").fetchall()
            delay = max([0.0] + [r["pause"] - now for r in rows])
            for seconds, requests, limit in LIMITS:
                active = [r for r in rows if r["ts"] > now - seconds]
                used = sum(r["tokens"] for r in active)
                for index, row in enumerate(active):
                    if len(active) - index < requests and used + tokens <= limit:
                        break
                    delay = max(delay, row["ts"] + seconds - now)
                    used -= row["tokens"]
            if delay <= 0:
                db.execute("INSERT INTO compact_admission VALUES(?,?,?,0)", (uid, now, tokens))
        if delay > 0:
            raise LLMTemporarilyUnavailableError(
                "Shared inference allowance exhausted.", retry_after=math.ceil(delay), rate_limited=True
            )
        return uid

    def settle(self, uid: str, usage: int | None, delay: float = 0) -> None:
        with self.db.transaction() as db:
            now = self.db.clock()
            db.execute(
                """UPDATE compact_admission SET tokens=coalesce(?,tokens),
                        pause=max(pause,?),ts=max(ts,?) WHERE id=?""",
                (usage, now + delay, now, uid),
            )

    def chat(
        self,
        messages: Sequence[ChatMessage],
        tools: Sequence[dict[str, Any]] = (),
        response_format: dict[str, Any] | None = None,
        max_tokens: int | None = None,
    ) -> ChatReply:
        payload = json.dumps(
            [[m.model_dump(exclude_none=True) for m in messages], tools, response_format],
            ensure_ascii=False,
            separators=(",", ":"),
        )
        # Approximate tokenization with extra space for framing and hidden reasoning.
        envelope = math.ceil(len(payload.encode()) / 3) + 768 + (max_tokens or 1200)
        uid = self.reserve(envelope)
        try:
            reply = self.model.chat(messages, tools, response_format, max_tokens)
        except LLMTemporarilyUnavailableError as exc:
            self.settle(uid, None, max(exc.retry_after or 0, 61 if exc.rate_limited else 10))
            raise
        if reply.prompt_tokens is not None and reply.output_tokens is not None:
            self.settle(uid, max(1, reply.prompt_tokens + reply.output_tokens))
        return reply
