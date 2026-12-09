# AI analyst: agent architecture

The AI analyst is AEGIS's one language-model feature. An operator picks a stored mission
and asks a question. A language model decides which evidence to retrieve. AEGIS runs those
retrievals with read-only tools and returns the results to the model. The model then writes
a structured answer, and AEGIS checks every evidence ID it cites before showing it.

It is a **single, bounded, operator-triggered tool-calling loop**. It is not an autonomous
agent and not a multi-agent system. It runs only when someone asks, changes no record, and
stops after a fixed budget.

## Components

```
 Operator (dashboard "AI analyst" workspace, or POST /api/v1/missions/{id}/analyst/questions)
        │ question (+ conversation for a follow-up)
        ▼
 InvestigationAgent  (application/analyst/agent.py)
   │  1. validates the question; runs get_mission_summary itself (round 0)
   │  2. re-verifies evidence IDs from earlier turns against the database
   │  3. loop, at most 4 rounds / 8 tool executions:
   │       ChatModel.chat(messages, tool specs) ──► model returns tool calls
   │       AnalystTools.execute(each call)     ──► results appended as tool messages
   │  4. final request with a JSON schema (AnswerDraft); one retry if unusable
   │  5. validation: citations, times, scrubbing, confidence
   ▼
 AgentResponse  (application/analyst/schemas.py) + Conversation

 ChatModel port (application/analyst/llm.py)  ◄── OllamaChatModel (infrastructure/llm/ollama.py)
 AnalystTools (application/analyst/tools.py)  ──► EvidenceService, MissionQueries ──► SQLite repositories
```

| Layer | Module | Role |
|---|---|---|
| domain | `domain/llm.py` | `ChatMessage`, `ToolCall`, `ChatReply`, `ModelStatus`: provider-neutral DTOs |
| application | `application/analyst/llm.py` | `ChatModel` protocol: `name`, `chat(messages, tools, response_format, max_tokens)`, `status()` |
| application | `application/analyst/tools.py` | `AnalystTools`: the nine tools, argument models, result shaping |
| application | `application/analyst/agent.py` | `InvestigationAgent`: prompts, loop, limits, validation |
| application | `application/analyst/schemas.py` | `AnswerDraft` (what the model must return), `AgentResponse`, `Finding`, `EvidenceRef`, `ToolExecution`, `Conversation` |
| infrastructure | `infrastructure/llm/ollama.py` | `OllamaChatModel`: `POST /api/chat` with `tools` and `format`, `/api/tags` + `/api/show` probe, error mapping. Standard library `urllib` only |
| infrastructure | `infrastructure/llm/groq.py` | `GroqChatModel`: Groq's OpenAI-compatible `POST /chat/completions` (GPT-OSS), tool-call IDs, reasoning round trip, `GET /models` probe, error mapping. Standard library `urllib` only |
| infrastructure | `infrastructure/llm/gemini.py` | `GeminiChatModel`: Gemini `generateContent` through the official `google-genai` SDK, native function declarations and responses, thought signatures, `models.get` probe, error mapping |
| infrastructure | `infrastructure/llm/router.py` | `FallbackChatModel`: Groq first, Gemini second, with cooldowns; same `ChatModel` port |
| infrastructure | `infrastructure/llm/transcript.py` | The plain-text evidence transcript both cloud adapters use for the structured final answer |
| bootstrap | `bootstrap/container.py` | `build_chat_model(settings)`, `build_analyst_tools(store)`, `build_analyst(store, model)` |
| interfaces | `interfaces/dashboard/workspaces/ai_analyst.py` | The workspace (mission, model status, questions, answers, tool trace) |
| interfaces | `interfaces/api/routers/analyst.py` | `GET /analyst/status`, `POST /missions/{id}/analyst/questions` (loopback only) |

The layer rules are enforced by `tests/unit/test_architecture.py`. The application layer
imports no LLM SDK, and infrastructure does not import application, which is why the DTOs
live in `domain/llm.py`. Ollama and Groq are called over HTTP with the standard library. Gemini uses
Google's official `google-genai` SDK, imported only by `infrastructure/llm/gemini.py`; the
architecture test forbids it (and every other LLM SDK) in the domain, application and core layers.

**Why not LangGraph.** LangGraph is not installed, and adding it would mean a new dependency
for a loop this small. The loop above is under 100 lines, bounded and fully tested, so a
framework would add little.

