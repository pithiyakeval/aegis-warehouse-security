# Milestone 3 plan: persistent evidence chain, then evidence-grounded incident explanation

Status: **Stage A implemented (2026-12-08); Stages B–F are proposals, not implemented.**
Stage A differs from section 4 in a few approved ways, recorded in
[ADR 0006](architecture/decisions/0006-mission-evidence-chain.md):
- a sixth table, `analysed_frames`;
- an evidence fingerprint next to the settings fingerprint;
- readiness checks;
- frames without a location are not evaluated (no placeholder location);
- battery typed `int | float | None`.

Written 2026-12-08 after inspecting the code,
schema (v3), tests and docs, and after running the pipeline. Baseline at the
time of writing: 523 tests passed, `ruff check .` clean, `mypy` and `mypy --strict src`
clean (89 files).

Every statement in section 1 was checked against code or by running it. Everything
in sections 3 onward is **proposed**.

---

## 1. Verified current state

### 1.1 Two evidence worlds that do not meet

AEGIS has two independent data paths. Nothing links them.

| | A. Observation pipeline (the scripted day, typed observations) | B. Mission store (missions, video frames, telemetry) |
|---|---|---|
| Input | `Observation` (text + altitude + battery) | `VideoMission`, `VideoFrame` (text description), `TelemetryRecord` |
| Stored in | `frames`, `detections` (schema v1) | `missions`, `video_frames`, `telemetry`, `frame_telemetry` (v2) |
| Where, in practice | **Always `:memory:`** for the dashboard (`build_demo_pipeline`), so it is rebuilt every session | `AEGIS_DATABASE_PATH` file, persistent and idempotent |
| Evidence IDs | `OBS-<int>` (SQLite autoincrement) | `<mission>-F<nnnnnn>`, `<mission>-T<nnnnnn>`, deterministic, CHECK-constrained |
| Detections | Stored (`detections`) | **Not stored**. Read from the description at query time (`FrameInsights`) |
| Rules evaluated | Yes (`evaluate` → `RuleHit`) | **No** |
| Rule hits | Python list (`SecurityPipeline.frames`), not persisted | — |
| Incidents | `IncidentManager` in memory, `id` = per-run counter (`INC-n`) | — |
| Human review | `incident_reviews` / `incident_notes` / `incident_audit` (v3, persistent, audit append-only by trigger), keyed by `incident_reference = "<key>@<opened_at>"` | — |

Run on the scripted day (verified):
- 11 observations become 9 raw rule hits, 5 incidents and 6 notifications.
- Every evidence frame of an incident carries a hit with that incident's key.
- `OBS` ids and `incident_reference`s are identical across two replays.

Mission store (verified through the API this milestone):
- `AEGIS-DEMO-001` has 24 frames and 45 telemetry records.
- Correlation gives 13 EXACT, 9 APPROXIMATE and 2 MISSING, with 1 location conflict.
- 7 of the 24 frame descriptions yield keyword detections.
- `tests/integration/video/test_demo_mission.py::test_documented_rule_outcomes_match_the_existing_engine`
  shows the existing engine **would** fire rules 3, 2, 2, 6, 6 on the demo mission's
  frames. That test does it by hand. There is no production path.

### 1.2 Missing relationships

| Relationship | Today |
|---|---|
| mission → observation / rule hit / incident | **None.** `frames` has no `mission_id`; incidents have no mission |
| video frame → detections | Recomputed from text on every query; not stored, not versioned |
| detection → rule hit | `RuleHit` records `frame_id` but not which detection triggered it |
| rule hit → storage | **Not persisted** (in memory only) |
| incident → storage | **Not persisted.** Only the human review row exists, keyed by a string with no foreign key |
| incident → telemetry | None. Rule 6 (battery) reads the battery in the `Observation`, not a `TelemetryRecord` |
| frame → telemetry | **Exists** (`frame_telemetry`, one result per frame, never guessed) |
| notification → storage | Not persisted |

