# AI analyst hardening report

Date: 2026-12-10. Branch: `feature/milestone-3-evidence-chain`, on top of commit `f51e621`.
**Not committed and not deployed.**

This report covers the investigation agent (`src/aegis/application/analyst/`) and its API.
The API security, deployment and production gates are in
[PRODUCTION_READINESS_REPORT.md](PRODUCTION_READINESS_REPORT.md).

## Baseline (before any change)

| Check | Result |
|---|---|
| `pytest` (full suite) | 1218 passed, 13 skipped (all opt-in live tests), 306 s |
| `ruff check .` | clean |
| `mypy --strict src` | clean (119 files) |
| Working tree | clean at `f51e621` |

Observed problems from the previous live run against `AEGIS-DEMO-001`:

1. `search_incidents` failed with `mission_id: Extra inputs are not permitted`.
2. Evidence items showed only "Retrieved by a tool."
3. The answer reported `confidence: 0.95` while listing limitations, on simulated data.
4. A provider failure after evidence had been gathered lost the whole investigation.

## Architecture decision

The existing bounded tool-calling loop is kept: at most 4 rounds and 8 tool executions, typed
read-only tools, and AEGIS validates every citation. **LangGraph was not introduced.** Every
problem above was a defect in argument handling, evidence description, calibration or error
handling, and none needed a graph runtime. Resumption needs only the investigation's own state,
kept in a small in-process store (`recovery.py`).

## 1. Tool schemas (the `mission_id` error)

**Root cause.** Every tool's argument model forbids unknown fields (`extra="forbid"`, a
deliberate guard). The investigation is already fixed to one mission. Models nevertheless send
`mission_id` because the mission ID appears in the prompt, and the request was rejected with a
message that did not say what to do.

**Change** (`tools.py`):

- A `mission_id` equal to the investigation's mission is dropped before validation. Any other
  value is refused with: "this investigation is fixed to mission X; tools cannot read another
  mission. Omit mission_id (no tool takes it)." Mission isolation is unchanged.
- Other unknown arguments are reported as "X: not an argument of T", followed by "Accepted
  arguments: …", or by "T takes no arguments: send {}".
- Non-object arguments are refused.
- `search_telemetry` refuses an `around_time` with a UTC offset, and `around_time` combined
  with `start_time`/`end_time`. Both were previously ambiguous.
- The schema sent to providers now states `additionalProperties: false` and the numeric bounds
  (`minimum`, `maximum`, `maxItems`). Length limits are written into the description, which
  avoids a keyword some providers reject. The prompt notes that the mission is fixed and which
  tools take no arguments.
- A database outage inside a tool gives a generic message ("nothing was read") instead of
  failing the investigation. An unexpected exception is logged and reported generically. No
  internal detail reaches the model.

**Tests:** `tests/analyst/test_tool_hardening.py` (50), including the exact live failure:
`search_incidents {"mission_id": "AEGIS-DEMO-001", ...}` now succeeds, and another mission's ID
is refused.

## 2. Evidence and telemetry descriptions

**Root cause.** Some evidence IDs entered the answer without a stored description. Examples are
telemetry linked from `search_frames`, timeline references and the hit IDs of an incident. The
validator then fell back to "Retrieved by a tool."

**Change:**

- Every evidence kind is described from its stored record (`_describe_item`, `describe()`).
  - Telemetry summaries carry the recorded values: position at full stored precision,
    altitude, battery, speed and heading. They also list the fields that were **not recorded**,
    how the reading was matched to its frame (EXACT / APPROXIMATE with the time offset /
    MISSING, and a zone mismatch), the data origin (simulated), and a scope sentence:
    telemetry identifies no person or vehicle.
  - Rule hits and incidents carry their stored levels.
- `EvidenceRef` gained `origin` (`STORED_RECORD` or `AUTOMATED_ANALYSIS`) and `details`
  (structured values; absent values are never filled in).
- `AgentResponse.retrieved_evidence` lists what was retrieved (at most 40 items), not only what
  was cited.

**Tests:** `tests/analyst/test_evidence_quality.py` (20). No summary is "Retrieved by a tool."
for any evidence kind, missing fields are named, and precision is preserved.

## 3. Reliability, fallback and resumable state

**Before:** if every provider failed after tools had run, the API returned 503 and the gathered
evidence was lost.

**Change** (`agent.py`, `recovery.py`, `exceptions.py`, `errors.py`, `routers/analyst.py`):

- Each investigation has an `investigation_id`. Its state (messages, tool results, trace,
  model calls) is an `InvestigationState`.
- A temporary provider failure **before** any tool ran is re-raised as before: nothing was
  gathered.
- A temporary failure **after** tools ran raises `InvestigationInterruptedError`. It carries
  the partial answer (status `INTERRUPTED`, the evidence so far, `resumable`) and the
  provider's `Retry-After`. The state is kept in `PendingInvestigations`, which is thread-safe,
  limited to 30 minutes and 32 entries, bound to one mission, and single use.
