# AEGIS REST API (v1)

A FastAPI layer over the existing application services (`MissionIngestion`,
`MissionQueries`, and since Phase 1 `EvidenceService` and `MissionAnalysis`). It adds no
business rules. The routers translate HTTP into
use-case calls and translate results and errors back.

> **What it is and is not.** The API serves *stored* missions, frames and telemetry.
> No drone, camera or video stream is connected. Frame `description` is text supplied
> with the frame (simulated perception), not computer vision. Frame search is plain-text
> substring search, not object detection. The demo mission `AEGIS-DEMO-001` is generated
> data (`"simulated": true`).
>
> **Security analysis is deterministic.** `POST /missions/{id}/analysis` runs the keyword
> reader over the frame TEXT, the security rules and the incident correlation engine. No
> language model, no agent and no computer vision is involved; every response states this in
> `provenance` (`perception_modality: TEXT_DESCRIPTION`, `perception_method: keyword`) and
> `limitations`.
>
> **The AI analyst is the one language-model feature.** `POST /missions/{id}/analyst/questions`
> sends a question to the configured model (Ollama, or Groq with Gemini as fallback), which calls
> read-only evidence tools; AEGIS runs the tools and validates every evidence ID the model cites.
> It needs the operator API key (or, without keys, a loopback-bound API), and answers
> `503 LLM_UNAVAILABLE` when no model is available. See
> [AI_AGENT_ARCHITECTURE.md](AI_AGENT_ARCHITECTURE.md).
>
> **Authentication: API keys.** With `AEGIS_API_KEY` set, every route except `/api/v1/health`
> and `/api/v1/health/live` needs `Authorization: Bearer <key>` (below). Without keys the API is
> unauthenticated: keep it on `127.0.0.1` (the default). `AEGIS_ENV=production` on any other
> address refuses to start without a key. See [SECURITY.md](SECURITY.md#http-api).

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
| `AEGIS_API_HOST` | `127.0.0.1` | Bind address. Without `AEGIS_API_KEY`, keep it on localhost |
| `AEGIS_API_KEY` | *(unset: no authentication)* | Operator key, at least 32 characters, no spaces: every operation. Generate with `python -c "import secrets; print(secrets.token_urlsafe(32))"` |
| `AEGIS_API_READ_KEY` | *(unset)* | Optional read-only key (GET/HEAD only); needs `AEGIS_API_KEY` and must differ from it |
| `AEGIS_API_RATE_LIMIT_PER_MINUTE` | `120` | Requests per key per sliding minute (when keys are set) |
| `AEGIS_API_ANALYST_RATE_LIMIT_PER_MINUTE` | `6` | Analyst questions and resumes per key per sliding minute |
| `AEGIS_API_PORT` | `8000` | TCP port (1–65535) |
| `AEGIS_API_CORS_ORIGINS` | *(empty: no CORS)* | Comma-separated exact origins, e.g. `http://localhost:3000`. `*` is refused |
| `AEGIS_TELEMETRY_TOLERANCE_SECONDS` | `10` | Tolerance used by `POST /correlate` |
| `AEGIS_ENV` | `development` | `production` requires persistent storage (Turso or a database file), and `AEGIS_API_KEY` on a non-loopback host |
| `AEGIS_LOG_LEVEL` | `INFO` | Also used for uvicorn |

Invalid values stop start-up with a `ConfigurationError` that names the variable.

## Conventions

**Base path**: `/api/v1`. Bodies are JSON.

**Authentication** (when `AEGIS_API_KEY` is set): send `Authorization: Bearer <key>`.

| Caller | Allowed |
|---|---|
| no key / wrong key | `/api/v1/health`, `/api/v1/health/live`, `/docs`, `/redoc`, `/openapi.json`; everything else `401 UNAUTHORIZED` |
| read key (`AEGIS_API_READ_KEY`) | GET/HEAD routes; any other method `403 FORBIDDEN` |
| operator key (`AEGIS_API_KEY`) | every route |

Over a rate limit the answer is `429 RATE_LIMITED` with `Retry-After` (seconds). Keys are
never logged; logs show a 12-character fingerprint. The OpenAPI document declares no security
scheme, so Swagger UI's "Try it out" sends no key: use curl, PowerShell or Postman.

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
| GET | `/api/v1/missions/{mission_id}/analysis` | Stored analysis: version, fingerprints, counts, provenance, limitations | 200 |
| POST | `/api/v1/missions/{mission_id}/analysis` | Analyse a finished, correlated mission. **Operator key** (or localhost without keys, below) | 201 (new) / 200 (identical) |
| GET | `/api/v1/missions/{mission_id}/incidents` | Stored incidents with review status; filters `min_level`, `auto_status` | 200 |
| GET | `/api/v1/incidents/{incident_id}` | Incident dossier: hits, basis, frames, detections, telemetry, notifications, review; `max_frames` | 200 |
| GET | `/api/v1/incidents/{incident_id}/review` | Human review, notes and audit trail (read-only) | 200 |
| GET | `/api/v1/missions/{mission_id}/events` | Derived event timeline; filters `kind` (repeatable), `start_time`, `end_time` | 200 |
| GET | `/api/v1/frames/{frame_id}/evidence` | One frame's detections, hits, basis, incidents and notifications | 200 |
| GET | `/api/v1/evidence/{evidence_id}` | Resolve any evidence ID to its stored record | 200 |
| GET | `/api/v1/analyst/status` | Probe the configured language model: reachable, installed, tool calling. **Operator key** | 200 |
| POST | `/api/v1/missions/{mission_id}/analyst/questions` | Ask the AI analyst; body `{"question", "conversation"?}`. **Operator key** | 200 |
| POST | `/api/v1/missions/{mission_id}/analyst/investigations/{investigation_id}/resume` | Finish an interrupted investigation from its kept evidence, without re-running tools. **Operator key** | 200 |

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

### Security analysis and evidence (Phase 1)

- **Evidence IDs** are stable and derived from the records: frame `<mission>-F000123`,
  telemetry `<mission>-T000045`, detection `<frame>-D01`, rule hit `<frame>-H01`, incident
  `<mission>-I001`, notification `<incident>-N01`, audit entry `AUD-<n>`. `OBS-n` and `INC-n`
  are dashboard-session references; they are never persisted and the resolver answers
  `404 SESSION_SCOPED_EVIDENCE`.
- **The resolver never guesses.** An ID that names more than one stored record (possible only
  for mission IDs created before Phase 1) is `409 AMBIGUOUS_EVIDENCE_ID`, with every reading in
  `details.candidates` (`kind`, `mission_id`).
- **Analysis is idempotent.** Only COMPLETED or FAILED missions whose frames all have an
  up-to-date correlation are analysed (`409 MISSION_NOT_READY` otherwise). Repeating the POST
  with the same settings and evidence returns 200 `UNCHANGED` and writes nothing. Different
  settings, evidence or analysis version is `409 CONFLICTING_RECORD`; the stored analysis is kept.
- **Who may analyse (D8).** With API keys, `POST /missions/{id}/analysis` needs the operator
  key (`403 FORBIDDEN` for the read key). Without keys it exists only when `AEGIS_API_HOST` (or
  `aegis-api --host`) is a loopback address (`127.0.0.0/8`, `::1`, `localhost`); otherwise it is
  absent from the app and from OpenAPI (405), and it refuses any client whose address is not
  loopback with `403 LOCALHOST_ONLY`. There are no review write endpoints: review changes are
  made in the dashboard.
- **Analysis versions.** Version 2 stores the notifications and the basis of every rule hit
  (detection, telemetry or history facts). A version 1 analysis is served unchanged with a
  limitation note and has no notifications or basis.
- **Events are derived**, never stored: mission start/end, frames, detections, rule hits,
  incidents opened/closed, notifications and review actions, in causal order. `start_time` is
  inclusive and `end_time` **exclusive**. Review actions carry only a UTC `recorded_at`, so a time
  filter leaves them out.
- **Dossier.** `allowed_ids` lists exactly the evidence IDs the dossier contains (plus every hit
  ID of the incident, also when `truncated`); `fingerprint` is a SHA-256 of the dossier content,
  identical for identical stored evidence.
- **Levels** are names: `LOW` < `MEDIUM` < `HIGH` < `CRITICAL`.

### AI analyst

- **What it does.** The model receives the question, the mission summary and nine read-only
  tools (`search_frames`, `get_frame_details`, `get_mission_details`, `search_telemetry`,
  `get_mission_timeline`, `get_correlated_evidence`, `search_incidents`, `get_incident_details`,
  `get_mission_summary`). AEGIS executes the calls the model makes, through `EvidenceService` and
  `MissionQueries`: at most 4 rounds and 8 executions per question, at most 10 results per search.
  The model never reads the database.
- **The answer** (`response`) has `answer`, `summary`, `findings` (title, explanation, severity,
  `severity_basis`, `model_severity`, `incident_ids`, occurred_at, evidence_ids, and `evidence`:
  the stored records behind those IDs), `incidents` (stored records), `evidence_ids`,
  `retrieved_evidence`, `recommendations`, `recommendations_scope`, `tools_used`, `tool_trace`,
  `limitations`, `notices`, `confidence`, `model_confidence`, `confidence_label`,
  `confidence_basis`, `status`, `resumable`, `investigation_id`, `conversation_id`, `simulated`,
  `model`, `final_answer_provider`, `model_calls`, `rounds`, `duration_ms` and
  `removed_citations`. Fields added on 2026-12-10 all have defaults; existing fields keep their
  meaning except `confidence` (next point).
- **Evidence descriptions.** Each item in `evidence` and `retrieved_evidence` has `kind`, a
  `summary` written from the stored record (values, what was not recorded, how a telemetry
  reading was matched to its frame), `origin` (`STORED_RECORD` or `AUTOMATED_ANALYSIS`) and
  `details` (the structured values).
- **Confidence is calibrated by AEGIS.** `model_confidence` is what the model said;
  `confidence` is capped by rules and `confidence_basis` lists the caps applied: no findings
  0.5, simulated data 0.7, telemetry-only findings 0.5, an incomplete investigation 0.6, no
  tool used 0.4, and at most `max(0.5, 0.9 - 0.05 x the model's stated limitations)`. `confidence_label` is LOW
  below 0.4, MODERATE below 0.75, else HIGH. Before 2026-12-10 `confidence` was the model's
  own number.
- **Severity comes from stored records.** A finding citing an incident takes the incident's
  level, one citing rule hits takes the highest hit level (`severity_basis` says which); only
  otherwise is the model's level used, capped at MEDIUM for observations and INFO for
  telemetry. `model_severity` keeps what the model said.
- **Status.** `COMPLETE`; `NO_VALID_ANSWER` (the model's final answer failed validation twice:
  the gathered evidence is returned, `resumable: true`); or, as an error, `INTERRUPTED`.
- **Interrupted investigations.** If every model provider fails *after* tools ran, the answer is
  `503 LLM_UNAVAILABLE` with `Retry-After` and `details` `{investigation_id, resumable,
  partial_response}`: the evidence gathered so far is returned, not lost. Within 30 minutes,
  `POST .../analyst/investigations/{investigation_id}/resume` on the same mission writes the
  answer from that evidence without re-running tools. A kept investigation is taken by the
  resume (single use; kept again only if the resume is interrupted or ends `NO_VALID_ANSWER`);
  an unknown, expired, already resumed or other-mission ID is `404 INVESTIGATION_NOT_FOUND`.
  Pending investigations live in the API process memory: a restart (or a Render Free sleep)
  loses them.
- **Provider fallback.** With `AEGIS_LLM_PROVIDER=groq` and `GEMINI_API_KEY` set, a rate-limited
  or unavailable Groq is skipped for a cooldown and the request goes to Gemini; `notices` and
  `model_calls` say which provider answered each stage.
- **Citations are checked.** A cited ID must have been returned by a tool in this question, or
  in an earlier turn and re-verified now. Anything else is removed (from findings and from the
  text) and listed in `removed_citations`; a finding left with no evidence is dropped. A finding
  time that matches no retrieved record is replaced by the cited record's time.
- **Follow-ups.** Send the returned `conversation` back with the next question. Earlier IDs are
  re-checked against the database each turn, so an edited conversation cannot add citations.
- **Nothing is written.** The analyst only reads evidence.
- **Who may ask.** With API keys, the analyst routes need the operator key and are limited to
  `AEGIS_API_ANALYST_RATE_LIMIT_PER_MINUTE` questions per key. Without keys they exist only on a
  loopback-bound API and refuse other clients (`403 LOCALHOST_ONLY`): every question spends
  model compute.
- **Slow on CPU.** One question makes 2 to 6 model requests. On a CPU-only laptop the four
  demonstration questions took 226 to 369 s each with `ministral-3:3b` (see
  [DEMO_SCENARIOS.md](DEMO_SCENARIOS.md)); set `AEGIS_LLM_TIMEOUT_SECONDS` (per request)
  accordingly.

## Error codes

| HTTP | `code` | When |
|---|---|---|
| 404 | `MISSION_NOT_FOUND` | The mission ID does not exist |
| 404 | `FRAME_NOT_FOUND` | The frame ID does not exist |
| 404 | `RECORD_NOT_FOUND` | Another referenced record does not exist |
| 404 | `ANALYSIS_NOT_FOUND` | The mission exists but has not been analysed |
| 404 | `EVIDENCE_NOT_FOUND` | No stored evidence has this ID (incident, frame evidence, resolver) |
| 404 | `SESSION_SCOPED_EVIDENCE` | `OBS-n` / `INC-n`: a dashboard-session reference, never persisted |
| 401 | `UNAUTHORIZED` | API keys are configured and the request has no valid `Authorization: Bearer` key |
| 403 | `FORBIDDEN` | The read-only key was used for a write, the analysis POST or the AI analyst |
| 403 | `LOCALHOST_ONLY` | Without API keys: the analysis POST or an AI analyst route was called from another machine |
| 404 | `INVESTIGATION_NOT_FOUND` | Resume: no pending investigation with this ID for this mission (unknown, expired, already resumed, or lost on restart) |
| 429 | `RATE_LIMITED` | Too many requests for this key, analyst questions, or failed authentications. Retry after `Retry-After` seconds |
| 409 | `AMBIGUOUS_EVIDENCE_ID` | The ID names more than one stored record; `details.candidates` lists them |
| 409 | `MISSION_NOT_READY` | The mission is not finished, or its correlation is missing or out of date |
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
| 503 | `LLM_UNAVAILABLE` | The AI analyst is disabled (`AEGIS_LLM_PROVIDER=none`), or every model provider is unreachable, rate limited, not installed or timed out. The message says which. `Retry-After` is set; an investigation interrupted after tools ran carries `details.investigation_id`, `resumable` and `partial_response` |
| 502 | `LLM_BAD_RESPONSE` | The model endpoint returned something that is not a usable reply |

500 and 503 database messages are fixed strings. LLM messages name the endpoint, model and
timeout, never the API key or the prompt. SQL, file paths, stack traces, environment
values and secrets are never included in responses.

## Examples (PowerShell)

```powershell
$api = "http://127.0.0.1:8000/api/v1"
Invoke-RestMethod "$api/health"
# With AEGIS_API_KEY set, add -Headers $auth to every other call:
# $auth = @{ Authorization = "Bearer $env:AEGIS_API_KEY" }
Invoke-RestMethod "$api/missions/AEGIS-DEMO-001"
Invoke-RestMethod "$api/missions/AEGIS-DEMO-001/frames?location=Zone%20C&page_size=5"
Invoke-RestMethod "$api/missions/AEGIS-DEMO-001/frames/search?q=white%20van"
Invoke-RestMethod "$api/frames/AEGIS-DEMO-001-F012811"

# Security analysis and evidence (the POST needs the operator key, or this machine without keys)
Invoke-RestMethod "$api/missions/AEGIS-DEMO-001/analysis" -Method Post
Invoke-RestMethod "$api/missions/AEGIS-DEMO-001/incidents?min_level=HIGH"
Invoke-RestMethod "$api/incidents/AEGIS-DEMO-001-I002"
Invoke-RestMethod "$api/missions/AEGIS-DEMO-001/events?kind=RULE_HIT&kind=NOTIFICATION"
Invoke-RestMethod "$api/evidence/AEGIS-DEMO-001-I002-N01"

# AI analyst (operator key, or this machine without keys; Ollama on a CPU can take minutes)
Invoke-RestMethod "$api/analyst/status"
$q = @{ question = "Investigate Gate A. What happened there, when, and how serious was it?" } | ConvertTo-Json
$a = Invoke-RestMethod "$api/missions/AEGIS-DEMO-001/analyst/questions" -Method Post -Body $q `
    -ContentType "application/json" -TimeoutSec 1800
$a.response.findings
$q2 = @{ question = "Which evidence supports your most serious finding?"; conversation = $a.conversation } |
    ConvertTo-Json -Depth 10
Invoke-RestMethod "$api/missions/AEGIS-DEMO-001/analyst/questions" -Method Post -Body $q2 `
    -ContentType "application/json" -TimeoutSec 1800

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
5. Run the *Analysis* folder before *Incidents* and *Evidence*: "List incidents" stores
   `incident_id`, and "Incident dossier" stores `hit_id` and `evidence_frame_id`.
6. The *AI Analyst* folder needs Ollama running with the configured model. A question can take
   minutes on a CPU: raise Postman's request timeout (Settings → General → Request timeout).

Each request has tests for the status code and response shape. A test
(`tests/api/test_openapi.py`) checks that every request in the collection matches a
real OpenAPI operation and query parameters, and that scripts only read fields the API
returns.

## Implementation map

| Module | Role |
|---|---|
| `interfaces/api/app.py` | `create_app(settings)`, lifespan (one mission store per process), CORS, request IDs |
| `interfaces/api/dependencies.py` | Providers for settings, `MissionQueries`, `MissionIngestion`, `EvidenceService`, `MissionAnalysis`, the chat model and the analyst; the loopback-client check |
| `interfaces/api/errors.py` | Exception → status/code mapping and the error envelope |
| `interfaces/api/routers/` | `health`, `missions`, `frames`, `telemetry`, `analysis` (read router + loopback-only write router), `incidents`, `evidence`, `analyst` (loopback-only) |
| `interfaces/api/schemas/` | Request/response models; `common.py` holds pagination, time filters, ID patterns; `evidence.py` the Phase 1 evidence responses |
| `main.py` | `aegis-api` console command (`run_api`) |
