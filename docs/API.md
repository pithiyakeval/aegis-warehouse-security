# AEGIS REST API (v1)

A FastAPI layer over the existing mission-store use cases (`MissionIngestion`,
`MissionQueries`). It adds no business rules. The routers translate HTTP into
use-case calls and translate results and errors back.

> **What it is and is not.** The API serves *stored* missions, frames and telemetry.
> No drone, camera or video stream is connected. Frame `description` is text supplied
> with the frame (simulated perception), not computer vision. Frame search is plain-text
> substring search, not object detection. The demo mission `AEGIS-DEMO-001` is generated
> data (`"simulated": true`).
>
> **There is no authentication.** Run it on `127.0.0.1` only (the default). See
> [SECURITY.md](SECURITY.md#http-api).

## Run (Windows PowerShell)

```powershell
$env:AEGIS_DATABASE_PATH = "data\aegis.db"   # the same file the dashboard uses
python scripts\load_demo_mission.py         # optional: load the simulated demo mission
aegis-api                                   # http://127.0.0.1:8000  (Ctrl+C to stop)
aegis-api --port 8010                       # override host/port for one run
```

Equivalent without the console script:

```powershell
uvicorn aegis.interfaces.api.app:app --host 127.0.0.1 --port 8000
```

Interactive documentation: <http://127.0.0.1:8000/docs> (Swagger UI),
<http://127.0.0.1:8000/redoc>, and the raw contract at <http://127.0.0.1:8000/openapi.json>.

The API and the dashboard are separate processes. Both open `AEGIS_DATABASE_PATH`,
so a mission created through the API appears in the dashboard and the other way
round. SQLite serialises their writes. If `AEGIS_DATABASE_PATH` is not set, the API
uses an in-memory database that is lost on exit and logs a warning. With
`AEGIS_ENV=production` it refuses to start without a file.

### Configuration

| Variable | Default | Meaning |
|---|---|---|
| `AEGIS_DATABASE_PATH` | `:memory:` | SQLite file shared with the dashboard |
| `AEGIS_API_HOST` | `127.0.0.1` | Bind address. Keep it on localhost: there is no authentication |
| `AEGIS_API_PORT` | `8000` | TCP port (1–65535) |
| `AEGIS_API_CORS_ORIGINS` | *(empty: no CORS)* | Comma-separated exact origins, e.g. `http://localhost:3000`. `*` is refused |
| `AEGIS_TELEMETRY_TOLERANCE_SECONDS` | `10` | Tolerance used by `POST /correlate` |
| `AEGIS_ENV` | `development` | `production` requires a database file |
| `AEGIS_LOG_LEVEL` | `INFO` | Also used for uvicorn |

Invalid values stop start-up with a `ConfigurationError` that names the variable.

## Conventions

**Base path**: `/api/v1`. Bodies are JSON.

**Timestamps.** Event times (`started_at`, `ended_at`, frame and telemetry `timestamp`,
and the `start_time` / `end_time` filters) are **site-local ISO 8601 without a UTC
offset**, e.g. `2026-12-08T00:30:00`. AEGIS records the local time of the monitored site
and never converts or assumes a timezone. A value with an offset (`Z`, `+05:30`) is
rejected with `422 VALIDATION_ERROR` rather than silently converted. The only system
time is `correlated_at`, which is UTC.

**Pagination.** List endpoints accept `page` (from 1) and `page_size` (1–100, default 20)
and return:

```json
{"items": [ ... ], "pagination": {"page": 1, "page_size": 20, "total_items": 24, "total_pages": 2}}
```

A page past the end returns `"items": []` with the correct totals.

**Identifiers.** Mission IDs are 1–64 characters: letters, digits, `.`, `_`, `-`,
starting with a letter or digit. Frame IDs are derived, `<mission_id>-F<number>`
(e.g. `AEGIS-DEMO-001-F012811`), and stay stable across re-ingestion. Malformed IDs are
rejected with 422 before any lookup.

**Request ID.** Every response carries `X-Request-ID`. Quote it when reporting a problem.
It appears in the server log next to the failure.

**Errors.** Every error has the same shape. `details` is `null` or a list of
`{field, message}` for validation errors. Rejected input is never echoed back.

```json
{"error": {"code": "MISSION_NOT_FOUND", "message": "Mission NOPE does not exist.", "details": null}}
```

## Endpoints

| Method | Path | Purpose | Success |
|---|---|---|---|
| GET | `/api/v1/health` | Readiness: the database answers a query | 200 / 503 |
| GET | `/api/v1/health/live` | Liveness: the process is serving | 200 |
| GET | `/api/v1/missions` | List missions (paginated) | 200 |
| POST | `/api/v1/missions` | Create a mission | 201 (new) / 200 (identical retry) |
| GET | `/api/v1/missions/{mission_id}` | Mission with frame/telemetry counts and correlation summary | 200 |
| POST | `/api/v1/missions/{mission_id}/start` | CREATED → PROCESSING, body `{"started_at"}` | 200 |
| POST | `/api/v1/missions/{mission_id}/complete` | PROCESSING → COMPLETED, body `{"ended_at"}` | 200 |
| POST | `/api/v1/missions/{mission_id}/fail` | CREATED or PROCESSING → FAILED, body `{"ended_at", "reason"}` | 200 |
| GET | `/api/v1/missions/{mission_id}/frames` | Frames in time order; filters `start_time`, `end_time`, `location`, `search` | 200 |
| GET | `/api/v1/missions/{mission_id}/frames/search` | Same with `q` (required) as the description text | 200 |
| GET | `/api/v1/frames/{frame_id}` | One frame with its stored telemetry match | 200 |
| GET | `/api/v1/missions/{mission_id}/telemetry` | Telemetry in sequence; filters `start_time`, `end_time` | 200 |
| GET | `/api/v1/missions/{mission_id}/timeline` | Start, frames (paginated), end | 200 |
| GET | `/api/v1/missions/{mission_id}/correlations` | Each frame's stored telemetry match | 200 |
| POST | `/api/v1/missions/{mission_id}/correlate` | Re-run correlation with the configured tolerance | 200 |

Notes:

- **Create is idempotent.** Repeating an identical create returns 200 with the stored
  mission. The same ID with different details is `409 CONFLICTING_RECORD`, and the
  stored mission is not changed. `simulated` cannot be set through the API.
- **Lifecycle retries.** Repeating `start` with the same `started_at` returns 200.
  Any transition the lifecycle forbids is `409 INVALID_STATE_TRANSITION`, and an end
  time before the start time is `422`.
- **Correlation quality** is `EXACT`, `APPROXIMATE` (within tolerance) or `MISSING`
  (no telemetry within tolerance: AEGIS does not guess a position). `correlation: null`
  means correlation has not been run for that frame yet.
- **No ingestion or delete endpoints.** Frames and telemetry are imported by the
  application (the demo loader today). There is deliberately no delete endpoint. To
  remove the simulated demo mission, use `python scripts\load_demo_mission.py --reset`,
  which refuses to delete real missions.

## Error codes

| HTTP | `code` | When |
|---|---|---|
| 404 | `MISSION_NOT_FOUND` | The mission ID does not exist |
| 404 | `FRAME_NOT_FOUND` | The frame ID does not exist |
| 404 | `RECORD_NOT_FOUND` | Another referenced record does not exist |
| 404 | `NOT_FOUND` | No such route |
| 405 | `METHOD_NOT_ALLOWED` | The route exists but not with this method |
| 409 | `CONFLICTING_RECORD` | The ID already exists with different details; nothing changed |
| 409 | `DUPLICATE_RECORD` | The record already exists |
| 409 | `INVALID_STATE_TRANSITION` | The lifecycle forbids this change (e.g. complete a CREATED mission) |
| 409 | `INVALID_FRAME` | A frame breaks mission sequencing rules |
| 409 | `CONCURRENT_UPDATE` | Someone else changed the record first; reload and retry |
| 409 | `PROTECTED_RECORD` | The record may not be changed or removed this way |
| 422 | `VALIDATION_ERROR` | The request or a domain rule rejected the values (`details` lists fields) |
| 422 | `INVALID_TIME_RANGE` | `end_time` is before `start_time` |
| 422 | `INVALID_TELEMETRY` / `INVALID_INPUT` | Telemetry or other input broke a domain rule |
| 400 | `REQUEST_REJECTED` | Any other rule violation reported by the application |
| 500 | `DATA_INTEGRITY_ERROR` | Stored data failed re-validation; investigate the database |
| 500 | `INTERNAL_ERROR` | Unexpected failure. `details.request_id` matches the server log |
| 503 | `DATABASE_UNAVAILABLE` | The database could not be opened, is busy or locked. Retry after `Retry-After` seconds |

500 and 503 messages are fixed strings. SQL, file paths, stack traces, environment
values and secrets are never included in responses.

## Examples (PowerShell)

```powershell
$api = "http://127.0.0.1:8000/api/v1"
Invoke-RestMethod "$api/health"
Invoke-RestMethod "$api/missions/AEGIS-DEMO-001"
Invoke-RestMethod "$api/missions/AEGIS-DEMO-001/frames?location=Zone%20C&page_size=5"
Invoke-RestMethod "$api/missions/AEGIS-DEMO-001/frames/search?q=white%20van"
Invoke-RestMethod "$api/frames/AEGIS-DEMO-001-F012811"

$body = @{ mission_id = "MSN-2026-12-09-01"; mission_name = "Night patrol"; source_id = "cam-1";
           drone_id = "drone-01"; property_id = "warehouse-1" } | ConvertTo-Json
Invoke-RestMethod "$api/missions" -Method Post -Body $body -ContentType "application/json"
Invoke-RestMethod "$api/missions/MSN-2026-12-09-01/start" -Method Post `
    -Body '{"started_at": "2026-12-09T01:00:00"}' -ContentType "application/json"
```

## Postman

The collection is [`docs/postman/AEGIS_API.postman_collection.json`](postman/AEGIS_API.postman_collection.json)
(Postman v2.1, named **AEGIS API v1**). To use it:

1. Start the API (see above) and load the demo mission.
2. In Postman: **Import** → choose the file.
3. Check the collection variable `base_url` (default `http://127.0.0.1:8000`).
4. Run requests individually, or use **Run collection**. Run the *Video Frames* folder's
   "List frames" before "Get frame": it stores `frame_id`. The create requests generate a
   fresh `new_mission_id` / `failed_mission_id` each run, so they never conflict.

Each request has tests for the status code and response shape. A test
(`tests/api/test_openapi.py`) checks that every request in the collection matches a
real OpenAPI operation and query parameters, and that scripts only read fields the API
returns.

## Implementation map

| Module | Role |
|---|---|
| `interfaces/api/app.py` | `create_app(settings)`, lifespan (one mission store per process), CORS, request IDs |
| `interfaces/api/dependencies.py` | Providers for settings, `MissionQueries`, `MissionIngestion` |
| `interfaces/api/errors.py` | Exception → status/code mapping and the error envelope |
| `interfaces/api/routers/` | `health`, `missions`, `frames`, `telemetry` |
| `interfaces/api/schemas/` | Request/response models; `common.py` holds pagination, time filters, ID patterns |
| `main.py` | `aegis-api` console command (`run_api`) |
