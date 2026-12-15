# AEGIS Next.js migration — Phase 0: architecture and API discovery

Status: discovery complete (2026-12-15), taken from the code in this repository, not from earlier documents. The Next.js frontend is approved as the permanent frontend. The migration is incremental, Streamlit stays in service, and FastAPI stays the authority.

The endpoint and schema inventory below was generated from `create_app().openapi()` on a local, unauthenticated, loopback app with a scratch SQLite file. Production was not contacted.

## 1. Architecture as it is

```
                    Streamlit Community Cloud               Render (free, Singapore)
┌──────────────────────────────────────────┐      ┌─────────────────────────────────────┐
│ Streamlit dashboard (no login)           │      │ FastAPI  aegis-api   /api/v1/*      │
│ src/aegis/interfaces/dashboard           │      │ src/aegis/interfaces/api            │
│ calls application services IN-PROCESS   │      │ API keys: operator + optional read  │
└───────────────┬──────────────────────────┘      └───────────────┬─────────────────────┘
                │ bootstrap/container.py (same wiring in both)    │
        ┌───────▼──────────────────────────────────────────────────▼──────┐
        │ application/  MissionIngestion · MissionQueries · EvidenceService │
        │               MissionAnalysis · IncidentReviewService · analyst/  │
        │ domain/       missions, frames, rules, incidents, review rules    │
        │ infrastructure/ database (sqlite | turso) · llm (ollama, groq,    │
        │               gemini, router) · perception (text keyword reader)  │
        └───────────────────────────────┬──────────────────────────────────┘
                                        │
                          Turso/libSQL (production) · SQLite (local)
```

- **The two clients do not share a path.** The dashboard does not call the API: it runs the application services in its own process against the same database. The Next.js frontend will be the first real client of the API.
- **Layering.** Layering is enforced by tests (architecture tests keep infrastructure out of `application/`). The API holds no business rules; routers map services to Pydantic schemas (`interfaces/api/schemas`).
- **Errors.** Errors have one shape, `{"error": {"code", "message", "details"}}`, with stable codes. Every response carries `X-Request-ID`.
- **Pagination.** Pagination has one shape: `page` (from 1), `page_size` (1–100, default 20), and `{items, pagination:{page, page_size, total_items, total_pages}}`.
- **Timestamps.** Event times are site-local ISO 8601 without an offset (e.g. `2026-12-08T00:30:00`). System times (`correlated_at`, `analysed_at`, review times) are UTC.

## 2. Endpoint inventory (26 operations, prefix `/api/v1`)

| Method | Path | Query | Body → response | Access |
|---|---|---|---|---|
| GET | `/health` | | → `HealthResponse` (200/503) | public |
| GET | `/health/live` | | → `LivenessResponse` | public |
| GET | `/missions` | page, page_size | → `MissionPage` | read |
| POST | `/missions` | | `MissionCreate` → `MissionDetail` (201/409) | operator |
| GET | `/missions/{mission_id}` | | → `MissionDetail` | read |
| POST | `/missions/{id}/start` · `/complete` · `/fail` | | `MissionStart` · `MissionComplete` · `MissionFail` → `MissionDetail` (409 on a bad transition) | operator |
| GET | `/missions/{id}/frames` | location, search, start_time, end_time, page, page_size | → `FramePage` | read |
| GET | `/missions/{id}/frames/search` | q, location, start_time, end_time, page, page_size | → `FramePage` | read |
| GET | `/frames/{frame_id}` | | → `FrameResponse` | read |
| GET | `/missions/{id}/telemetry` | start_time, end_time, page, page_size | → `TelemetryPage` | read |
| GET | `/missions/{id}/timeline` | page, page_size | → `TimelineResponse` | read |
| GET | `/missions/{id}/correlations` | page, page_size | → `FrameCorrelationPage` | read |
| POST | `/missions/{id}/correlate` | | → `CorrelationRunResponse` | operator |
| GET | `/missions/{id}/analysis` | | → `MissionAnalysisResponse` (404 if not analysed) | read |
| POST | `/missions/{id}/analysis` | | → `AnalysisRunResponse` (201 CREATED / 200 UNCHANGED) | operator; localhost only without a key |
| GET | `/missions/{id}/incidents` | min_level, auto_status, page, page_size | → `IncidentPage` | read |
| GET | `/incidents/{incident_id}` | max_frames | → `IncidentDossierResponse` | read |
| GET | `/incidents/{incident_id}/review` | | → `ReviewResponse` | read |
| GET | `/missions/{id}/events` | kind, start_time, end_time, page, page_size | → `EventPage` | read |
| GET | `/frames/{frame_id}/evidence` | | → `FrameEvidenceResponse` | read |
| GET | `/evidence/{evidence_id}` | | → `EvidenceItemResponse` (409 `AMBIGUOUS_EVIDENCE_ID`) | read |
| GET | `/analyst/status` | | → `AnalystStatusResponse` | operator; localhost only without a key |
| POST | `/missions/{id}/analyst/questions` | | `AnalystQuestion` → `AnalystAnswerResponse` (429/502/503 `LLM_UNAVAILABLE`) | operator; localhost only without a key |
| POST | `/missions/{id}/analyst/investigations/{investigation_id}/resume` | | → `AnalystAnswerResponse` | operator; localhost only without a key |

