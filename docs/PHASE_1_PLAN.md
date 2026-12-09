# Phase 1 plan: unified evidence and event model

Status: **approved, not started.** Decisions D1–D11 were approved on 2026-12-08, with the
conditions recorded below. Implementation of each step begins only on explicit approval.

Roadmap context (master direction): 0 Stabilize · **1 Unified evidence and event model** ·
2 LLM integration · 3 Agent tools · 4 LangGraph orchestration · 5 Security intelligence and
long-term context · 6 Perception and evaluation · 7 Production readiness and presentation.
[MILESTONE_3_PLAN.md](MILESTONE_3_PLAN.md) is prior design work. Its Stage A becomes Phase 1.0;
its Stages B–F are superseded by this plan and by Phases 2–4.

---

## 1. Verified starting point (2026-12-08)

- Branch `feature/milestone-3-evidence-chain`, two commits ahead of `master`.
- Milestone 3 Stage A (schema v4, `MissionAnalysis`, its repository, records and tests) is
  **uncommitted**, owned by another session until it reports done (see §9).
- The baseline before the Stage A tests: 533 passed, `ruff check .` clean,
  `mypy --strict src` clean (92 files).
- `data/aegis.db` (gitignored, local) is **already at schema version 4**. It holds:
  - 2 missions: `AEGIS-DEMO-001` (simulated; 24 frames, 45 telemetry, 24 correlations) and
    `MSN-2026-12-09-01` (recorded, 0 frames);
  - 2 reviews, 1 note and 3 audit rows, keyed by session references (`<key>@<opened_at>`);
  - empty v4 analysis tables.
- `scripts/data/aegis_demo.db` is at version 2.
- Stage A was run against a scratch copy: rules 3, 2, 2, 6, 6 → `AEGIS-DEMO-001-I001…I003`.
  A second run is idempotent.

## 2. Two evidence worlds today

| | Session pipeline (the scripted day) | Mission store |
|---|---|---|
| Input | `Observation` (text, altitude, battery) | `VideoMission`, `VideoFrame` (a text description), `TelemetryRecord` |
| Storage | In-memory `frames`/`detections`, rebuilt each session | Persistent SQLite (v2) + v4 analysis |
| IDs | `OBS-n`, `INC-n`: **session-scoped** | `<mission>-F…`, `-T…`, `<frame>-H..`, `<mission>-I…`: deterministic |
| Notifications | In memory | **Not persisted** (v4 discards them) |
| Review (v3) | Persistent, keyed `key@opened_at` | `incident_reference = incident_id` |

## 3. Missing relationships Phase 1 closes

| Relationship | Today | Phase 1 |
|---|---|---|
| incident → notifications (NEW / ESCALATED / UPDATED) | discarded | `incident_notifications`, each with its triggering hit |
| rule hit → its basis | frame only | `rule_hit_basis`: DETECTION, TELEMETRY or HISTORY |
| scripted day → mission | none | imported once as an explicit simulated mission |
| any ID → its record | no resolver | `EvidenceService.resolve`, which reports ambiguity |
| mission → unified timeline | frames and start/end only | a derived event read model |
| detection → stable ID | `(frame_id, ordinal)` | derived `<frame_id>-D<nn>` |
| perception provenance | `reader="keyword"` | explicit modality and method, **simulated text perception** |
| incident → review existence | unchecked text key | checked in the application layer |

## 4. Unified evidence and event model

**Evidence** is any stored or derived record citable by ID. **Events** are a time-ordered
*read model* over the evidence. They are never a second source of truth.

```
Mission ──< Frame ──1:1── TelemetryLink ──> Telemetry
             ├──< Detection      [modality TEXT_DESCRIPTION, method keyword: simulated perception]
             └──< RuleHit ──< HitBasis ──> Detection | Telemetry | History facts
                    └──> Incident (incident_evidence) ──< Notification (triggering hit)
                                 └── Review / Notes / Audit   (existing v3 lifecycle, unchanged)
```

