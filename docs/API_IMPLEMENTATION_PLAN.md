# REST API implementation plan (FastAPI, `/api/v1`)

Audit date: 2026-12-08. Baseline before any change: **310 tests passed, ruff clean,
mypy clean (66 files)**.

> **Status: implemented (2026-12-08).** The reference for the result is [API.md](API.md).
> Clarification found while testing: `POST /missions/{id}/fail` also works on a CREATED
> mission, because the existing domain lifecycle allows aborting a mission that never
> started. The API documents this rather than changing the invariant.

## 1. What exists (verified, not assumed)

| Item | Finding |
|---|---|
| Python / packaging | Python 3.13 venv, `requires-python >=3.11`, setuptools, editable install. Extras: `dev`. Comment in `pyproject.toml` reserves an extra for the HTTP API |
| Installed | `pydantic 2.14`, `starlette 1.10` and `uvicorn 0.55` (pulled in by Streamlit, **not declared**). **FastAPI and httpx are not installed** |
| Configuration | `core/config.Settings.from_env()` reads `AEGIS_*` variables only; validated; frozen dataclass |
| Logging | `core/logging.configure_logging(level)`, `key=value` extras |
| Container | `bootstrap/container.build_video_intelligence(settings, database_path) -> VideoIntelligence` with `.ingestion: MissionIngestion`, `.queries: MissionQueries`, `.settings`, `.database_path`, `.is_persistent`, `.load_demo_mission()`, `.remove_demo_mission()`, `.close()` |
| DB lifecycle | One `SQLiteDatabase` per `VideoIntelligence`: `check_same_thread=False`, RLock around every statement, `BEGIN IMMEDIATE` writes, foreign keys on, migrations on open (`user_version` 2). Safe to share across FastAPI's worker threads |
| Pagination | `core/pagination.Page[T](items, total, limit, offset, has_more)`, `check_page`: limit 1–1000, offset ≥ 0 |
| Auth | **None exists.** No users, roles or tokens anywhere in the codebase |
| Git | Repository initialised, no commits, everything untracked. A local `data/aegis.db` exists (user data; tests must not touch it) |

### Application contracts the API will call

`MissionIngestion` (`application/video.py`)

| Method | Returns | Raises |
|---|---|---|
| `create_mission(mission: VideoMission)` | `IngestResult(record_id, outcome INSERTED\|DUPLICATE)` | `InvalidStateTransitionError` (not CREATED), `ConflictingRecordError` |
| `start_mission(mission_id, at)` | `VideoMission` | `RecordNotFoundError`, `InvalidStateTransitionError`, `ConcurrentUpdateError`, pydantic `ValidationError` (re-validation) |
| `complete_mission(mission_id, at)` | `VideoMission` | the above + `InvalidFrameError` (end before last frame) |
| `fail_mission(mission_id, at, reason)` | `VideoMission` | same as complete |
| `correlate_mission(mission_id, tolerance)` | `CorrelationReport(mission_id, tolerance_seconds, counts, location_conflicts, .frames)` | `RecordNotFoundError` |
| `ingest_frame`, `ingest_telemetry`, `import_recording`, `remove_simulated_mission` | (not exposed over HTTP in this step, see §6) | |

`MissionQueries` (`application/video_queries.py`)

| Method | Returns |
|---|---|
| `list_missions(limit, offset)` | `Page[VideoMission]` |
| `get_mission(mission_id)` | `MissionSummary(mission, telemetry_count, correlation_counts)` or `None` |
| `get_frame(frame_id)` | `FrameView(frame, link)` or `None` |
| `search_frames(mission_id, start, end, location_id, text, limit, offset)` | `Page[FrameView]` (text = case-insensitive substring of the description) |
| `telemetry(mission_id, start, end, limit, offset)` | `Page[TelemetryRecord]` |
| `timeline(mission_id, limit, offset)` | `MissionTimeline(summary, entries, frames_total, frames_offset, has_more_frames)` |

### Gaps found, and the fix (in the owning layer, not in routes)

1. **Unknown mission** — `search_frames` and `telemetry` return an empty page for a
   mission that does not exist; `timeline` raises the generic `RecordNotFoundError`.
   → add `MissionNotFoundError(RecordNotFoundError)` in `core/exceptions.py`; the
   application raises it for an unknown mission in every mission-scoped call.