- `POST /missions/{id}/analyst/investigations/{investigation_id}/resume` writes the final answer
  from the kept evidence **without re-running tools**. An unknown, expired, used or
  other-mission ID gives `404 INVESTIGATION_NOT_FOUND`.
- A final answer that fails validation twice returns the gathered evidence with status
  `NO_VALID_ANSWER` and `resumable: true`.
- The existing `FallbackChatModel` (Groq first, then Gemini on rate limits and outages) is
  unchanged. Each model request is now recorded in `model_calls` (stage, provider, model,
  duration), and the provider that wrote the final answer is in `final_answer_provider`.

**Tests:** `tests/analyst/test_resilience.py` (10) and `tests/analyst/test_analyst_api_hardening.py`
(4). They cover interruption at each stage, resume without new tool calls, single use, expiry,
mission binding, the provider switch, and the HTTP 503 details with `Retry-After`.

**Limit:** pending investigations are in process memory. A restart, a deploy or a Render Free
spin-down loses them, and resume then answers 404.

## 4. Confidence and severity

**Before:** `confidence` was the model's own number (0.95 on simulated data, with limitations).

**Change:** AEGIS calibrates `confidence`. The model's number is kept as `model_confidence`.
The result is the lowest applicable cap:

| Condition | Cap |
|---|---|
| no finding backed by retrieved evidence | 0.5 |
| simulated data | 0.7 |
| only telemetry behind the findings | 0.5 |
| investigation incomplete (interrupted, or no valid answer) | 0.6 |
| the model requested no evidence tool | 0.4 |
| each limitation the model states | `max(0.5, 0.9 − 0.05 × n)` |

`confidence_label` is LOW below 0.4, MODERATE below 0.75, otherwise HIGH. `confidence_basis`
lists every cap applied, in words.

Severity comes from stored records:

- A finding citing an incident takes the incident's stored level (`INCIDENT_LEVEL`).
- A finding citing rule hits takes the highest hit level (`RULE_HIT_LEVEL`).
- Only otherwise is the model's severity used, capped at MEDIUM for observations and INFO for
  telemetry (`MODEL_ASSESSMENT`).

`model_severity` keeps the model's own value, and a change is explained in `limitations`.
Recommendations are labelled `recommendations_scope` (advisory), and simulated data is stated.

**Changed test assertion (intentional):** `tests/analyst/test_agent.py` previously asserted
`r.confidence == 0.9`, the model's raw number on simulated demo data. It now asserts
`model_confidence == 0.9`, `confidence == 0.7`, label `MODERATE`, and a basis that mentions
simulated data. The old assertion encoded the behaviour this work was asked to fix; nothing was
weakened, and the new one checks more.

## 5. Structured output and contract

New `AgentResponse` fields, all with defaults (additive, so existing clients keep working):

- `investigation_id`, `conversation_id`, `status` and `resumable`;
- `simulated` and `recommendations_scope`;
- `model_confidence`, `confidence_label` and `confidence_basis`;
- `retrieved_evidence`, `model_calls`, `final_answer_provider` and `duration_ms`.

New `Finding` fields: `severity_basis`, `model_severity` and `incident_ids`. New `EvidenceRef`
fields: `origin` and `details`.

`Conversation.conversation_id` is generated, validated (`^[A-Za-z0-9_-]{1,64}$`), and kept
across turns. One existing field changed meaning: `confidence`, described above and documented
in [API.md](API.md#ai-analyst).

## 6. Observability

The agent logs structured events with `investigation_id`, `mission_id` and `conversation_id`:

- `analyst tool executed`: tool, argument **names only**, ok, count and duration;
- `analyst llm provider switched`;
- the interruption warning;
- `analyst answered`: status, rounds, tool calls, provider, duration and confidence.

The question text, argument values, keys and prompts are never logged. A test asserts this with
a Groq key, a Gemini key and a question containing a personal name.

## Verification

| Check | Result |
|---|---|
| New analyst tests | 50 + 20 + 10 + 4 = 84, all pass |
| Mutation check | 5 deliberate defects injected into the analyst code, each run against its test file: the `mission_id` scope check made always-refuse, `additionalProperties: false` removed from the provider schema, the simulated-data cap removed, the stored-record description of uncited IDs removed, and the interruption turned back into a plain re-raise. All 5 were caught, and every file was restored byte for byte. (Two more, on API security, are in the readiness report.) |
| `ruff check .` / `mypy --strict src` | clean (see the readiness report for the final run) |
| Live models | **not run.** Groq and Gemini were mocked in every test. The live checks are in [PRODUCTION_SMOKE_TEST.md](PRODUCTION_SMOKE_TEST.md) |

## Remaining risks

- **Model behaviour is not verified live.** In particular, it is not verified that Gemini
  accepts the tightened schemas (`additionalProperties`, bounds). The smoke test's Gemini step
  checks this.
- **Prompt injection** through frame descriptions can still influence the model's wording. It
  cannot widen the tools, reach other missions or get an unverified ID shown.
- Calibration caps are rules, not statistics. They prevent overconfidence; they do not make the
  number a probability.
- Pending investigations are process-local (see section 3).