`EvidenceEvent` (derived, never stored) has these fields:
- `event_id`, `kind`, `occurred_at`, `recorded_at`;
- `mission_id`, `subject_id`;
- `refs` (every source ID it is built from), `summary`, `provenance`.

Its kinds are `MISSION_STARTED`, `MISSION_COMPLETED`, `MISSION_FAILED`, `FRAME`, `DETECTION`,
`RULE_HIT`, `INCIDENT_OPENED`, `NOTIFICATION`, `INCIDENT_CLOSED` and `REVIEW_ACTION`.

### Stored, existing, or derived

| Concept | Where it lives |
|---|---|
| Mission, frame, telemetry, frame↔telemetry link | **Existing records**; never duplicated |
| Detections, hits, incidents, evidence links, analysis header | Existing v4 tables |
| Notifications / incident transitions | **New v5 table** (they can't be reconstructed without re-running `IncidentManager`) |
| Rule-hit basis | **New v5 table** |
| Perception provenance | **New v5 columns** on `mission_analyses` |
| Detection ID, audit ID | **Derived** strings |
| Event timeline | **Derived** query (`UNION ALL` in the repository); no table |
| Incident dossier | **Derived** by the application service |
| Scripted day | Existing tables, through `MissionIngestion` (one explicit import) |

## 5. IDs, timestamps, provenance, correlation

### Evidence ID grammar (`domain/evidence.py`)

| Kind | Format | Origin |
|---|---|---|
| Mission | `IDENTIFIER_PATTERN` | existing |
| Frame | `<mission>-F\d{6,}` | existing |
| Telemetry | `<mission>-T\d{6,}` | existing |
| Detection | `<frame>-D\d{2,}` | derived |
| Rule hit | `<frame>-H\d{2,}` | v4 |
| Incident | `<mission>-I\d{3,}` | v4 |
| Notification | `<incident>-N\d{2,}` | v5 |
| Audit entry | `AUD-<n>` | derived from the existing row ID |
| `OBS-n`, `INC-n` | resolved with `scope=SESSION`; never accepted as persisted evidence | existing |

**Ambiguity.** `IDENTIFIER_PATTERN` allows a mission ID such as `AB-F000001`, whose frames look
like frames of mission `AB`. The resolver:
1. enumerates every parse;
2. checks which candidates exist;
3. returns `NotFound`, the single match, or **`AmbiguousEvidenceIdError`** listing the candidates.
   It never guesses.

D10 additionally rejects **new** mission IDs ending in `-[FTDHIN]\d+`. Existing IDs stay valid
and resolvable.

### Timestamps

- `occurred_at`: naive site-local event time, exactly as stored today. Never converted.
- `recorded_at`: UTC system time where one exists (`created_at`, `analysed_at`, audit times).
- Order: `(occurred_at, kind rank, sequence)`, where the kind rank is
  telemetry < frame < detection < rule hit < incident opened < notification < incident closed
  < review action.
- Known limitation: the site timezone is not recorded (planned for Phase 5 or 7).

### Provenance

Every derived record exposes:
- **source:** `SIMULATED` or `RECORDED`, from `missions.simulated`;
- **perception:** `modality=TEXT_DESCRIPTION`, `method=keyword`, `simulated_perception=true`;
- **producer:** reader, rules engine, `analysis_version`, `config_fingerprint`, `evidence_fingerprint`.

Visual perception (Phase 6) adds `modality=IMAGE` records next to these, and the two are never
merged or relabelled. The modality column has **no CHECK constraint**, because SQLite cannot
widen a CHECK additively; the application layer validates it instead.

### Correlation

| Link | Mechanism |
|---|---|
| frame ↔ telemetry | existing `frame_telemetry` (tolerance-based; `MISSING`, never guessed) |
| hit ↔ basis | `rule_hit_basis`. Rules 1, 2, 3 and 5 → DETECTION. Rule 6 → TELEMETRY (the analysed frame's `telemetry_id`). Rules 4 and 7 → DETECTION + HISTORY facts (visit number, dwell minutes, previous sighting time) |
| hit ↔ incident | `incident_evidence` |
| incident ↔ notification | `incident_notifications.hit_id` |
| incident ↔ review | `incident_reference = incident_id`; the application checks the incident exists |

## 6. Interfaces

```python
# application/ports.py: read side, always bounded and paged
class EvidenceRepository(Protocol):
    def analysis_header(self, mission_id: str) -> AnalysisHeader | None: ...
    def incidents(self, mission_id: str, *, min_level: Level | None, auto_status: IncidentAutoStatus | None,
                  limit: int, offset: int) -> Page[MissionIncidentRecord]: ...
    def incident(self, incident_id: str) -> MissionIncidentRecord | None: ...
    def hits(self, *, mission_id: str | None = None, incident_id: str | None = None,
             frame_id: str | None = None, limit: int, offset: int) -> Page[RuleHitRecord]: ...
    def analysed_frames(self, frame_ids: Sequence[str]) -> dict[str, AnalysedFrame]: ...
    def hit_basis(self, hit_ids: Sequence[str]) -> dict[str, tuple[HitBasis, ...]]: ...
    def notifications(self, incident_id: str) -> list[NotificationRecord]: ...
    def events(self, mission_id: str, q: EventQuery, limit: int, offset: int) -> Page[EvidenceEvent]: ...

# application/evidence.py: the single entry point for the API, the dashboard (later) and agent tools (Phase 3)
class EvidenceService:
    def resolve(self, evidence_id: str) -> EvidenceItem: ...      # NotFound / Ambiguous, never a guess
    def mission_evidence(self, mission_id: str) -> MissionEvidenceSummary: ...
    def list_incidents(self, mission_id: str, flt: IncidentFilter, page: PageRequest) -> Page[IncidentSummary]: ...
    def incident_dossier(self, incident_id: str, max_frames: int = 50) -> IncidentDossier: ...
    def frame_evidence(self, frame_id: str) -> FrameEvidence: ...
    def events(self, mission_id: str, q: EventQuery, page: PageRequest) -> Page[EvidenceEvent]: ...
```

An `IncidentDossier` contains:
- the incident, its hits and their basis;
- the frames with their telemetry links and detections;
- the notifications;
- the review (read-only);
- `allowed_ids`: exactly the IDs shown;
- a `fingerprint` (SHA-256 of the canonical content);
- `truncated` and `limitations`.

Write paths are unchanged:
- `MissionAnalysis` is the only writer of derived evidence.
- `IncidentReviewService` is the only writer of human state. It gains one guard: a mission
  incident must exist before it can be reviewed.

### Reuse

```
API routers (Phase 1) ──┐
Dashboard (later, separate approval) ──┼──> EvidenceService / MissionAnalysis / IncidentReviewService ──> ports ──> SQLite
Agent tool wrappers (Phase 3) ──┤      frozen models carrying evidence IDs; bounded; read-only
LangGraph nodes (Phase 4) ──────┘      domain/application import no LLM or LangGraph (enforced by test)
```

No `agents/` package is created in Phase 1: the architecture test forbids placeholder modules.

## 7. API (additive)

All existing endpoints, schemas and error envelopes are unchanged.

| Endpoint | Behaviour |
|---|---|
| `GET /missions/{id}/analysis` | Stored analysis summary and provenance |
| `POST /missions/{id}/analysis` | Idempotent: 201 created / 200 unchanged / 409 conflict or not ready. **Localhost only** (D8, below) |
| `GET /missions/{id}/incidents` | Paged; filters by level and automatic status |
| `GET /incidents/{incident_id}` | Dossier |
| `GET /incidents/{incident_id}/review` | Read-only review, notes, audit |
| `GET /missions/{id}/events` | Derived timeline; paged; filter by kind and time |
| `GET /frames/{frame_id}/evidence` | Detections, hits, basis, telemetry link |
| `GET /evidence/{evidence_id}` | Resolver (404 not found / 409 ambiguous) |

**D8 condition.** The POST route is mounted **only when `AEGIS_API_HOST` is a loopback
address**, and it rejects any request whose client address is not loopback. When the API is
bound elsewhere, the route is absent from the app and from OpenAPI. Review writes through the API
wait for authentication (Phase 7).

## 8. Migration strategy

- **v4 is frozen** (D1): it already exists in `data/aegis.db`. All new schema goes in v5, which is
  additive only:
  - `incident_notifications(notification_id PK CHECK, incident_id, mission_id, ordinal, kind,
    level, title, reason, recommendation, frame_id, hit_id, timestamp)`, with composite FKs to
    `mission_incidents` and `rule_hits`;
  - `rule_hit_basis(hit_id, ordinal, kind DETECTION|TELEMETRY|HISTORY, frame_id,
    detection_ordinal, telemetry_id, facts JSON)`, with composite FKs inside the mission;
  - `ALTER TABLE mission_analyses ADD COLUMN perception_modality TEXT NOT NULL DEFAULT 'TEXT_DESCRIPTION'`,
    and `perception_method … DEFAULT 'keyword'`;
  - lookup indexes.
- **Analysis version 2** adds notifications and basis. A stored version 1 analysis (none exist in
  the known files) is served unchanged, with the limitation "notifications and basis not
  recorded (analysis v1)". It is never rewritten, and re-analysis stays refused.
- **No backfill and no copying.** Missions, frames, telemetry, reviews, notes and audit rows are
  never modified.
- **Atomicity:** each migration step runs in one transaction under `BEGIN IMMEDIATE`, as today.
- **D9 backup.** Before a *file* database is upgraded past version 4:
  1. Write an online `sqlite3` backup to `<stem>.pre-v5-<UTC yyyymmddThhmmssZ>.backup.db` next to
     it. The name ends in `.db`, so the existing `*.db` rule in `.gitignore` ignores it anywhere.
     No `.gitignore` change is needed, and a test asserts the naming.
  2. **Verify** the backup: run `PRAGMA integrity_check`, then compare the per-table row counts
     and content hashes with the source.
  3. If the backup fails or doesn't verify, the upgrade is **refused** and the database is not
     modified.

  In-memory databases need no backup.
- Older code refuses a v5 file (existing behaviour). Restart any process still running v4 code.

## 9. File ownership

Git staging, commits and pushes are **controlled by the user only**. No session stages,
commits, stashes, resets or discards another session's work.

| Files | Owner now | After the hand-over |
|---|---|---|
| Stage A: `application/mission_analysis.py`, `domain/incidents/records.py`, `infrastructure/database/sqlite/analysis_repository.py`, `scripts/analyse_mission.py`, their tests, `tests/integration/database/test_migrations.py` | session **warehouse-brain-v5-a6** | this session (**warehouse-brain-v5-5e**), only after a6's "Stage A done" message explicitly hands them over |
| `schema.py`, `application/ports.py`, `bootstrap/container.py` (shared) | a6 until its done message | **one writer at a time**, handed over by message; 5e for Phase 1.1–1.8 |
| `docs/architecture/decisions/0006-mission-evidence-chain.md`, `docs/DATA_FLOW.md`, `docs/ARCHITECTURE.md`, `docs/MILESTONE_3_PLAN.md` | a6 until its done message | 5e (Phase 1.8 updates) |
| `docs/PHASE_1_PLAN.md`, `docs/architecture/decisions/0007-unified-evidence-model.md` (new) | 5e | 5e |
| Dashboard (`src/aegis/interfaces/dashboard/**`, `tests/dashboard/**`) | 5e | 5e. **Frozen in Phase 1** (D11) |
| API (`src/aegis/interfaces/api/**`, `tests/api/**`, `docs/postman/**`, `docs/API.md`) | no active owner (a6 finished the API work) | 5e (Phase 1.7) |
| `.env`, secrets, `pyproject.toml` dependencies | not touched by any session | — |

## 10. Implementation sequence

Each step is approved separately. Each step ends with the full suite, `ruff check .` and
`mypy --strict src` green, and a report of exact results. Nothing is staged or committed by a session.

| Step | Content | Main files |
|---|---|---|
| **1.0** | Stage A stabilisation. a6 implements it (tests, the frameless-mission warning, the ASCII CLI output, ADR 0006). 5e then **verifies** it independently: full suite, the acceptance criteria below, a run against a scratch copy of `data/aegis.db`, and a review | a6's Stage A files (no 5e edits unless a defect is found and handed over) |
| **1.1** | Evidence vocabulary: kinds, ID grammar, resolver parse rules, `Provenance`, `EvidenceEvent`, ordering key; D10 guard for new missions | `domain/evidence.py` (new), `application/video.py` |
| **1.2** | Rule-hit basis from the engine: an optional `RuleHit.basis`; the facts used by history rules | `domain/security_rules/entities.py`, `engine.py` |
| **1.3** | Schema v5 plus the verified pre-upgrade backup (D9) | `schema.py`, `database.py`, `test_migrations.py` |
| **1.4** | Analysis v2: persist notifications, basis and perception provenance; frameless-mission handling | `records.py`, `mission_analysis.py`, `analysis_repository.py`, `ports.py` |
| **1.5** | Evidence read side: repository and service (resolve, dossier, frame evidence, incidents, events); review-existence guard | `application/evidence.py`, `evidence_repository.py` (new), `incident_review.py`, `container.py` |
| **1.6** | The scripted day as an explicit simulated mission (D5) and the parity tests | `infrastructure/simulation/scripted_mission.py` (new), `scripts/load_scripted_mission.py` (new), `container.py` |
| **1.7** | API endpoints (§7), with OpenAPI and Postman updates | `interfaces/api/routers/{analysis,incidents,evidence}.py`, `schemas/…`, `app.py`, `tests/api/**`, `docs/postman/**` |
| **1.8** | Documentation: ADR 0007; ARCHITECTURE, DATA_FLOW, API, SECURITY | `docs/**` |

## 11. Test strategy

| Test file | Covers |
|---|---|
| a6's Stage A tests | records, repository, fingerprints, optional telemetry, full analysis, CLI |
| `tests/unit/domain/test_evidence_ids.py` | grammar for every kind; session scope; ambiguity detected with candidates listed; no guessing |
| `tests/unit/domain/test_rule_basis.py` | every rule records its basis; rule outputs are otherwise identical (the existing rule tests pass unchanged) |
| `tests/integration/database/test_migrations.py` | copies shaped like v2, v3 and a v4 database with an analysis → v5 keeps every row (content hashes); failure injection rolls back; newer versions are refused; backup written, verified and gitignore-safe by name; a failed backup refuses the upgrade |
| `tests/integration/video/test_mission_analysis_v2.py` | the demo mission: rules 3, 2, 2, 6, 6, plus persisted notifications and basis; idempotent; v1 analyses served with the limitation; no writes to legacy tables |
| `tests/integration/database/test_evidence_repository.py` | paging bounds; the event union; tie ordering; refs preserved |
| `tests/unit/application/test_evidence_service.py` | dossier `allowed_ids` equals the IDs shown; the fingerprint changes if and only if the evidence does; truncation flagged; review read-only; review-existence guard |
| `tests/integration/pipeline/test_scripted_parity.py` | the scripted-day mission equals the session pipeline: 9 hits, 5 incidents, 6 notifications, with the same keys, levels, times and recommendations |
| `tests/api/test_evidence_api.py` | every new endpoint; 404/409 envelopes; POST idempotency; POST absent when not bound to loopback and refused for non-loopback clients |
| `tests/unit/test_architecture.py` | unchanged rules still pass (no LLM or LangGraph in domain/application) |

## 12. Acceptance criteria for Phase 1

1. The demo mission analysis gives rules 3, 2, 2, 6, 6 → `AEGIS-DEMO-001-I001…I003`, with
   persisted notifications and hit basis, all joined by foreign keys.
2. The scripted-day mission matches the session pipeline exactly (parity test).
3. Every ID returned by any service resolves through `GET /evidence/{id}`. Ambiguous IDs return
   409 with the candidates. `OBS-n`/`INC-n` are reported as session-scoped.
4. Every event and every dossier carries its source IDs and evidence references. A dossier's
   `allowed_ids` equals the IDs shown.
5. Simulated text perception is labelled in data, API and provenance, and cannot be confused with
   visual perception.
6. No mission, frame or telemetry row is duplicated. The scripted day is imported once,
   idempotently.
7. A copy of today's `data/aegis.db` upgrades to v5 with every existing row unchanged
   (hash-checked), after a verified backup. A failed migration or backup leaves the file untouched.
8. Existing API endpoints and dashboard behaviour are unchanged. The existing suites pass without
   edits, except the pinned OpenAPI endpoint set and the Postman collection.
9. No new dependencies; no LLM, agent or CV code; architecture tests pass.

## 13. Risks and trade-offs

| Risk | Mitigation |
|---|---|
| Two sessions in one working tree | Ownership table (§9); hand-over by message; the user controls Git |
| One analysis per mission (v4 primary key) limits Phase 6 multi-run perception | Re-analysis stays refused; Phase 6 designs an additive `analysis_runs` |
| Session incidents (`INC-n`) stay visible in the dashboard during Phase 1 | Already labelled session-scoped. Moving the dashboard to mission evidence needs separate approval |
| History-rule basis is facts, not links to prior frames | Labelled as such. Cross-frame entity links come in Phase 5 |
| Site timezone not recorded | Documented limitation (Phase 5 or 7) |
| The pinned OpenAPI and Postman tests must change for new endpoints | Expected and limited to additions; no existing operation changes |

## 14. Non-goals in Phase 1

- No LLM, prompts, agent tools, LangGraph or visual CV.
- No new dependencies.
- No dashboard changes (D11).
- No review writes through the API.
- No automatic merge of the existing session reviews into mission reviews (D6).
- No change to `.env` or secrets.

## 15. As implemented (deviations from this plan)

Recorded after implementation (2026-12-08). Each is a refinement inside the approved
decisions; none changes D1–D11.

| Plan | As implemented | Why |
|---|---|---|
| §8: v5 adds `perception_method … DEFAULT 'keyword'` | Not added. The existing `mission_analyses.reader` column is the perception method | It already holds exactly that value; a second column could disagree with it |
| §8: `incident_notifications` has FKs to `mission_incidents` and `rule_hits` | FKs to `mission_incidents` and to `incident_evidence (incident_id, hit_id)` | Also guarantees that the triggering hit is evidence *of that incident* |
| §5: order rank telemetry < frame < … < incident closed < review action | Telemetry is not an event kind (it is cited from frame events). `INCIDENT_CLOSED` ranks before `FRAME`; mission start first and mission end after notifications | An incident closes when the next frame arrives, so the close is shown before that frame's hits (causal order). Review actions have only a UTC time and come last |
| §10, 1.3: the backup lives in `database.py` | `infrastructure/database/sqlite/backup.py`, called from `schema.initialise` under the migration lock | The backup must be taken under the same write lock as the upgrade, through a separate read-only connection (copying through the locked connection never finishes) |
| — | Rule 6 hit text shows an integer-valued battery as `15%` instead of `15.0%` | Telemetry stores battery as REAL; without this the stored scripted mission's text differed from the session pipeline (D5 parity) |
| — | `aegis-api --host` passes the bind address to the app as `AEGIS_API_HOST` | So the localhost-only analysis write (D8) is also left out when the CLI flag, not the environment, binds a non-loopback address |
| 1.2: an optional `RuleHit.basis` filled by the engine | The engine only stamps `RuleHit.sighting_index` (excluded from equality); `domain/security_rules/basis.py` `rule_basis()` derives the basis from the same inputs | Keeps rule outputs and existing rule tests unchanged; the basis is built once, at analysis time |
| — | Rule-basis fact for rule 6 is named `evaluated_at` | The value is the frame time the rule evaluated, not a telemetry report time |