**There is no review write endpoint.** Human review is read-only over the API, by design.

## 3. Contracts by resource (field names as served)

- **Mission:** `MissionResponse`, `MissionDetail` (adds `telemetry_count` and `correlation: {exact, approximate, missing, correlated_frames, up_to_date}`).
  - `status` is CREATED, PROCESSING, COMPLETED or FAILED.
  - Also carries `simulated: bool`, `started_at`, `ended_at` (site-local), `duration_seconds`, `failure_reason`, `frame_count` and `metadata`.
- **Frame:**
  - `FrameResponse` carries `frame_id`, `frame_number`, `timestamp`, `description` (the stored text, simulated perception), `source_id`, `location_id`, `image_reference` (a reference only; no media endpoint), `processing_status` (PENDING, PROCESSED or FAILED) and `correlation`.
  - `FrameRecordResponse` adds `telemetry_link`, `telemetry[]`, `analysis` (an `AnalysedFrameResponse`), `detections[]` and `limitations[]`.
- **Telemetry:** `TelemetryResponse` carries `telemetry_id`, `sequence`, `drone_id`, `timestamp`, `latitude`, `longitude`, `altitude_m`, `heading_deg`, `speed_mps`, `battery_pct`, `location_id`, `missing_fields[]` and `metadata`.
- **Correlation:** quality is EXACT, APPROXIMATE or MISSING, with `time_difference_seconds`, `location_conflict`, `note` and `tolerance_seconds`.
- **Detection:** `DetectionResponse` carries `detection_id`, `ordinal`, `object_type` (person, vehicle, animal, smoke or fire), `label`, `colour`, `activity` and `unidentified`.
- **Rule hits:** `RuleHitResponse` carries `hit_id`, `rule_id`, `rule_name`, `level`, `title`, `reason`, `recommendation`, `timestamp`, `location` and `incident_key`.
  - `HitBasisResponse` gives the basis of each hit: `kind` (DETECTION, TELEMETRY or HISTORY), `evidence_id` and `facts`.
- **Incidents:**
  - `IncidentListItem` carries the incident and its `review_status`.
  - `IncidentDossierResponse` carries `incident`, `mission`, `analysis` (header), `provenance`, `hits[]`, `basis[]`, `frames[]`, `notifications[]`, `review`, `allowed_ids[]`, `fingerprint`, `truncated` and `limitations[]`.
- **Evidence:**
  - `EventResponse` (derived timeline) carries `kind` (10 kinds, from MISSION_STARTED to REVIEW_ACTION), `occurred_at`, `recorded_at`, `sequence`, `subject_id`, `refs[]`, `summary` and `provenance`.
  - `FrameEvidenceResponse` carries `frame`, `hits`, `basis`, `incident_of_hit`, `notifications`, `provenance` and `refs`.
  - `EvidenceItemResponse` carries `kind` (10 kinds), `scope` (PERSISTED or SESSION), `record`, `refs` and `provenance`.
- **Notifications:** `NotificationResponse` carries `kind` (NEW, ESCALATED or UPDATED), `level`, `title`, `reason`, `recommendation`, `timestamp`, `hit_id` and `frame_id`. They are reachable only inside dossiers and frame evidence; there is no list endpoint.
- **Reviews:**
  - `ReviewResponse` carries `status` (NEW, ACKNOWLEDGED, INVESTIGATING, RESOLVED or FALSE_ALARM), `assignee`, `version`, `updated_at`, `notes[]` and `audit[]`.
  - Each audit entry has an `action` (STATUS_CHANGED, ASSIGNED or NOTE_ADDED), `actor`, `from_status` and `to_status`.