2. **Database unavailable** — `sqlite3.OperationalError` (locked, unreadable) escapes
   infrastructure, and interfaces may not import `sqlite3` (architecture test).
   → `SQLiteDatabase` translates it into `DatabaseUnavailableError(AegisError)`.
3. **Readiness** — add `VideoIntelligence.check_database() -> bool` (`SELECT 1`).
4. **API settings** — add `api_host`, `api_port`, `api_cors_origins` to `Settings`.

No schema change. No change to any domain invariant.

## 2. Endpoints

| Method | Path | Service call | Success |
|---|---|---|---|
| GET | `/api/v1/health` | `check_database()` | 200, or 503 if the database is unavailable |
| GET | `/api/v1/health/live` | — (process liveness) | 200 |
| GET | `/api/v1/missions` | `list_missions` | 200 page |
| POST | `/api/v1/missions` | `create_mission` | 201 created; 200 identical replay |
| GET | `/api/v1/missions/{mission_id}` | `get_mission` | 200 |
| POST | `/api/v1/missions/{mission_id}/start` | `start_mission` | 200 |
| POST | `/api/v1/missions/{mission_id}/complete` | `complete_mission` | 200 |
| POST | `/api/v1/missions/{mission_id}/fail` | `fail_mission` | 200 |
| GET | `/api/v1/missions/{mission_id}/frames` | `search_frames` (location, start/end time, text) | 200 page |
| GET | `/api/v1/missions/{mission_id}/frames/search` | `search_frames` with required `q` | 200 page |
| GET | `/api/v1/frames/{frame_id}` | `get_frame` | 200 |
| GET | `/api/v1/missions/{mission_id}/telemetry` | `telemetry` | 200 page |
| GET | `/api/v1/missions/{mission_id}/timeline` | `timeline` | 200 |
| GET | `/api/v1/missions/{mission_id}/correlations` | `search_frames` (each `FrameView.link`) | 200 page |
| POST | `/api/v1/missions/{mission_id}/correlate` | `correlate_mission(settings.telemetry_tolerance)` | 200 report |

`/frames/search` is the same query as `/frames?search=`, with the text required. It is
kept because consumers asked for a search route; both call the same service method.

## 3. Schemas (`interfaces/api/schemas/`)

Explicit Pydantic response models, built from domain objects by mapping functions,
never by serialising domain objects or rows directly.

- Requests: `MissionCreate` (`mission_id` required: identity is supplied by the caller,
  never generated), `MissionStart {started_at}`, `MissionComplete {ended_at}`,
  `MissionFail {ended_at, reason}`. `extra="forbid"`. Times use the domain `SiteTime`
  type, so timezone-aware values are rejected with 422 (the same rule as the domain).
  `simulated` cannot be set over HTTP: API-created missions are real records.
- Responses: `MissionResponse`, `MissionDetail`, `FrameResponse`, `TelemetryResponse`,
  `CorrelationResponse`, `FrameCorrelation`, `TimelineResponse`, `CorrelationRunResponse`,
  `HealthResponse`, `ErrorResponse`.
- Pages: `{"items": [...], "pagination": {"page", "page_size", "total_items", "total_pages"}}`.
  `page` ≥ 1, `page_size` 1–100 (default 20). Converted to the existing `limit`/`offset`.
- Timestamps: event times are **naive site-local ISO 8601 without an offset**, documented
  on every field. Nothing is converted to or labelled as UTC. `correlated_at` is a
  system time in UTC and is documented as such.

## 4. Wiring

- `create_app(settings=None) -> FastAPI` factory; `app = create_app()` module attribute for
  `uvicorn aegis.interfaces.api.app:app`.
- Lifespan opens ONE `VideoIntelligence` (one connection) via
  `bootstrap.build_video_intelligence(settings)` and closes it on shutdown. Sync
  endpoints run in FastAPI's thread pool; the store's RLock serialises access.
- Dependencies (`dependencies.py`): `get_store`, `get_queries`, `get_ingestion`,
  `get_settings`. Routers never import infrastructure (enforced by the existing
  architecture test).
