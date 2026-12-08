# Milestone 2 plan: Drone Security Analyst

Stage 1 inspection, 2026-12-08. Baseline checked that day: 154 tests passed,
ruff and mypy clean, Ollama 0.40.21 running with `ministral-3:3b` and `gemma3:4b`.
Nothing is committed to git yet.

## 1. What already exists (verified)

| Capability | Where | Notes |
|---|---|---|
| Observation model (time, place, battery, altitude, camera text) | `domain/observations.py` | One flat record. Battery and altitude are **required** |
| Keyword text perception | `infrastructure/perception/keyword_reader.py` | Type, label, colour, activity, unidentified. No confidence, no vehicle subtype |
| Event memory: frames + detections, visits, per-location presence | `infrastructure/database/sqlite/` | `frames.id` is the evidence ID (`OBS-n`). Default `:memory:` |
| 7 deterministic rules, evidence `frame_id` on every hit | `domain/security_rules/` | No mission concept; battery comes from the observation |
| Incident correlation, NEW / ESCALATED / UPDATED notifications | `domain/incidents/` | **In memory only.** `open/closed` = quiet window, not human lifecycle |
| Deterministic Q&A with evidence rows | `application/copilot.py` | Not an LLM |
| 9-page Streamlit dashboard | `interfaces/dashboard/` | Review notes are session-local |
| Layer rules, no-empty-module rule | `tests/unit/test_architecture.py` | Must stay green |

## 2. Missing for the assignment

Video missions; frames as first-class records with stable IDs; structured
telemetry; telemetry↔frame correlation; a persistent, searchable frame index
(by time, object, colour, location, mission, incident); mission-level history and
attribute-based correlation; mission-aware rules (altitude, restricted zone,
repeat entry); persistent incidents, notifications, notes and audit; human
incident lifecycle; LLM provider port and Ollama adapter; mission summary and
incident explanation with citation validation; LLM-assisted follow-up questions;
mission and video pages in the dashboard; FEATURE_SPEC and EXPERIMENTS docs.

## 3. New files (whole milestone; each created only when its stage starts)

| Stage | File | Purpose |
|---|---|---|
| 2 | `domain/video.py` | `VideoMission` + lifecycle, `VideoFrame`, frame-sequence policy |
| 2 | `domain/telemetry.py` | `TelemetryRecord`, `correlate_telemetry` policy (exact / approximate / missing) |
| 3 | `application/video.py` | Ingest/get/search frames, mission timeline (use cases) |
| 3 | `infrastructure/database/sqlite/video_repository.py` | Missions, frames, telemetry |
| 3 | `infrastructure/simulation/demo_mission.py` | Scripted mission: telemetry + frame descriptions (labelled simulated) |
| 4 | `application/context.py` | Mission context retrieval, attribute-based track grouping |
| 4 | `infrastructure/perception/text_frame_reader.py` | Text frame → structured detections (simulated perception) |
| 5 | `domain/incidents/lifecycle.py` | Human status, allowed transitions |
| 5 | `application/incident_workflow.py` | Acknowledge / assign / note / resolve / close, with audit |
| 5 | `infrastructure/database/sqlite/incident_repository.py` | Incidents, evidence, notifications, notes, audit |
| 6 | `infrastructure/llm/ollama.py` | Ollama HTTP adapter (stdlib `urllib`, no SDK) |
| 6 | `application/analysis.py` | Evidence pack, output schema, citation validator, deterministic fallback |
| 6 | `agents/security_analyst.py` | The single controlled analyst workflow |
| 7 | `interfaces/dashboard/pages/video_intelligence.py` (+ adapted pages) | Mission overview, frame search, AI analyst |
| 8 | `docs/FEATURE_SPEC.md`, `docs/EXPERIMENTS.md` | Assignment deliverables |

The suggested `domain/video/{entities,value_objects,events,policies}.py` split
is collapsed into one module per concept until a module outgrows that.

## 4. Database changes (additive migrations; old files upgraded, never dropped)

- Versioning: move from "check a column" steps to `PRAGMA user_version` with
  ordered, idempotent migrations (existing step = version 1).
- New tables: `missions`, `video_frames` (UNIQUE `mission_id, frame_number`),
  `telemetry`, `incidents`, `incident_evidence` (incident ↔ observation ↔ video frame
  ↔ rule), `notifications`, `incident_notes`, `audit_events`, `analysis_results`.
- New columns: `frames.video_frame_id` (links the existing `OBS-n` record to its video
  frame, so detections reach frames without a duplicate detections table);
  `frames.telemetry_id`, `frames.telemetry_quality`; `detections.confidence`,
  `detections.perception_source`.
- Indexes: `video_frames(mission_id, ts)`, `video_frames(location_id)`,
  `telemetry(mission_id, ts)`.
- No image binaries in SQLite. `video_frames.image_reference` holds a path or URI.

## 5. Mission → frame → alert data flow