- **Analyst:**
  - `AnalystQuestion` is `{question, conversation?}`.
  - `AgentResponse` carries `answer`, `summary`, `findings[]` (each with `severity_basis` INCIDENT_LEVEL, RULE_HIT_LEVEL or MODEL_ASSESSMENT), `evidence_ids`, `removed_citations`, `tool_trace[]`, `model_calls[]`, `status` (COMPLETE, NO_VALID_ANSWER or INTERRUPTED), `resumable`, `confidence_label`, `confidence_basis`, `recommendations_scope`, `generated_by` and `final_answer_provider`.
  - `AnalystStatusResponse` reports the provider, model, configured, reachable, model availability, tool support, readiness and fallback.
- **Evaluations:** none exist (see §9).

## 4. Authentication and authorization

- **Keys.** Authentication uses API keys only (`interfaces/api/security.py`). `AEGIS_API_KEY` is the **operator** key and can do everything; the optional `AEGIS_API_READ_KEY` is a **reader** key (GET/HEAD only; other methods get `403 FORBIDDEN`). Keys go in `Authorization: Bearer`, are compared in constant time against every key, and are logged only as 12-hex SHA-256 fingerprints.
- **Public routes.** `/health` and `/health/live` are always public.
- **No key configured.** Without `AEGIS_API_KEY` the API is unauthenticated. That is allowed only for a loopback host in development. Production on a public host refuses to start without a key. The analysis write and the analyst are mounted only on loopback or with a key, and `require_trusted_caller` checks again per route.
- **Rate limits.** Requests have a sliding 60-second window per key (Render: 120/min). Analyst questions are limited separately (Render: 6/min), and failed authentication 20/min per client address. Limits are process-local.
- **Response headers.** Security headers are sent on every response: nosniff, `X-Frame-Options: DENY`, no-referrer, a strict CSP, `no-store`, and HSTS in production.
- **CORS.** CORS is off unless `AEGIS_API_CORS_ORIGINS` is set (GET and POST, no credentials).
- **No user identity.** The API knows a role (operator or reader), not a person. Review actors, where they exist, are self-declared names.
- **Single-tenant.** Any valid key reads every mission.
- **Streamlit has no login.** Its write controls rely on whoever can reach the app.

**Implication for Next.js.** The browser never holds an API key. Server Components and Route Handlers call FastAPI with a key held in server-only environment variables; there are no `NEXT_PUBLIC_*` secrets and no browser storage. Read-only workspaces use the **read key** (least privilege); the analyst and any future writes need the operator key. Because the API has no user identity, the Next.js app needs its own operator login before it is hosted anywhere other than localhost. That is a decision for later, before any deployment (see §10, R1).

## 5. Data provenance model

Every analysed record carries a `ProvenanceResponse`, which the frontend must show as it is served:
- `source`: SIMULATED or RECORDED;
- `perception_modality`: today always `TEXT_DESCRIPTION`;
- `perception_method`;
- `simulated_perception`;
- `producer`;
- `analysis_version`;
- `config_fingerprint` and `evidence_fingerprint`.

Further distinctions:
- **Mission data:** `MissionResponse.simulated` marks simulated missions.
- **Evidence scope:** `EvidenceScope` is PERSISTED or SESSION.
- **Analyst findings:** `severity_basis` separates stored levels (INCIDENT_LEVEL, RULE_HIT_LEVEL) from `MODEL_ASSESSMENT`. `EvidenceRef.origin` separates STORED_RECORD from AUTOMATED_ANALYSIS. `removed_citations` lists IDs the model cited that failed validation.
- **Limitations.** Responses carry `limitations[]` in plain text and the UI must show them.

## 6. Agent, LLM and evaluation architecture