## The model

| Setting | Default | Notes |
|---|---|---|
| `AEGIS_LLM_PROVIDER` | `ollama` | `ollama`, `groq`, `gemini`, or `none` (disables the analyst; it reports NOT CONFIGURED) |
| `AEGIS_LLM_FALLBACK` | `gemini` | With `groq` or `gemini`: the other cloud provider used automatically; `none` = no fallback |
| `AEGIS_OLLAMA_BASE_URL` | `http://localhost:11434` | Any Ollama-compatible endpoint, e.g. `https://ollama.com` |
| `AEGIS_OLLAMA_MODEL` | `ministral-3:3b` | Must support native tool calling |
| `AEGIS_OLLAMA_API_KEY` | unset | Bearer token for a hosted endpoint; never logged |
| `GROQ_API_KEY` | unset | Groq API key (provider `groq`); never logged or shown |
| `AEGIS_GROQ_MODEL` | `openai/gpt-oss-20b` | A Groq model with tool calling |
| `AEGIS_GROQ_BASE_URL` | `https://api.groq.com/openai/v1` | Must be `https://` (plain `http://` only to localhost) |
| `GEMINI_API_KEY` | unset | Gemini API key; never logged or shown |
| `AEGIS_GEMINI_MODEL` | `gemini-3.8-flash` | A Gemini model with function calling |
| `AEGIS_LLM_TIMEOUT_SECONDS` | `90` | Per model request |
| `AEGIS_LLM_MAX_TOKENS` | `1200` | Upper bound; tool rounds use 256 |
| `AEGIS_LLM_TEMPERATURE` | `0.2` | |
| `AEGIS_LLM_CONTEXT_TOKENS` | `16384` | `num_ctx` sent to Ollama (not used by Groq) |

**Gemini.** `GeminiChatModel` uses Google's `google-genai` SDK (`models.generate_content`).

- **Native function calling.** The nine tools are sent as `FunctionDeclaration`s (their JSON
  schemas as `parameters_json_schema`), not described in the prompt. Each `functionCall` part
  becomes a `ToolCall` (name, arguments, `id`; an id is assigned if Gemini sends none). The
  results of one model turn's calls, parallel calls included, go back together in ONE user turn
  of `functionResponse` parts. They are in the order of the calls, each with the call's `id` and
  `name`, and every call is answered. Automatic function calling is off: AEGIS executes the tools.