- `AEGIS_DATABASE_PATH` is the database for both Streamlit and the API.
  `:memory:` is refused when `AEGIS_ENV=production` and logged as a warning otherwise
  (health reports `persistent: false`). There is no silent fallback.
- If the database cannot be opened at startup, the API still starts (liveness works),
  health returns 503 and every data endpoint returns 503 `DATABASE_UNAVAILABLE`.

## 5. Errors

One shape everywhere: `{"error": {"code", "message", "details"}}`.

| Source | Status | Code |
|---|---|---|
| `MissionNotFoundError` | 404 | `MISSION_NOT_FOUND` |
| frame lookup returned nothing | 404 | `FRAME_NOT_FOUND` |
| other `RecordNotFoundError` | 404 | `RECORD_NOT_FOUND` |
| unknown route | 404 | `NOT_FOUND` |
| wrong method | 405 | `METHOD_NOT_ALLOWED` |
| `InvalidStateTransitionError` | 409 | `INVALID_STATE_TRANSITION` |
| `InvalidFrameError` | 409 | `INVALID_FRAME` |
| `ConflictingRecordError` | 409 | `CONFLICTING_RECORD` |
| `DuplicateRecordError` | 409 | `DUPLICATE_RECORD` |
| `ConcurrentUpdateError` | 409 | `CONCURRENT_UPDATE` |
| `ProtectedRecordError` | 409 | `PROTECTED_RECORD` |
| request validation, domain `ValidationError` | 422 | `VALIDATION_ERROR` (details: field + message, no input echo) |
| reversed time range | 422 | `INVALID_TIME_RANGE` |
| `DataIntegrityError` | 500 | `DATA_INTEGRITY_ERROR` (logged) |
| `DatabaseUnavailableError`, store not open | 503 | `DATABASE_UNAVAILABLE` |
| anything else | 500 | `INTERNAL_ERROR` (generic message; logged with a request ID) |

AEGIS exception messages are written to be operator-safe; no SQL, path or trace is
ever placed in a response. Every response carries `X-Request-ID`.

## 6. Out of scope for this step (deliberately)

- Frame and telemetry **ingestion** endpoints, and any delete endpoint. The demo is
  loaded and reset with `scripts/load_demo_mission.py`; no HTTP demo-reset exists.
- Authentication. None exists in AEGIS; the API is not authenticated and binds to
  `127.0.0.1` by default. See `docs/SECURITY.md`.

## 7. Tests (`tests/api/`)

TestClient against temporary file-backed SQLite (never `data/aegis.db`), with the real
application services, no mocks: health (ok, degraded 503, production + memory refused),
missions (list, paging, get, 404, create 201/200/409/422, start, complete, fail, invalid
transition), frames (list, paging, get, 404, text, location, time, reversed range,
aware timestamp), telemetry (range), timeline, correlations, correlate, reliability
(configured path used, survives restart, no overwrite, shared with the dashboard's
store), errors (shape, no internals leaked, request ID), OpenAPI (routes, tags, schemas),
and the Postman collection (valid JSON, every request matches an OpenAPI route).

## 8. Files

Create: `src/aegis/interfaces/api/{__init__,app,dependencies,errors}.py`,
`schemas/{__init__,common,missions,frames,telemetry}.py`,
`routers/{__init__,health,missions,frames,telemetry}.py`, `tests/api/*`,
`docs/postman/AEGIS_API.postman_collection.json`.
Modify: `pyproject.toml` (extra `api`, `httpx` in dev, `aegis-api` script),
`core/config.py`, `core/exceptions.py`, `application/video.py`,
`application/video_queries.py`, `infrastructure/database/sqlite/database.py`,
`bootstrap/container.py`, `main.py`, `.env.example`, `README.md`, `docs/*`.

## 9. Risks and decisions

- **Shared SQLite file**: Streamlit and the API each open their own connection; SQLite's
  file lock plus `busy_timeout` (5 s) serialises writers. Fine for a local deployment,
  not for many concurrent writers (PostgreSQL is the planned path).
- **One connection per API process**: every request is serialised by the RLock. Simple
  and correct for SQLite; throughput is bounded. Run one worker.
- **Idempotent create returns 200** for an identical replay, so clients can retry safely.
- **No auth**: binding to localhost and restrictive CORS are the only boundary. Must not
  be exposed publicly before authentication, authorisation and audit exist.