- **Analyst.** `application/analyst/agent.py` runs one bounded loop. It calls the model with nine read-only tools (`tools.py`) and caps rounds and tool calls. AEGIS executes the tools through the same services, validates every cited evidence ID, and can resume an interrupted investigation (`recovery.py`).
- **Pending investigations.** These are kept **in process memory only** (`PendingInvestigations`). Nothing about investigations is stored.
- **Providers.** `infrastructure/llm`: Ollama (local), Groq (production primary), Gemini (fallback through `router.py`) and `transcript.py`. Ollama and Groq use the standard library; Gemini uses `google-genai`.
- **Deterministic pipeline.** Keyword reader over the frame text → security rules → incident correlation. No model and no computer vision.
- **Evaluations.** There is **no evaluation infrastructure** in the code. "Agent Evaluations" appears only as a Planned navigation item.

## 7. Deployment and hosting constraints

- **Render** (`render.yaml`): a single `aegis-api` Python web service.
  - Free plan, Singapore region, `autoDeployTrigger: off`.
  - Branch `feature/milestone-3-evidence-chain`.
  - Turso backend; `AEGIS_API_KEY` generated by Render; Groq with Gemini fallback.
  - The free plan sleeps when idle, so the first request after idle is slow. The frontend must handle 503s and timeouts calmly.
- **Streamlit Community Cloud** hosts the dashboard. It reads Turso directly.
- **CI** (`.github/workflows/tests.yml`): `ruff check .`, `mypy --strict src` and `pytest --cov`. Python only; a `web/` directory does not affect it (ruff reads only Python files).
- **Python packaging** (`setuptools`, `packages.find where=src`) and the Render build (`pip install ".[api]"`) ignore a sibling `web/` directory.
- **Next.js hosting is not decided.** The options are a Render Node service next to the API, or Vercel. Either way the Next.js server needs network access to the API and server-only environment variables. No hosting change is made in this migration until approved.

## 8. Operator workflows, Streamlit screens and Next.js routes

The product is organised around seven operator workflows. Each route has one primary focus.

| Workflow | Next.js route | Replaces in Streamlit | Milestone | Data over the API today |
|---|---|---|---|---|
| Command Centre: operational awareness | `/command` | Overview (`/overview`, shown as "Command") | UI-3 | Partly: missions, `/health`, `/analyst/status`; no fleet aggregates |
| Incident Intelligence: investigation and case dossiers | `/incidents`, `/incidents/[incidentId]` | Incident intelligence (`/incident-intelligence?incident=`) | **Foundation** + UI-1 | Yes, except a fleet-wide list (G1) |
| Drone Mission Control: missions and visual intelligence | `/missions`, `/missions/[missionId]` | Video intelligence (`/video-intelligence`, shown as "Mission Control") | UI-2 | Yes for reading; writes exist but stay off |
| Digital Evidence Laboratory: examination and correlation | `/evidence`, `/evidence/[evidenceId]` | Parts of Incident intelligence (frame evidence, evidence chain) | UI-1/UI-2 | Yes: `/evidence/{id}` resolver, `/frames/{id}/evidence`, `/missions/{id}/events` |
| AI Intelligence Analyst: execution, reasoning, findings | `/analyst`, `/analyst/history` | AI analyst (`/ai-analyst`); Investigation History (Planned) | UI-3 | Questions and resume (operator key, rate limited); `tool_trace`, `model_calls`, findings, citations, confidence, limitations are all served. History: no (G4) |
| Agent Evaluations: performance, grounding, reliability | `/evaluations` | Agent Evaluations (Planned) | UI-3 | No (G5) |
| System Operations: infrastructure and integration readiness | `/system` | System settings, AI agents (component register) | UI-3 | Partly: `/health`, `/analyst/status` (G3) |
| Simulation Lab (kept apart from stored intelligence) | `/simulation` | The seven Simulation Lab pages | UI-3 | No: an in-process scripted session (G6) |

`/missions` replaces the suggested `/mission-control`; the label stays "Mission Control". The Streamlit paths live on another host, so they need not keep working; `next.config` redirects for the old slugs are added anyway.

**AI analyst.** The API already returns real execution data: `tool_trace[]` (round, tool, arguments, ok, error, evidence count, duration), `model_calls[]` (stage, provider, model, duration), `findings[]` with `severity_basis`, `evidence_ids`, `removed_citations`, `confidence_label` and `confidence_basis`, `limitations`, `status` (COMPLETE, NO_VALID_ANSWER or INTERRUPTED) and `resumable`. The analyst workspace renders these after the call returns. It does not stream: the API answers once, so the UI shows "investigating" while the request runs and never invents intermediate stages.

