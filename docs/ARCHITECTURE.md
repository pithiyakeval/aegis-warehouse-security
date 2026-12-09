# AEGIS Architecture

AEGIS is a **modular monolith** organised by Clean Architecture layers. One
deployable Python package (`src/aegis`) contains the domain, the use cases, the
adapters, and the interfaces. Hard dependency rules keep these parts separable, so
an API, LLM providers, or PostgreSQL can be added without rewriting the core.

## Principles

1. **The domain decides; everything else serves it.** Security rules, visit and
   presence tracking, and incident correlation are deterministic and do not depend
   on any framework.
2. **Dependencies point inward.** Outer layers know inner layers, never the
   reverse. `tests/unit/test_architecture.py` enforces this.
3. **Ports at the edges.** The application declares what it needs
   (`ObservationRepository`, `ObservationReader`). Infrastructure provides it.
4. **Explicit wiring.** `bootstrap/container.py` is the only module that picks
   concrete adapters. There are no hidden singletons.
5. **Evidence first.** Every rule hit, incident, and notification references the
   stored frame IDs that caused it.
6. **Honest scope.** No module exists for a capability that is not implemented.

## Layers

```
                ┌──────────────────────────────────────────────┐
                │  interfaces/dashboard  (Streamlit)           │
                │  pages · components · state · services       │
                └───────────────┬───────────────▲──────────────┘
                                │ uses          │ built by
                ┌───────────────▼──────┐  ┌─────┴───────────────┐
                │  application         │  │  bootstrap          │
                │  ingestion · copilot │◄─┤  container (wiring) │
                │  incidents·analytics │  └─────┬───────────────┘
                │  ports (contracts)   │        │ chooses
                └───────────────┬──────┘  ┌─────▼───────────────────────┐
                                │ uses    │  infrastructure             │
                ┌───────────────▼──────┐  │  sqlite repository + schema │
                │  domain              │◄─┤  keyword reader             │
                │  observations        │  │  demo scenario (simulated)  │
                │  sightings · rules   │  └─────────────────────────────┘
                │  incidents · places  │
                └──────────────────────┘        core: config · logging · exceptions
                                                (usable by every layer)
```

### Dependency rules (enforced by tests)

| Layer | May import | Must not import |
|---|---|---|
| `domain` | stdlib, Pydantic, `core`, other `domain` modules | application, infrastructure, interfaces, bootstrap; Streamlit, FastAPI, sqlite3, SQLAlchemy, pandas, Altair, any LLM SDK, LangChain/LangGraph |
| `application` | domain, core | infrastructure, interfaces, bootstrap; the same frameworks as domain |
| `core` | stdlib | every other layer and framework |
| `infrastructure` | domain, core, its technology (sqlite3, ...) | application, interfaces, bootstrap, Streamlit/FastAPI |
| `interfaces` | application, domain, core, bootstrap, UI/HTTP frameworks (Streamlit, FastAPI) | infrastructure (go through `bootstrap`) |
| `bootstrap` | everything | — (nothing imports it except interfaces, scripts, and tests) |

Only `infrastructure` imports `sqlite3`, and a test checks that too. FastAPI is
imported only under `interfaces/api`; `domain`, `application` and `core` never import
it (also tested).

The two interfaces, the Streamlit dashboard and the REST API (`interfaces/api`),
are separate processes over the same application services. Each builds its mission
store with `bootstrap.build_video_intelligence(settings)`, so both read and write the
SQLite file named by `AEGIS_DATABASE_PATH`.

## Module responsibilities