- **Thought signatures.** Gemini 3 signs the first function call of each step and requires the
  signature back in that same part. It is kept on the `ToolCall` (base64, excluded from `repr`)
  and returned. A call Gemini did not make (Groq's, after a switch) carries Google's documented
  placeholder `skip_thought_signature_validator`.
- **Parameters.** System messages become `system_instruction`. Gemini 3 gets
  `thinking_level: low` and 512 tokens of headroom; it gets no `temperature`, which Gemini 3
  deprecated. Gemini 2.x models get `temperature`. The SDK's own retries are off
  (`attempts=1`), so a 429 is reported at once.
- **Final answer.** `response_mime_type: application/json` with `response_json_schema`, no
  tools, over the same evidence transcript as Groq.
- **Status.** `models.get` with the key. Function calling is reported as supported for the
  families Google documents it for (2.5, 3, 4), else as unverified.
- **Errors.** `401`/`403`, or `400` with `API_KEY_INVALID`, mean "check GEMINI_API_KEY". `404`
  means "check AEGIS_GEMINI_MODEL". `429` (rate limit or quota, with Google's `RetryInfo`
  delay), `5xx`, timeouts and connection failures are temporary. Other `400`s and replies the SDK
  cannot parse are bad responses (`502`).

**Automatic fallback (Groq → Gemini).** With `AEGIS_LLM_PROVIDER=groq` (and the default
`AEGIS_LLM_FALLBACK=gemini`), `build_chat_model` returns a `FallbackChatModel`:

- Each request goes to the first provider that has a key and is not cooling down.
- **Fallback triggers:** a rate limit, quota, outage or timeout (`LLMTemporarilyUnavailableError`:
  HTTP 429, Groq's 413 tokens-per-minute limit, 5xx, unreachable, too slow). The provider then
  cools down for its `Retry-After` (bounded to 5 s–15 min, 60 s when none is given), and the
  same request goes to Gemini.
- **Never a fallback:** a rejected or missing key, a missing model, malformed model output
  (`LLMResponseError`, including `LLMStructuredOutputError`) or an application bug.
- **No waiting:** in a chain, Groq does not sleep on `Retry-After`. If every provider is cooling
  or failing, the request fails at once with each provider's reason and the time to wait.
- **Mid-investigation switches are safe.** The agent owns the investigation: messages, completed
  tool results, evidence and the remaining tool budget. The router only decides who answers the
  next request, so no tool runs again. Each adapter converts the shared history to its own
  protocol and drops the other provider's metadata (Groq reasoning is never sent to Gemini).
- **Visible to the user.** The answer carries a notice in `AgentResponse.notices`, e.g. "Groq
  rate limit reached. Continuing investigation with Gemini.". It is shown once per switch.
- **Status** reports the active provider, with the other one under `fallback`.
- **Manual selection:** `AEGIS_LLM_PROVIDER=ollama`, `gemini` or `groq` with
  `AEGIS_LLM_FALLBACK=none`.

**Groq (GPT-OSS).** `GroqChatModel` speaks Groq's OpenAI-compatible chat completions API.
How it maps the agent's loop onto that protocol:

- **Tool-call IDs.** Each tool call keeps the `id` Groq gave it (`ToolCall.call_id`). The agent
  copies it onto the tool result (`ChatMessage.tool_call_id`), and the adapter sends the result
  back as `{"role": "tool", "tool_call_id": ..., "name": ..., "content": ...}`. Arguments
  arrive as a JSON string and are parsed; anything that is not a JSON object is rejected
  (`502`).
- **Reasoning.** GPT-OSS returns its reasoning in a separate `reasoning` field. It is stored on
  the assistant `ChatMessage` (excluded from its `repr`) and sent back with that message on
  later rounds. It never enters `AgentResponse`, the conversation, the API, the dashboard or
  the logs. Only the reasoning token count is logged.
- **Token limits.** GPT-OSS reasoning tokens count against `max_completion_tokens`. The adapter
  sends `reasoning_effort: "low"` and adds 512 tokens of headroom to the agent's limit, so a
  256-token tool round is not used up by reasoning alone.
- **Final answer.** Groq does not allow Structured Outputs and tool use in one request. The
  answer round is therefore sent with `response_format: json_schema` (`strict: false`: the
  answer schema has optional fields), without tools and without `tool_choice`. Its history is
  flattened first. Every tool call, with its arguments and complete result, becomes a
  plain-text evidence transcript in a user message, marked as data. No assistant
  `tool_calls`, `tool` messages or reasoning are sent, and the request always ends with a user
  message. Without this, GPT-OSS sometimes called another tool from the tool-call history.
  Groq rejected that with HTTP 400 "Tool choice is none, but model called a tool". The agent's
  own history is not changed, tool rounds still use the full protocol, and the answer goes
  through the same validation and citation checks.
- **Status.** `GET /models` with the key: no key means NOT CONFIGURED and nothing is sent; a
  rejected key means reachable but not ready; a model that is not listed or not active is
  reported as such. Groq documents tool calling for `openai/gpt-oss-*`; for other models tool
  support is reported as unverified.
- **Rate limits.** A `429` with `retry-after` of 10 s or less is retried once; otherwise the
  error is reported with the wait. Free-tier limits for `openai/gpt-oss-20b` are low (30
  requests/min, 8K tokens/min at the time of writing). One question re-sends the prompt and
  tool results each round, so questions asked in quick succession can hit the per-minute
  token limit.

**Model choice.** `ministral-3:3b` was tested first and works: a native tool-call round trip
succeeded (the model returned a structured `get_battery_level` call, the tool result was sent
back, and the model answered from it), and all four demonstration scenarios completed with
it. Ollama reports `completion, vision, tools` for it. The optional fallback `gemma3:4b` is
installed but Ollama reports no `tools` capability for it, so it cannot drive this agent; it
was not used.

**Availability is probed, never assumed.** `status()` asks `/api/tags` (is the model
installed?) and `/api/show` (does it declare `tools`?). A host that does not answer
`/api/show` yields "tool calling unverified" rather than a guess. The dashboard header, the
Live operations and System settings tiles, and `GET /api/v1/analyst/status` show this probed
state.

## Tools

All nine are read-only and run through `EvidenceService` and `MissionQueries`; none takes a
mission ID (the operator fixed it), and evidence of another mission is refused. Arguments are
Pydantic models with `extra="forbid"`; invalid arguments produce an error result the model
can read and correct, not an exception.

| Tool | Arguments | Returns |
|---|---|---|
| `search_frames` | `query` (≤80 chars), `location`, `start_time`, `end_time`, `limit` ≤10 | Frames whose TEXT matches. Phrase first, then per word ranked by matches; a category word (person, vehicle, animal, plural too) also searches its labels (vehicle → van, truck, car …) |
| `get_frame_details` | `frame_id` | The frame, correlated telemetry, detections, rule hits with basis, incidents, notifications |
| `get_mission_details` | — | Mission record, counts, correlation summary, analysis header, provenance |
| `search_telemetry` | `around_time` ± `window_seconds` (≤3600, default 60), or `start_time`/`end_time`, `limit` ≤10 | Telemetry records |
| `get_mission_timeline` | `kinds`, `start_time`, `end_time`, `limit` ≤25, `offset` | Derived events in causal order |
| `get_correlated_evidence` | `evidence_id` | Any evidence ID resolved to its stored record |
| `search_incidents` | `min_level`, `status`, `location`, `limit` ≤10 | Stored incidents, most severe first |
| `get_incident_details` | `incident_id` | The incident dossier (hits, basis, up to 10 frames, detections, telemetry, notifications, review) |
| `get_mission_summary` | — | Mission, analysis state and incidents in one call (the agent runs it first) |

Every result carries the evidence IDs it contains, their timestamps, short snippets used to
back citations, and limitations (simulated source, text-based perception, site-local time).
The JSON sent to the model is capped at 3,500 characters per result.

## Prompts

The system message is the analyst prompt specified for the assignment, verbatim (asserted
by a test), followed by operating rules (reply only with tool calls while investigating, copy
IDs exactly, say READY when done) and the final-answer format. The user message carries the
mission summary (already retrieved) and the question.

Small CPU-bound models re-read the whole prompt whenever it changes before the last user
message. The final request therefore repeats the same messages and tools, without a new user
message, and adds Ollama's `format` (the `AnswerDraft` JSON schema). Ollama then reuses its
cached prompt, which saves minutes on a CPU.

## Limits

| Limit | Value | When reached |
|---|---|---|
| Tool-calling rounds | 4 | The final answer is requested |
| Tool executions | 8 | Further calls get a "budget reached" tool result; noted in `limitations` |
| Results per search | 10 (timeline 25) | Enforced by the argument models |
| Question length | 1,000 characters | `422` / an error message |
| Follow-up memory | last 6 turns, 60 earlier IDs | Older turns drop out |
| Request time | `AEGIS_LLM_TIMEOUT_SECONDS` per model request | `LLM_UNAVAILABLE` with the reason |

If the model answers without calling any tool in round 1, it is nudged once to investigate.
If it still does not, the answer carries the note "The model did not request any evidence
tool".

## Validation of the answer

The model's JSON is validated against `AnswerDraft` (severity must be CRITICAL, HIGH,
MEDIUM, LOW or INFO; at most 6 findings). It gets one retry with the reason; after that
the response says no valid answer was produced, shows the tool trace, and has confidence 0.

Then AEGIS checks the content:

1. **Citations.** The allowed IDs are those returned by tools for this question plus
   earlier-turn IDs that still resolve to this mission. Other IDs are removed from the
   finding and listed in `removed_citations`. A finding with no valid ID is dropped.
2. **Text.** ID-shaped tokens in the answer, summary and explanations that are not allowed
   are replaced with "[unverified ID removed]".
3. **Times.** A finding's `occurred_at` must equal a retrieved timestamp. Otherwise it is
   replaced by the time of the first cited record, with a note.
4. **Facts vs interpretation.** `Finding.evidence` (kind, time, summary of each cited
   record), `incidents` and `tool_trace` come from the database. `answer`, `summary`,
   explanations and recommendations are model text, labelled as interpretation in the UI.
5. **Confidence** is the model's estimate × the share of its citations that were valid.
6. **Limitations** combine the stored provenance notes, AEGIS's notes (removed citations,
   budget, no investigation) and the model's own (prefixed "Model note:").