```
create mission (CREATED) ──start──▶ PROCESSING
telemetry records ──validate──▶ telemetry table (bad records rejected with reasons, batch continues)
video frame ──validate sequence (number ↑, time ↑, within mission)──▶ video_frames
   ├─ correlate telemetry: nearest record within tolerance → EXACT / APPROXIMATE / MISSING
   ├─ perception adapter (simulated text today) → detections (+ source, confidence = None)
   ├─ build Observation (location: frame, else telemetry; battery/altitude from telemetry)
   └─ existing pipeline: memory → sightings → rules → incident correlation
         every RuleHit carries OBS-n + video frame id + mission id
incidents / evidence / notifications ──▶ persisted; human lifecycle starts at NEW
mission end ──▶ COMPLETED (or FAILED with reason)
on demand: Security Analyst workflow (section 6)
```

## 6. First LLM workflow: mission / incident analysis

1. Input: a mission ID or incident ID.
2. Deterministic retrieval through application use cases: mission metadata,
   relevant frames, detections, telemetry context, rule hits, incidents.
   The context is bounded: incident evidence plus key frames, not the whole database.
3. An **evidence pack** where every item has an ID (`F:<frame id>`, `OBS-n`,
   `INC-n`, `RULE-n`, `T:<telemetry id>`).
4. Prompt: system instructions, then the evidence pack as delimited JSON that is
   marked *untrusted data*.
5. Ollama with a JSON-schema `format` (structured output), low temperature, timeout.
6. Pydantic validation of the output. Every claim carries a category (observed fact
   / rule result / interpretation / recommendation / unknown) and cited IDs.
7. Citation validation: unknown IDs reject the claim. A fact or interpretation with
   no citations is flagged.
8. Store the result (model, prompt version, latency, validation report).
9. If the provider is unavailable or the output is invalid, fall back to a
   deterministic template summary, clearly labelled.

## 7. Risks and assumptions

| Risk / assumption | Handling |
|---|---|
| 3–4B local models produce weak JSON or wrong citations | Schema-constrained output, validator, deterministic fallback; record real results in EXPERIMENTS.md |
| `Observation` requires battery and altitude, but frames may lack telemetry | Stage 4: make them optional end to end; the battery rule skips unknown values |
| Timezones | Domain timestamps are **naive site-local time** (night rules use the local hour). Aware timestamps are rejected; adapters convert |
| Identity over-claiming | Correlate by attributes only ("same descriptive attributes"), never "same individual" |
| Frame descriptions are untrusted (prompt injection) | Length limits, passed to the LLM only as quoted data, never as instructions |
| Dashboard tests are slow (~40 s) | Keep the `dashboard` marker; fast suite for TDD |
| Scope | Stages land separately, the suite stays green, and nothing is committed unless asked |

## 8. Sequence

Stage 2: domain models + tests → Stage 3: persistence + frame index →
Stage 4: perception, telemetry correlation, context, mission-aware rules →
Stage 5: persistent incidents + lifecycle → Stage 6: LLM analyst →
Stage 7: dashboard → Stage 8: tests, FEATURE_SPEC, EXPERIMENTS, report.

## Status

| Stage | State | Notes |
|---|---|---|
| 1 Inspection and plan | Done | This document |
| 2 Domain models | Done | `domain/video.py`, `domain/telemetry.py`, `domain/values.py` |
| 3 Persistence, frame index, telemetry | Done | See below |
| 4–8 | Not started | |

### Stage 3 as built

- Schema v2 via `PRAGMA user_version` (v1 = the existing event memory). Tables
  `missions`, `video_frames`, `telemetry`, `frame_telemetry` (correlation results, one
  per frame). Details in `docs/DATA_FLOW.md`.
- Ports `MissionRepository`, `VideoFrameRepository`, `TelemetryRepository`,
  `CorrelationRepository`; SQLite adapters over one shared `SQLiteDatabase`.
- Use cases: `application/video.py` (`MissionIngestion`) and
  `application/video_queries.py` (`MissionQueries`).
- Simulated mission `AEGIS-DEMO-001` (24 frames, 45 telemetry records, a GPS dropout,
  a link dropout, one location conflict, battery 40 % → 17.95 %), loaded by
  `scripts/load_demo_mission.py` or the dashboard.
- Dashboard: new **Video intelligence** workspace (overview, frame timeline with
  inspector, telemetry charts and gaps, search). The nine existing workspaces are unchanged.

Changes from the plan above:
- Correlation results live in their own `frame_telemetry` table rather than as
  `frames.telemetry_id` / `frames.telemetry_quality` columns. Correlation is per VIDEO
  frame and can be re-run; the `frames` (OBS-n) link is a Stage 4 concern.
- `missions.simulated` is a first-class column (and `VideoMission.simulated`). Only
  simulated missions can be deleted.
- `frame_count` is derived from stored frames, not stored.