| Module | Responsibility |
|---|---|
| `core/config.py` | `Settings.from_env()`: validated environment configuration (no file or secret loading) |
| `core/logging.py` | `configure_logging()`. Modules log via `logging.getLogger(__name__)` with `key=value` context |
| `core/exceptions.py` | `AegisError` hierarchy with operator-safe messages: configuration, observation/frame/telemetry validation, state transitions, duplicates and conflicts, concurrent updates, protected records, data integrity, schema version |
| `core/pagination.py` | `Page[T]` (items, total, limit, offset, `has_more`) and `check_page` (1–1000 per page) |
| `domain/observations.py` | `Observation` (input boundary), `Detection`, `ParsedObservation`, the `OBJECT_LABELS` vocabulary |
| `domain/locations.py` | `WarehouseLocation` and the four-location demo site |
| `domain/sightings.py` | `Sighting`, `entity_key`, and pure policies `decide_visit` / `decide_presence_start` |
| `domain/security_rules/` | `Level`, `RuleConfig`, `RuleHit` (`entities.py`), and the seven rules plus `evaluate()` (`engine.py`) |
| `domain/incidents/` | `Incident`, `Notification` (`entities.py`), and `IncidentManager` correlation (`correlation.py`); `records.py`: the persisted mission evidence chain (`AnalysedFrame`, `RuleHitRecord`, `MissionIncidentRecord`, `MissionSecurityAnalysis`) with derived IDs and a validator for the whole chain; since v2 also `IncidentNotificationRecord`, `HitBasisRecord` and `AnalysisHeader` |
| `domain/evidence.py` | Unified evidence model (ADR 0007): `EvidenceKind`/`EvidenceScope`, ID grammar and `candidate_refs` (every reading of an ID), reserved mission-ID suffixes (D10), `Provenance` (source, perception modality and method), `EvidenceEvent` with causal ordering, `EventQuery`, `AuditEntry` |
| `domain/security_rules/basis.py` | `rule_basis()`: the DETECTION / TELEMETRY / HISTORY facts each rule hit was evaluated on (raises rather than invent a basis) |
| `domain/values.py` | Shared value types: safe `Identifier`, bounded `Metadata`, `SiteTime` (naive site-local; aware values rejected) |
| `domain/video.py` | `VideoMission` lifecycle (CREATED → PROCESSING → COMPLETED/FAILED) with a `simulated` flag, `VideoFrame` with stable derived `frame_id`, `accept_frame` sequencing and `check_mission_end` policies, `MissionRecording` (a complete mission for import) |
| `domain/telemetry.py` | `TelemetryRecord` validation, `check_telemetry_belongs` (own mission and drone only), `correlate_telemetry` (EXACT / APPROXIMATE / MISSING, never guessed), `FrameTelemetryLink` (a stored result) |
| `application/ports.py` | `ObservationRepository`, `ObservationReader`, and the mission-store ports `MissionRepository`, `VideoFrameRepository`, `TelemetryRepository`, `CorrelationRepository`, `MissionAnalysisRepository`, and the read-only `EvidenceRepository` |
| `application/ingestion.py` | `SecurityPipeline` (process-observation use case), `validate_observation`, `FrameResult` |
| `application/copilot.py` | Deterministic question answering with evidence rows (not an LLM) |
| `application/incidents.py` | `get_incident`, `incident_evidence`, `rules_fired`, `priority_queue` |
| `application/analytics.py` | Frame severity, severity counts, zone metrics |
| `application/video.py` | `MissionIngestion`: create/start/complete/fail missions, ingest frames and telemetry, correlate, import a recording, remove simulated missions. Owns the replay/conflict policy |
| `application/video_queries.py` | `MissionQueries`: mission overview, frame lookup and search, telemetry by time, paginated mission timeline |
| `application/mission_analysis.py` | `MissionAnalysis`: runs a finished, correlated mission through the reader, rules and `IncidentManager` and stores the evidence chain, including notifications and rule-hit basis (analysis version 2); settings and evidence fingerprints; refuses re-analysis when the version, settings or evidence changed (ADR 0006, 0007) |
| `application/evidence.py` | `EvidenceService`: the one read path for stored evidence (mission summary, incidents, dossier with `allowed_ids` and fingerprint, read-only review, frame evidence, derived event timeline, resolver that never guesses). Used by the API and the AI analyst's tools; the dashboard is to use it too |
| `application/analyst/` | The AI analyst (the one language-model feature). `llm.py`: the `ChatModel` port. `tools.py`: `AnalystTools`, nine read-only typed tools over `EvidenceService` and `MissionQueries` with validated arguments, bounded results and evidence IDs. `agent.py`: `InvestigationAgent`, the bounded tool-calling loop (4 rounds, 8 tool calls) and citation validation. `schemas.py`: the answer, trace and conversation models. See [AI_AGENT_ARCHITECTURE.md](AI_AGENT_ARCHITECTURE.md) |
| `domain/llm.py` | Provider-neutral chat DTOs (`ChatMessage`, `ToolCall`, `ChatReply`, `ModelStatus`), shared by the port and the adapter |
| `infrastructure/llm/ollama.py` | `OllamaChatModel`: Ollama's native `/api/chat` with tool calling and JSON-schema output, over `urllib` (no SDK); availability probe; explicit `LLMUnavailableError` / `LLMResponseError` |
| `application/incident_review.py` | `IncidentReviewService`: human status, assignment and notes with an audit trail; refuses writes for a mission-incident ID (`<m>-I001`) that is not stored; session incident keys are unchanged |
| `infrastructure/database/sqlite/schema.py` | Versioned migrations (`PRAGMA user_version`; v1 event memory, v2 video intelligence, v3 incident review, v4 mission security analysis, v5 notifications, rule-hit basis and perception modality), each applied atomically after a verified backup of a file database |
| `infrastructure/database/sqlite/backup.py` | Pre-upgrade backup (D9): read-only copy under the migration lock with a time limit, verified by integrity check, version and per-table digests |
| `infrastructure/database/sqlite/evidence_repository.py` | `SQLiteEvidenceRepository`: evidence existence and lookups, incident/hit/basis/notification/audit reads, and the derived event timeline (one `UNION ALL` query) |
| `infrastructure/database/sqlite/analysis_repository.py` | `SQLiteMissionAnalysisRepository`: one `BEGIN IMMEDIATE` transaction per analysis; validated reads |
| `infrastructure/database/sqlite/observation_repository.py` | `SQLiteObservationRepository` (RLock-guarded connection, transactional writes) |
| `infrastructure/database/sqlite/database.py` | `SQLiteDatabase`: the shared mission-store connection (foreign keys on, explicit `BEGIN IMMEDIATE` transactions, RLock) |
| `infrastructure/database/sqlite/video_repositories.py` | SQLite mission, frame, telemetry and correlation repositories; rows are re-validated into domain models on every read |
| `infrastructure/perception/keyword_reader.py` | Text → detections reader (implements `ObservationReader`) |
| `infrastructure/simulation/demo_scenario.py` | The 11 scripted demo observations |
| `infrastructure/simulation/scripted_mission.py` | The scripted day as the simulated mission `AEGIS-SCRIPTED-DAY` (11 frames, 11 telemetry records) for parity with the session pipeline (D5) |
| `infrastructure/simulation/demo_mission.py` | The simulated mission `AEGIS-DEMO-001`: 24 frames and 45 telemetry records with deliberate gaps |
| `bootstrap/container.py` | `build_pipeline`, `build_demo_pipeline`, `demo_observations`, `build_video_intelligence` (→ `VideoIntelligence`: ingestion + queries over one connection, demo load/remove), `build_mission_analysis(store)`, `build_evidence_service(store)`, `build_incident_reviews` (with the stored-incident check), `VideoIntelligence.load_scripted_mission()`, `build_chat_model(settings)`, `build_analyst_tools(store)`, `build_analyst(store, model)` |
| `interfaces/dashboard/app.py` | Streamlit entry: page config, styles, state, sidebar, header, page dispatch |
| `interfaces/dashboard/state.py` | Session-state defaults and UI callbacks; `video_store()` opens the mission store (a file when `AEGIS_DATABASE_PATH` is set) |
| `interfaces/dashboard/context.py` | `DashboardContext`: the per-run snapshot pages render from |
| `interfaces/dashboard/services.py` | View models: application results → DataFrames (no business rules) |
| `interfaces/dashboard/components/` | Cards, charts, tables |
| `interfaces/dashboard/workspaces/` | One module per workspace, each exposing `render(ctx)`; twelve workspaces registered with `st.navigation` from `constants.NAVIGATION` (deliberately not named `pages/`, which Streamlit would auto-discover as blank pages) |
| `interfaces/dashboard/styles/` | `aegis.css` and `inject_styles()` |
| `interfaces/api/app.py` | `create_app(settings)`: FastAPI app, lifespan that opens ONE mission store per process (degraded 503 mode if it cannot), optional CORS, `X-Request-ID` middleware |
| `interfaces/api/dependencies.py` | Request-scoped providers for `Settings`, `MissionQueries`, `MissionIngestion`, `EvidenceService`, `MissionAnalysis` (no connections opened per request); `require_local_client` (D8) |
| `interfaces/api/errors.py` | `AegisError` → HTTP status and stable `code`; the `{"error": {code, message, details}}` envelope; no SQL, paths or traces in responses |
| `interfaces/api/routers/` | `health`, `missions`, `frames`, `telemetry`, `analysis` (the write router is mounted only on a loopback-bound API), `incidents`, `evidence`, `analyst` (mounted only on a loopback-bound API): translate HTTP into use-case calls, nothing more |
| `interfaces/api/schemas/` | Request/response models; `common.py` has pagination (`page`/`page_size` → limit/offset), time-range filters, ID patterns |
| `main.py` | `aegis-dashboard` and `aegis-api` console commands |