## Follow-up questions

`Conversation` keeps each turn's question, summary, findings and cited IDs. The next
question is sent after those turns, so the model can refer to "your most serious finding".
Earlier IDs are re-checked against the database each turn; a conversation sent back through
the API cannot add citations that do not resolve to this mission.

## Failure behaviour

| Situation | Result |
|---|---|
| `AEGIS_LLM_PROVIDER=none` | Status NOT CONFIGURED; asking is disabled (dashboard) or `503 LLM_UNAVAILABLE` (API) |
| Ollama not running | "not reachable … Is Ollama running?" (`503`) |
| Model not installed | "Pull it with `ollama pull <model>`" (`503`) |
| Request slower than the timeout | "did not answer within N s (AEGIS_LLM_TIMEOUT_SECONDS)" (`503`) |
| Wrong API key | "check AEGIS_OLLAMA_API_KEY" / "check GROQ_API_KEY" (`503`) |
| `GROQ_API_KEY` not set (provider `groq`) | Status NOT CONFIGURED; asking gives "GROQ_API_KEY is not set" (`503`) |
| Groq rate limit / outage (`429`, `5xx`) | "rate limit reached … Retry after N s" / "temporarily unavailable" (`503`) |
| Groq rejects the request (`400`, e.g. `tool_use_failed`) | `502 LLM_BAD_RESPONSE` (structured answer: `LLMStructuredOutputError`, same code) |
| Groq rate limited, Gemini configured | The same request continues on Gemini; the answer carries a notice |
| Both cloud providers unavailable | "No cloud language model is available. Groq: … Gemini: … Try again in about N s, or select a local model with AEGIS_LLM_PROVIDER=ollama." (`503`) |
| `GEMINI_API_KEY` wrong | "check GEMINI_API_KEY" (`503`); never triggers a fallback |
| Non-JSON or malformed reply | `502 LLM_BAD_RESPONSE` |
| Invalid answer twice | A "no valid answer" response with the tool trace, confidence 0 |