### 1.3 Evidence integrity

Strong (verified):
- Rule hits carry the frame that triggered them, and incidents record exactly their
  evidence frames. `tests/integration/pipeline/test_incidents.py` covers both.
- Video-frame and telemetry IDs are deterministic. SQLite enforces their format,
  and replays are idempotent: identical data is a no-op, and different data is refused.
- Correlation never invents a position (`MISSING` instead).
- The review audit trail is append-only at the database level.
- The deterministic copilot builds its evidence IDs from the same rows it shows, so
  it cannot cite an ID it did not retrieve.

Weak (verified):
1. **`OBS-n` and `INC-n` are session-scoped.** They come from an in-memory database
   and a per-run counter, so they are meaningless after the session ends. An LLM
   explanation citing them could not be stored and re-checked later.
2. **No persisted incident.** There is nothing stable to attach an explanation, its
   citations or its provenance to.
3. **No validation layer for citations.** Today none is needed, because citations are
   derived. Free-text model output will need one.
4. **Two ID namespaces** (`OBS-n` vs `<mission>-Fnnnnnn`) with no mapping.
5. **No evidence fingerprint.** It cannot be detected that evidence changed after
   an explanation was produced.

### 1.4 Mission-level context retrieval

Works today, through `MissionQueries` and verified through the API:
- the mission summary with counts and correlation quality;
- frames filtered by time, location and text;
- one frame with its telemetry match;
- telemetry by time;
- the paginated timeline.

Missing: anything about **security meaning** per mission (detections, hits,
incidents), because those exist only in world A.

### 1.5 Inputs and guards that already exist

- Frame descriptions are documented as untrusted (`domain/video.py`), limited to 2,000
  characters, and HTML-escaped in the dashboard.
- `tests/unit/test_architecture.py` forbids `anthropic`, `openai`, `ollama`, `langchain`,
  `langgraph` in domain/application/core, and `sqlite3` outside infrastructure.
- No LLM code or AI dependency exists. ADR 0004 already decides: an `LLMProvider` port,
  adapters in `infrastructure/llm/`, the first use case is evidence-grounded incident
  explanation, and no LangGraph until Milestone 4.
- Local environment: Ollama is running on `127.0.0.1:11434` with `ministral-3:3b` and
  `gemma3:4b`. No cloud API keys are configured.

### 1.6 Documentation found to be out of date (not changed by this plan)

- `docs/DATA_FLOW.md` says reviewer notes live in `st.session_state["aegis_review"]`;
  they are persisted in schema v3.
- `docs/ARCHITECTURE.md` ("What is deliberately not here yet") says there is no Audit
  repository; `incident_audit` exists.

---

## 2. Recommendation in one paragraph

Do **not** start with the LLM. First make the evidence chain persistent and stable
for missions:
- run stored mission frames through the existing reader, rules and incident correlation;
- store detections, rule hits and incidents with deterministic IDs that join to
  `video_frames`;
- build a deterministic `IncidentContext` and a deterministic explanation.

Only then add the LLM as an optional explainer over that context. Its output is a
Pydantic model, every claim cites IDs from the context, a mechanical validator checks
those citations, and the deterministic explanation is the fallback. The LLM gets no
write path to incidents, severity or review status. The "tool registry" starts as a
typed, read-only wrapper over existing queries, with no agent loop. LangGraph stays
out, as ADR 0004 already decides.

---

## 3. Proposed evidence ID scheme

| Evidence | ID format (proposed) | Example | Source |
|---|---|---|---|
| Video frame | `<mission>-F<6–9 digits>` | `AEGIS-DEMO-001-F012811` | exists |
| Telemetry | `<mission>-T<6 digits>` | `AEGIS-DEMO-001-T000015` | exists |
| Rule hit | `<frame_id>-H<2 digits>` (order within the frame, as the engine emits) | `AEGIS-DEMO-001-F012811-H01` | new |
| Mission incident | `<mission>-I<3 digits>` (opening order) | `AEGIS-DEMO-001-I001` | new |
| Session observation | `OBS-<n>`, **session-scoped**, never persisted in AI output | `OBS-6` | exists |