## What is deliberately *not* here yet

There is one language-model feature, the AI analyst (`application/analyst/`, an Ollama
adapter in `infrastructure/llm/`): a bounded, operator-triggered, read-only investigation
loop. There is no autonomous agent, multi-agent system, API authentication, or PostgreSQL
adapter. Mission incidents, notifications and rule-hit basis are stored (schema v5) and
served read-only by the API; the dashboard does not show them yet (D11). The scripted day
can be stored as the simulated mission `AEGIS-SCRIPTED-DAY`; the dashboard's replay of it is
still session-only. Each will be added by the milestone that
implements it, at the location reserved below. No empty placeholder modules exist
(a test checks this).

| Future capability | Where it goes | Depends on |
|---|---|---|
| Incident, notification, note, and audit persistence (Milestone 2) | port in `application/ports.py`, adapter in `infrastructure/database/sqlite/` | — |
| Human incident lifecycle (NEW → … → CLOSED) | `domain/incidents/lifecycle.py` | Milestone 2 |
| Further LLM providers | another `ChatModel` adapter in `infrastructure/llm/` (the port is `application/analyst/llm.py`) | — |
| API authentication and roles (the REST API exists but is unauthenticated) | `interfaces/api/` dependency + authorisation in application use cases | planned roles in SECURITY.md |
| PostgreSQL | `infrastructure/database/postgres/` implementing the same ports | Milestone 2 |

