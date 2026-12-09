# Running and deploying AEGIS with the AI analyst

Nothing here has been deployed. This page describes how to run AEGIS locally with Ollama,
and how to prepare a Render deployment of the dashboard.

## Local (development)

Requires Python 3.11+ and [Ollama](https://ollama.com/download).

```powershell
cd warehouse_brain
python -m venv venv
venv\Scripts\Activate.ps1
pip install -e ".[dev]"

ollama pull ministral-3:3b              # once; check: ollama show ministral-3:3b lists "tools"

$env:AEGIS_DATABASE_PATH = "data\aegis.db"
$env:AEGIS_LLM_TIMEOUT_SECONDS = "300"  # a CPU-only laptop needs minutes per question
python scripts\load_demo_mission.py     # simulated demo mission AEGIS-DEMO-001 (once)
python scripts\analyse_mission.py --mission AEGIS-DEMO-001   # deterministic analysis (or the dashboard button)

aegis-dashboard                         # http://localhost:8501 → Intelligence → AI analyst
aegis-api                               # optional: http://127.0.0.1:8000/docs
```

Ollama listens on `http://localhost:11434` by default, which is AEGIS's default
`AEGIS_OLLAMA_BASE_URL`. Leave it bound to localhost.

Check the model from AEGIS's point of view:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/v1/analyst/status   # with aegis-api running
```

Smoke test against the real model (several minutes on a CPU):

```powershell
$env:AEGIS_LIVE_LLM_TESTS = "1"; $env:AEGIS_LLM_TIMEOUT_SECONDS = "300"
python -m pytest -q tests/analyst/test_ollama_live.py
```

## Render (prepared, not deployed)

`render.yaml` in the repository root is a Render Blueprint for **the dashboard only**. The
REST API is not deployed: it has no authentication, and its write and analyst routes exist only
on a loopback address.

### The model must be reachable from Render

A model running on your laptop is not reachable from Render. **Do not expose a local Ollama
(port 11434) to the internet to make it reachable**: it has no authentication. Use one of:

1. **Ollama's hosted API.** Create an API key at ollama.com (Settings → API keys). Set
   `AEGIS_OLLAMA_BASE_URL=https://ollama.com` and `AEGIS_OLLAMA_API_KEY=<key>`. Set
   `AEGIS_OLLAMA_MODEL` to a model the hosted API lists (`https://ollama.com/api/tags`) that
   supports tool calling. Which models are offered, and their limits and prices, are decided by
   Ollama; check before relying on one. AEGIS sends the key as `Authorization: Bearer`, the
   scheme Ollama documents for direct API access.
2. **Your own Ollama server** on a machine with a GPU, behind an HTTPS reverse proxy that
   requires a bearer token (the same `AEGIS_OLLAMA_API_KEY` header).
3. **Groq.** Create an API key at console.groq.com. Set `AEGIS_LLM_PROVIDER=groq` and
   `GROQ_API_KEY=<key>`. `AEGIS_GROQ_MODEL` defaults to `openai/gpt-oss-20b`. Groq has a free
   tier with low per-minute limits (see AI_AGENT_ARCHITECTURE.md, "Groq"); its models, limits
   and prices are decided by Groq, so check them before relying on one. `render.yaml` does not
   list the Groq variables yet; add them in the Render dashboard as secret environment
   variables (or add `sync: false` entries to the blueprint).
4. **Groq with Gemini as automatic fallback.** As 3, plus `GEMINI_API_KEY=<key>` (Google AI
   Studio). `AEGIS_LLM_FALLBACK` defaults to `gemini`. When Groq is rate limited or down, the
   investigation continues on Gemini; the question, mission summary and tool results then also
   go to Google. Gemini's free-tier limits and data terms are Google's; check them first.

For Ollama, AEGIS's status probe asks `/api/tags` and `/api/show`. If a host does not serve
`/api/show`, the dashboard shows "tool calling unverified" and still allows questions. The
first answer's tool trace then shows whether the model really called tools.

What is sent to the endpoint: the system prompt, the question, the mission summary and the
tool results (frame descriptions, telemetry, incidents). It is simulated demo data here; with
real data, check that the provider's data handling is acceptable first.

### Steps

1. Push the repository to GitHub (this has not been done as part of this work).
2. In Render: **New → Blueprint**, select the repository. Render reads `render.yaml`.
3. Enter the `sync: false` values when prompted: `AEGIS_OLLAMA_BASE_URL`,
   `AEGIS_OLLAMA_MODEL`, `AEGIS_OLLAMA_API_KEY`. The key is stored as a Render secret and
   never committed.
4. After the first deploy, open the dashboard: **Video intelligence → Load simulated demo
   mission**, then **AI analyst → Run deterministic security analysis**, then ask.

### Notes

- **Persistent disk.** `AEGIS_DATABASE_PATH=/var/data/aegis.db` lives on a Render disk,
  which needs a paid instance (`plan: starter` in the blueprint). Without a disk, remove the
  `disk` block and set `AEGIS_DATABASE_PATH=:memory:`. Each browser session then starts
  empty, and the demo mission must be loaded per session.
- **Timeout.** The blueprint sets `AEGIS_LLM_TIMEOUT_SECONDS=120`, which suits a hosted
  model. Raise it for a slow self-hosted one.
- **No login.** Anyone with the Render URL can use the dashboard and the analyst. That
  spends model tokens on your key. Share the URL only with reviewers, set a spending limit at
  the provider if it offers one, and revoke the key when the review ends.
- **Health check** is Streamlit's `/_stcore/health`.
- To disable the analyst on a deployment, set `AEGIS_LLM_PROVIDER=none`. The rest of the
  dashboard is unaffected.


## Free persistent storage with Turso

AEGIS can use Turso for the mission, video-frame, telemetry, analysis, evidence, and
incident-review stores. Keep the local SQLite backend for development and tests.

Set these two secrets in the deployment platform (for Streamlit Community Cloud,
use **App settings → Secrets**):

```toml
AEGIS_DATABASE_BACKEND = "turso"
TURSO_DATABASE_URL = "libsql://your-database-region.turso.io"
TURSO_AUTH_TOKEN = "your-database-auth-token"
```

`AEGIS_DATABASE_BACKEND` chooses the store explicitly: `turso`, or `sqlite` (the file at
`AEGIS_DATABASE_PATH`, even when Turso credentials are also present). Set it in every
deployment. Unset, AEGIS uses Turso when both Turso values are present, else SQLite
(the behaviour before the setting existed). `turso` without both values, an unknown
value, or only one of the two Turso values stops start-up with a configuration error. A
Turso failure is reported (health 503); AEGIS never falls back to SQLite, so data cannot
end up in the wrong store.

`TURSO_DATABASE_URL` must be `libsql://<host>` only: a URL carrying the token
(`?authToken=`) is refused, because the URL is shown on the settings page and in logs.
The token is never logged or included in Settings' representation. The first connection provisions schema version
5 only when the remote database is at version 0 and contains no user tables. A populated
or unknown remote database is refused; do not manually reset its schema version.

More detail (see `src/aegis/infrastructure/database/turso/database.py`):

- Provisioning creates exactly the schema the SQLite migrations create, in one atomic
  request. A remote database at an OLDER schema version is refused, not upgraded: the
  verified backup that protects SQLite upgrades cannot be made remotely. Back it up (or
  branch it) and plan that migration separately.
- The schema version lives in the `_aegis_metadata` table (`PRAGMA user_version` is
  read-only on Turso Cloud, so a raw `PRAGMA user_version` reads 0 there while
  `_aegis_metadata` says 5: expected, not a fault). The adapter answers
  `PRAGMA user_version` from that table.
- On every open, every expected table, index and trigger must exist (else refused, nothing
  changed). A definition that differs from the SQLite migrations is logged as a warning;
  `scripts/check_turso.py` reports it as a failure for a person to review.
- The mission, analysis, evidence and review stores share one connection per process; it
  closes when the last store using it is closed (API shutdown, dashboard session end).
- Every write switches foreign keys on and verifies them inside its transaction; every
  HTTP request has a timeout; a read retries once after Turso expires an idle stream.
- Every statement is an HTTPS round trip, so speed depends on the distance between the app
  and the database region. Loading the demo mission takes about 170 requests.

Check a database before relying on it (credentials from the environment; never printed):

```
python scripts/check_turso.py              # read-only: reachability, latency, schema version,
                                           # every object AND its SQL definition vs migrations v1-v5,
                                           # foreign keys of existing rows (PRAGMA foreign_key_check)
python scripts/check_turso.py --workflow   # writes simulated data: use an EMPTY, throwaway database
```

Opt-in tests against a real database (skipped by default):

```
AEGIS_LIVE_TURSO_TESTS=1 pytest tests/integration/database/test_turso_live.py           # read-only
AEGIS_LIVE_TURSO_TESTS=1 AEGIS_LIVE_TURSO_SCRATCH=1 pytest tests/integration/database/test_turso_live.py
                                           # ALSO writes; refused on a database with missions
```

For local PowerShell testing, set `$env:TURSO_DATABASE_URL` and `$env:TURSO_AUTH_TOKEN`
for the current shell before starting the dashboard. Do not commit either value.

### Render (API service, when its authentication is in place)

Not deployed: the public write endpoints have no authentication yet (see SECURITY.md).

```yaml
- type: web
  name: aegis-api
  runtime: python
  plan: free                      # no disk needed: the data lives in Turso
  buildCommand: pip install --upgrade pip && pip install ".[api]"
  startCommand: aegis-api --host 0.0.0.0 --port $PORT     # one process, one worker
  healthCheckPath: /api/v1/health
  envVars:
    - {key: PYTHON_VERSION, value: "3.13.7"}            # as render.yaml
    - {key: AEGIS_ENV, value: production}
    - {key: AEGIS_DATABASE_BACKEND, value: turso}
    - {key: TURSO_DATABASE_URL, sync: false}               # set in the dashboard, never in the file
    - {key: TURSO_AUTH_TOKEN, sync: false}
```

Keep one worker: the shared Turso connection and the LLM provider cooldowns are per process.