## 9. Missing or insufficient API capabilities

| # | Gap | Effect | Proposal |
|---|---|---|---|
| G1 | No fleet-wide incident list | The queue needs `GET /missions` plus one `GET /missions/{id}/incidents` per mission (14 calls for 13 missions) | Additive `GET /api/v1/incidents` (filters plus pagination) over the existing read-only `EvidenceService.fleet_incidents()`. Not needed for the foundation; propose before UI-1 is complete |
| G2 | No review write endpoint | Review stays read-only in Next.js, as in Streamlit UI-1 | None until a controlled test is approved |
| G3 | Health covers only the database and the analyst | System and Integrations can show only those two honestly | Read-only `GET /system/status` over `application/system_status.py` (UI-3) |
| G4 | Investigations are not stored | No analyst history | Requires a table, so a schema change (separate approval, UI-3) |
| G5 | No evaluation infrastructure | `/evaluations` can only be an honest empty state | A design decision (UI-3) |
| G6 | Simulation Lab has no API | Its pages can't move without new backend scope | Decide at UI-3: port the scripted session behind read-only endpoints, or keep it in Streamlit |
| G7 | No media endpoint for `image_reference` | Visual frame inspection (UI-2) has text only, which is correct for current data | Media serving when real imagery exists |
| G8 | Notifications only inside dossiers | No notifications feed | Covered by G1 or an events query |
| G9 | Analysis status needs one call per mission | The inventory fans out | Add an `analysed` field to the mission list (contract change, review needed) |

## 10. Risks and mitigations

| # | Risk | Mitigation |
|---|---|---|
| R1 | The Next.js server holds one API key, so anyone who reaches the app has its rights, with no per-user identity or audit | Local-only until an operator login is designed (decision before hosting). Read key for read views. Writes stay off |
| R2 | A key leaks into the browser | `server-only` modules, no `NEXT_PUBLIC_*` secrets, environment validated at start, a build check that no key appears in client bundles, API calls only from the server |
| R3 | Site-local timestamps are misread: `new Date("2026-12-08T00:30:00")` is read in the browser's timezone | Never convert. Format the ISO strings textually (one tested helper) and label "site time" or "UTC" |
| R4 | Business rules duplicated in TypeScript | The frontend only displays, sorts and filters what the API serves. Rules, levels, review transitions and correlation stay in Python |
| R5 | Contract drift between FastAPI and TypeScript | Zod schemas mirror the OpenAPI contracts and validate every response; a schema mismatch is shown as an error, never guessed around. Schemas can later be generated from `/openapi.json` |
| R6 | Free-plan cold starts and rate limits (120/min per key, shared by all users of the frontend) | Server-side caching with short revalidation, request deduplication, G1 to remove the fan-out, calm "API waking up" and 429 states that respect `Retry-After` |
| R7 | Production touched during development | The local API runs on a scratch SQLite copy with locally generated keys; `TURSO_*` is unset in the dev scripts; no deployment |
| R8 | Streamlit and Next.js diverge in behaviour | Both read the same services; Streamlit stays as the reference until parity and acceptance |
| R9 | Dependency sprawl | Each dependency is justified when added (see the foundation report) |

## 11. Foundation decisions (taken)

- **Location.** `web/` at the repository root: a separate npm project, outside Python packaging, CI and the Render build.
- **Stack.** Next.js App Router, React, TypeScript strict, Tailwind CSS v4, ESLint. Zod validates the environment and every API response. Vitest and Testing Library cover units and components. Playwright (using the installed Chrome) runs smoke tests.
- **API access.** Server-side only, through `web/src/server/api` (`server-only`). Configuration: `AEGIS_API_BASE_URL`, `AEGIS_API_READ_KEY`, and later `AEGIS_API_OPERATOR_KEY`.
- **Local safe environment.** `aegis-api` on 127.0.0.1 over a scratch copy of the synthetic fleet database, with randomly generated local keys (so the authenticated path is exercised) and no LLM provider.
- **Design system.** Taken from the approved Streamlit UI-1 tokens (`styles/tokens.py`): graphite, champagne-gold interaction accent, Inter and JetBrains Mono, severity colours plus glyphs. Rebuilt as Tailwind theme tokens.