All persisted IDs match one strict regular expression each, so a validator can parse
a citation and reject anything malformed before any lookup. IDs are derived from
data, never from the model.

---

## 4. Implementation sequence

Each stage is a separate reviewable change that leaves the full suite, Ruff and
`mypy --strict src` green.

### Stage A: Mission security analysis (deterministic, persisted)

**Goal.** Stored mission frames go through the existing reader, rules and
`IncidentManager`. Detections, rule hits and incidents are persisted with the IDs above.

Design:
- **Use case** `MissionAnalysis.analyse(mission_id)` in `application/mission_analysis.py`.
  It reuses:
  - `read_camera_text` (via the `TextDetector` port);
  - `domain.security_rules.engine.evaluate`;
  - `IncidentManager`.

  For visit and dwell tracking it uses a **scratch in-memory** `ObservationRepository`.
  That is the same technique the existing test uses: it avoids duplicating the
  sightings logic and never writes into the legacy `frames` table.
- **Idempotent.** Analysing the same mission with the same rule configuration and
  reader writes nothing new. A `config_fingerprint` (a hash of `RuleConfig`, the reader
  name and the code's analysis version) is stored. Re-analysis with a *different*
  fingerprint is **refused** in this milestone (`ConflictingRecordError`) rather than
  silently replacing incidents that may have human reviews. Versioned re-analysis is
  deferred.
- **Additive schema v4** (no table or column changed or dropped):
  - `mission_analyses` (mission_id PK→missions, config_fingerprint, reader, analysed_at, frame/hit/incident counts)
  - `frame_detections` (frame_id→video_frames, ordinal, object_type, label, colour, activity, unidentified; PK (frame_id, ordinal))
  - `rule_hits` (hit_id PK, frame_id→video_frames, rule_id, rule_name, level, title, reason, recommendation, incident_key, location, timestamp)
  - `mission_incidents` (incident_id PK, mission_id→missions, incident_key, location, level, title, reason, recommendation, opened_at, last_seen, closed_at, auto_status, rule_ids)
  - `incident_evidence` (incident_id→mission_incidents, hit_id→rule_hits, ordinal; PK (incident_id, hit_id))

  CHECK constraints on ID formats and enumerations, as in v2.
- **Human review.** Mission incidents get `incident_reference = incident_id`, so the
  existing v3 review service works unchanged.
- **Frames without telemetry or location.** `ParsedObservation` requires
  `battery_pct` and `altitude_m`, and `Observation.drone_location` is required. Two of
  the demo frames have no telemetry. **Decision needed (D2):**
  - *Recommended:* make `battery_pct` / `altitude_m` optional on `ParsedObservation`,
    and have rule 6 skip `None`. This is additive; existing callers are unchanged.
  - *Alternative:* skip rule evaluation for such frames and record them as
    `NOT_EVALUATED` in the analysis report.

  Either way, the analysis report lists every frame evaluated with reduced context. A
  frame with no `location_id` is evaluated with location `"unreported"` and listed as
  such. Telemetry location is **not** substituted, because that would be inference.

Acceptance criteria:
- `AEGIS-DEMO-001` analysis yields exactly rules 3, 2, 2, 6, 6 at 00:37:07, 00:47:00,
  00:47:30, 00:53:00 and 00:54:00. That matches the existing engine test, and an
  integration test asserts it.
- The incidents, their evidence hits and their levels equal what `IncidentManager`
  produces for the same frames.
- A second analysis writes nothing; a different fingerprint is refused, and nothing
  is changed.
- Every `incident_evidence.hit_id` joins to `rule_hits`, which joins to `video_frames`
  (FK enforced).
- Migration v3 → v4 on a copy of a populated v3 database keeps every existing row; a
  failure rolls back to v3.
- Nothing in the analysis writes to `frames`, `detections` or the review tables.

### Stage B: Incident context (deterministic)

`application/incident_context.py`:

```python
@dataclass(frozen=True)
class IncidentContext:
    incident: MissionIncidentRecord          # level/status as recorded, never recomputed
    hits: tuple[RuleHitRecord, ...]
    frames: tuple[FrameView, ...]            # each with its stored telemetry match
    mission: MissionSummary
    review: IncidentReview                   # read-only
    allowed_ids: frozenset[str]              # every citable ID in this context
    fingerprint: str                         # sha256 of the canonical JSON of the above
```

- Bounded: at most 50 evidence frames, ordered by time. If an incident has more, the
  context says so (`truncated=True`) instead of silently dropping them.

Acceptance criteria:
- The context for `AEGIS-DEMO-001-I001` contains exactly its evidence hits, their
  frames and the frames' telemetry links.
- `allowed_ids` equals the union of the IDs shown.
- The fingerprint changes if and only if the evidence changes.

### Stage C: Deterministic explanation (the fallback, shipped first)

- `domain/explanations.py` holds the output contract.
- `application/explanation.py` holds the explainer and the validator.

```python
EvidenceId = Annotated[str, StringConstraints(pattern=EVIDENCE_ID_PATTERN)]

class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    text: Annotated[str, StringConstraints(min_length=1, max_length=400)]
    evidence_ids: Annotated[list[EvidenceId], Field(min_length=1, max_length=10)]

class IncidentExplanation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    incident_id: str
    summary: Annotated[list[Claim], Field(min_length=1, max_length=3)]
    observations: Annotated[list[Claim], Field(max_length=10)]   # what was seen, when, where
    rule_basis: Annotated[list[Claim], Field(min_length=1, max_length=6)]   # why it was flagged
    uncertainties: Annotated[list[Claim], Field(max_length=6)]   # MISSING telemetry, conflicts, text-only perception
```

The contract has **no severity, status, assignee or action field**. The recommended
action shown to operators stays the rule's own deterministic `recommendation`, shown
next to the explanation, never generated.

The deterministic explainer fills this contract from the `IncidentContext` with
templates. It is always available, and it is what operators get when no LLM is
configured.

**Citation validator** (`validate_explanation(expl, ctx) -> list[ValidationIssue]`):
1. Every claim cites at least one ID, and every ID is in `ctx.allowed_ids`.
2. `rule_basis` claims cite at least one rule-hit ID (`-Hnn`).
3. Any clock time (`HH:MM` / `HH:MM:SS`) in a claim equals the timestamp of a cited frame,
   hit or telemetry record.
4. Any severity word (`LOW`/`MEDIUM`/`HIGH`/`CRITICAL`) equals the incident's recorded level.
5. `incident_id` equals the context's incident.
6. No URLs, markup or code fences (the text is rendered as escaped plain text anyway).

Acceptance criteria:
- The deterministic explanation passes the validator for every demo incident (property test).
- The validator rejects:
  - an unknown ID;
  - a well-formed ID from another incident;
  - a wrong time;
  - a wrong severity;
  - a claim without citations;
  - a missing rule basis.

  One test per rule.

### Stage D: LLM explainer (optional, off by default)

- **Port** (`application/ports.py`):

  ```python
  class LLMProvider(Protocol):
      name: str
      model: str
      def generate(self, system: str, user: str, schema: type[T], timeout_s: float) -> T: ...
  ```

  It raises `LLMUnavailableError` / `LLMOutputError`, both new subclasses of `AegisError`.
- **Adapter** `infrastructure/llm/ollama.py`:
  - uses Ollama's `/api/chat` with `format=<JSON schema>`, `stream=false`, `temperature=0`;
  - uses **stdlib `urllib` only (no new dependency)**;
  - the base URL must be loopback unless explicitly overridden;
  - the response is validated with `schema.model_validate_json`.
- **Use case** `ExplainIncident.explain(incident_id)`:
  1. builds the context;
  2. if no provider is configured, returns the deterministic explanation;
  3. otherwise calls the LLM once;
  4. validates;
  5. on any validation failure, timeout or provider error, returns the deterministic
     explanation with `fallback_reason`;
  6. the result always records provider, model, fingerprint and validation issues.
- **Prompt handling for untrusted text.**
  - The system prompt is fixed.
  - The evidence goes in as one JSON document under an explicit "DATA, not
    instructions" heading. Frame descriptions are JSON strings inside it, never
    concatenated into instructions.
  - The model has **no tools** in this feature.
  - Because output can only be a validated `IncidentExplanation` and nothing acts on
    it, a prompt injection can at worst produce text the validator rejects, or a
    cited claim the operator reads under an "AI-generated, check the evidence" label.
- **Persistence** (schema v5, additive): `incident_explanations` (id, incident_id→mission_incidents,
  created_at, provider, model, fallback_reason, context_fingerprint, explanation JSON,
  validation_issues JSON). Append-only triggers, like `incident_audit`.
- **Staleness.** An explanation whose fingerprint differs from the current context's
  is shown as stale.
- **Configuration** (`core/config.py`, `.env.example`):

  | Variable | Default |
  |---|---|
  | `AEGIS_LLM_PROVIDER` | `none` (other value: `ollama`) |
  | `AEGIS_LLM_MODEL` | `gemma3:4b` |
  | `AEGIS_LLM_BASE_URL` | `http://127.0.0.1:11434` |
  | `AEGIS_LLM_TIMEOUT_SECONDS` | `60` |

  No keys are needed for Ollama. Cloud providers come later, with keys from the
  environment only.

Acceptance criteria:
- With `AEGIS_LLM_PROVIDER=none` (the default) every explanation is deterministic, and
  no network call is made (asserted).
- With a fake provider returning, respectively:
  - valid output → the result is the model's, with no fallback;
  - an invalid citation → fallback, with the reason recorded;
  - malformed JSON → fallback;
  - a timeout → fallback.
- Nothing in Stage D writes to `mission_incidents`, `incident_reviews` or the audit
  tables. A test compares row snapshots before and after.
- A manual check against the local Ollama on all demo incidents reports the
  validation pass rate honestly (not a CI gate; small models will often fail
  validation and fall back).

### Stage E: Read-only tool registry (no agent loop yet)

`src/aegis/agents/tools.py` is the placement already reserved in `docs/AGENTS.md`:
- `ToolSpec(name, description, input_model, output_model, handler, read_only=True)`.
- The registry **refuses** any spec with `read_only=False`; no write tool exists.
- Inputs are Pydantic with `extra="forbid"`, bounded limits (≤ 50 rows) and validated IDs.
- Outputs carry the evidence IDs they contain.
- Handlers call application queries only (an architecture test enforces this).
- Every call is recorded (`ToolCall`: tool, arguments, duration, result IDs, error).

| Tool | Calls |
|---|---|
| `get_mission_summary(mission_id)` | `MissionQueries.get_mission` |
| `search_frames(mission_id, start?, end?, location?, text?, limit)` | `MissionQueries.search_frames` |
| `get_frame(frame_id)` | `MissionQueries.get_frame` |
| `get_telemetry(mission_id, start?, end?, limit)` | `MissionQueries.telemetry` |
| `list_incidents(mission_id, min_level?, limit)` | Stage A query |
| `get_incident_context(incident_id)` | Stage B |
| `get_review_status(incident_id)` | `IncidentReviewService.review_of` (read-only) |

These tools are usable by the deterministic copilot and the API. They do not depend on
any LLM.

### Stage F (future, not this milestone): bounded investigation workflow

A plain typed state machine in `agents/workflows/investigate.py`:
- a fixed step budget (for example at most 6 tool calls);
- tools only from the read-only registry;
- every intermediate result is typed;
- the final output is an `IncidentExplanation` that must pass the same validator;
- any *proposal* (for example "mark as false alarm") becomes a pending item that a
  human approves through the existing review service, with the human as the actor.

Re-evaluate LangGraph only when one of these is needed (as ADR 0004 says):
- durable checkpoints;
- resumable human-approval pauses;
- branching across several workflows.

### Interfaces (after Stage C, small and separate)

- **API (read-only):**
  - `GET /missions/{id}/incidents`
  - `GET /incidents/{incident_id}`
  - `GET /incidents/{incident_id}/evidence`
- **API (stage D):** `POST /incidents/{incident_id}/explanations`. It creates an
  explanation record and changes nothing else.
- **CLI:** `scripts/analyse_mission.py --mission ID`, idempotent.
- **Dashboard:** an explanation panel in Incident center. That code is owned by the
  dashboard work, so coordinate. Claims show their citations as links to the evidence,
  and every explanation carries a "deterministic" or "AI-generated (model, time)" label.

---

## 5. Files

### Create

| File | Stage |
|---|---|
| `src/aegis/domain/incidents/records.py`: `RuleHitRecord`, `MissionIncidentRecord`, ID derivation and patterns | A |
| `src/aegis/application/mission_analysis.py` | A |
| `src/aegis/infrastructure/database/sqlite/analysis_repository.py` | A |
| `src/aegis/application/incident_context.py` | B |
| `src/aegis/domain/explanations.py`: `Claim`, `IncidentExplanation`, `EVIDENCE_ID_PATTERN` | C |
| `src/aegis/application/explanation.py`: deterministic explainer, validator, `ExplainIncident` | C, D |
| `src/aegis/infrastructure/llm/__init__.py`, `src/aegis/infrastructure/llm/ollama.py` | D |
| `src/aegis/infrastructure/database/sqlite/explanation_repository.py` | D |
| `src/aegis/agents/__init__.py`, `src/aegis/agents/tools.py` | E |
| `scripts/analyse_mission.py` | A |
| `docs/architecture/decisions/0006-mission-evidence-chain.md` (ID scheme, idempotency, refusal of re-analysis) | A |
| Tests listed in section 6 | all |

### Modify (additive only)

| File | Change | Stage |
|---|---|---|
| `infrastructure/database/sqlite/schema.py` | append migrations v4 (analysis) and v5 (explanations) | A, D |
| `application/ports.py` | `MissionAnalysisRepository`, `ExplanationRepository`, `LLMProvider` | A, D |
| `domain/observations.py` | optional battery/altitude on `ParsedObservation` (only if D2 = recommended) | A |
| `domain/security_rules/engine.py` | rule 6 ignores `None` battery (same condition as above) | A |
| `core/exceptions.py` | `LLMUnavailableError`, `LLMOutputError` | D |
| `core/config.py`, `.env.example` | `AEGIS_LLM_*` settings | D |
| `bootstrap/container.py` | wiring (coordinate; the end of the file is shared) | A–E |
| `tests/unit/test_architecture.py` | `agents` layer rules; `infrastructure/llm` stdlib-only | D, E |
| `tests/integration/database/test_migrations.py` | v3→v4→v5 upgrade with data preserved; `LATEST_VERSION` | A, D |
| `docs/ARCHITECTURE.md`, `docs/DATA_FLOW.md`, `docs/AGENTS.md`, `docs/SECURITY.md`, `docs/API.md` | describe what shipped; fix the stale statements in §1.6 | each |

Not touched:
- the legacy observation pipeline (`frames`, `detections`, `SecurityPipeline`);
- `IncidentManager` logic;
- the review lifecycle;
- existing API endpoints;
- the dashboard (except the explanation panel, by agreement).

---

## 6. Test plan

| Test file | Covers |
|---|---|
| `tests/unit/domain/test_incident_records.py` | ID derivation and patterns; records reject malformed IDs and levels |
| `tests/integration/database/test_analysis_repository.py` | write/read round trip; FKs enforced; duplicates refused; one transaction per analysis |
| `tests/integration/database/test_migrations.py` (extend) | populated v3 file → v4/v5 keeps every row; a failed migration rolls back; newer versions refused |
| `tests/integration/video/test_mission_analysis.py` | demo mission → rules 3, 2, 2, 6, 6; incidents equal `IncidentManager`'s; idempotent; fingerprint conflict refused; frames without telemetry or location reported; no writes to legacy tables |
| `tests/unit/application/test_incident_context.py` | exact evidence set; `allowed_ids`; fingerprint stability; truncation flag |
| `tests/unit/application/test_citation_validator.py` | one test per validation rule, plus the deterministic explanation passing for all demo incidents |
| `tests/unit/application/test_explain_incident.py` | fake-provider scenarios (valid, bad citation, malformed, timeout, unavailable); default `none` makes no call; no incident/review rows change |
| `tests/unit/application/test_prompt_construction.py` | descriptions appear only inside the JSON data block; an injection string in a description stays data; the system prompt is constant |
| `tests/integration/llm/test_ollama_adapter.py` | marker `llm`, skipped unless `AEGIS_LLM_TESTS=1`; real local model; schema-valid response or a typed error |
| `tests/unit/agents/test_tools.py` | registry refuses non-read-only specs; inputs bounded and validated; outputs carry IDs; handlers do not touch infrastructure |
| `tests/api/...` (Stage C+) | incident endpoints; explanation endpoint never changes the incident; error envelope |

The fake LLM provider in tests is a test double **of the port**, not of the
application logic. The validator, fallback and persistence all run for real.

---

## 7. Risks

| Risk | Mitigation |
|---|---|
| Small local models (3–4B) are weak at structured output and faithful citation | Schema-constrained decoding; temperature 0; strict validator; deterministic fallback; measure and report the pass rate honestly; never present a fallback as AI output |
| A valid citation does not prove the claim is supported | Validator checks time and severity consistency; the UI shows cited evidence next to each claim and labels AI text; the explanation has no authority |
| Prompt injection through frame descriptions | Data-only JSON block; no tools; output schema without action fields; validation; escaped rendering |
| Incident IDs depend on rule configuration | Store the fingerprint; refuse re-analysis with a different configuration until versioned analysis is designed |
| Two incident worlds stay confusing (session `INC-n` vs persisted `<mission>-Innn`) | Label session incidents as session-scoped in the UI. Later, convert the scripted day into a simulated mission so world A can retire |
| CPU inference latency (seconds to tens of seconds) | Timeout; explanation on request only, never in the ingestion path; fallback is immediate |
| Concurrent work in the same files | `schema.py` version numbers, `container.py` tail and dashboard workspaces are shared. Agree ownership before Stage A |

---

## 8. Decisions needed before implementation

| # | Decision | Recommendation |
|---|---|---|
| D1 | Order: persist the mission evidence chain (Stage A) before any LLM work, or prototype the explanation on session incidents first | **Stage A first.** Explanations citing session-scoped `OBS-n` cannot be stored or re-verified |
| D2 | Frames without telemetry: optional battery/altitude on `ParsedObservation`, or `NOT_EVALUATED` | **Optional fields** (additive; rule 6 skips `None`) |
| D3 | First LLM provider | **Ollama via stdlib HTTP**, model `gemma3:4b`, off by default; no new dependency |
| D4 | Persist explanations | **Yes**, append-only, with context fingerprint and provenance |
| D5 | Re-analysis with a changed rule configuration | **Refuse** in this milestone; design versioned analysis later |