## Migration map (flat prototype → package)

| Before | After |
|---|---|
| `models.py` + `schema.py` | `domain/observations.py` |
| `keyword_reader.py` (vocabulary) | `domain/observations.py` (`OBJECT_LABELS`) |
| `keyword_reader.py` (reader) | `infrastructure/perception/keyword_reader.py` |
| `memory.py` (`Sighting`, `entity_key`, visit/presence rules) | `domain/sightings.py` |
| `memory.py` (SQL, schema, migration) | `infrastructure/database/sqlite/{observation_repository,schema}.py` |
| `memory.Memory` | `SQLiteObservationRepository` (now with an `RLock`) |
| `rules.py` | `domain/security_rules/{entities,engine}.py` |
| `incidents.py` | `domain/incidents/{entities,correlation}.py` |
| `pipeline.Brain` | `application/ingestion.SecurityPipeline` (dependencies injected) |
| `Brain()` default construction | `bootstrap.container.build_pipeline()` |
| `brain.memory` / `brain.rule_cfg` | `pipeline.observations` / `pipeline.rule_config` |
| `qa.py` | `application/copilot.py` |
| `scenario.py` | `infrastructure/simulation/demo_scenario.py` |
| `dashboard_app.py` evidence, severity, zone metrics | `application/{incidents,analytics}.py` |
| `dashboard_app.py` observation validation | `application/ingestion.validate_observation` |
| `dashboard_app.py` (UI) | `interfaces/dashboard/` (app, state, context, services, sidebar, components, pages, styles) |
| `requirements.txt` | `pyproject.toml` |
| `run_*.py` | `scripts/run_*.py` |
| `test_*.py` | `tests/{unit,integration,dashboard}/…` |

Session key `st.session_state["brain"]` is now `st.session_state["pipeline"]`.

See also [DATA_FLOW.md](DATA_FLOW.md), [SECURITY.md](SECURITY.md),
[AGENTS.md](AGENTS.md), and the decision records in
[architecture/decisions/](architecture/decisions/).