No failure produces generated text in place of a model answer.

## Performance (measured on the development laptop)

CPU only (no supported GPU), `ministral-3:3b` Q4_K_M: prompt processing about 36 tokens/s
uncached, generation about 5.5 tokens/s. One question makes 2–6 model requests (up to 4
tool rounds, the final answer, and one retry if that answer is unusable). The
measured end-to-end times are in [DEMO_SCENARIOS.md](DEMO_SCENARIOS.md). The default 90 s
per-request timeout is too short for the first request on this laptop, which reads the
whole prompt; use `AEGIS_LLM_TIMEOUT_SECONDS=300` there. A GPU or a hosted model is much
faster.

## Tests

| File | Covers |
|---|---|
| `tests/analyst/test_llm_provider.py` | Settings, provider selection, Ollama wire format, tool-call parsing, error mapping, status probe (fake `urlopen`, no network) |
| `tests/analyst/test_gemini_provider.py` | Gemini settings and factory, native declarations, single and parallel calls, response matching and order, thought signatures (own and placeholder), rounds, structured answer, usage, errors (401/403/404/429/5xx, timeout, malformed), status, the real agent on Gemini (fake SDK client) |
| `tests/analyst/test_llm_fallback.py` | Routing, no fallback on auth/config/bad output, cooldown and Retry-After bounds, no waiting, status, and the real agent switching from Groq to Gemini mid-investigation with no tool re-run and evidence/citation checks intact |
| `tests/analyst/test_groq_provider.py` | Groq settings and factory, wire format, tool-call IDs, reasoning round trip, multiple rounds, the real agent over a faked Groq, usage, errors (401/403/404/413/429/5xx, timeout, malformed), status (fake `urlopen`, no network, no Groq account) |
| `tests/analyst/test_tools.py` | All nine tools on the analysed demo mission, limits, invalid arguments, missing evidence, cross-mission refusal, no SQL in the analyst package |
| `tests/analyst/test_agent.py` | Loop, prompt, limits, nudge, structured answer, citation and time validation, retries, failures, follow-ups |
| `tests/analyst/test_scenarios.py` | The four demonstration scenarios with a scripted model that decides from the tool results it receives |
| `tests/analyst/test_analyst_api.py` | Endpoints, errors, localhost-only, absent on a public bind, no database writes |
| `tests/analyst/test_analyst_dashboard.py` | The workspace with a scripted model (AppTest) |
| `tests/analyst/test_ollama_live.py` | Opt-in smoke test against the real model (`AEGIS_LIVE_LLM_TESTS=1`) |

The scripted model replaces only the language model. The database, services and tools are real.
