# Running and deploying AEGIS with the AI analyst

Nothing here has been deployed. This page describes how to run AEGIS locally with Ollama,
how the Render Blueprint for the REST API is set up, and how to use Turso for storage.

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

`render.yaml` in the repository root is a Render Blueprint for **the REST API only**
(`aegis-api`, Render Free, Turso, Groq with Gemini fallback, API-key authentication). The
dashboard runs on Streamlit Community Cloud and is not part of the blueprint. The step-by-step
guide, release gates and rollback are in [RENDER_DEPLOYMENT.md](RENDER_DEPLOYMENT.md); the
post-deployment checks are in [PRODUCTION_SMOKE_TEST.md](PRODUCTION_SMOKE_TEST.md).

### The model must be reachable from the deployment

A model running on your laptop is not reachable from Render or Streamlit Cloud. **Do not
expose a local Ollama (port 11434) to the internet to make it reachable**: it has no
authentication. The blueprint uses Groq with Gemini as automatic fallback:

- **Groq.** Create an API key at console.groq.com; `GROQ_API_KEY=<key>`,
  `AEGIS_LLM_PROVIDER=groq`. `AEGIS_GROQ_MODEL` defaults to `openai/gpt-oss-20b`. The free tier
  has low per-minute limits (see AI_AGENT_ARCHITECTURE.md, "Groq"); models, limits and prices
  are Groq's, so check them before relying on one.
- **Gemini fallback.** `GEMINI_API_KEY=<key>` (Google AI Studio); `AEGIS_LLM_FALLBACK=gemini`.
  When Groq is rate limited or down, the investigation continues on Gemini; the question,
  mission summary and tool results then also go to Google. Gemini's free-tier limits and data
  terms are Google's; check them first.
- Alternatives: Ollama's hosted API (`AEGIS_OLLAMA_BASE_URL=https://ollama.com`,
  `AEGIS_OLLAMA_API_KEY`), or your own Ollama behind an HTTPS reverse proxy that requires a
  bearer token. For Ollama, the status probe asks `/api/tags` and `/api/show`; a host without
  `/api/show` shows "tool calling unverified".

What is sent to the model provider: the system prompt, the question, the mission summary and
the tool results (frame descriptions, telemetry, incidents). It is simulated demo data here;
with real data, check that the provider's data handling is acceptable first.

### Notes

- **Authentication.** The blueprint has Render generate `AEGIS_API_KEY`. Every route except
  `/api/v1/health` and `/api/v1/health/live` needs it (see SECURITY.md). The API refuses to
  start in production on a public address without it.
- **No disk.** Render Free has an ephemeral filesystem and sleeps after idle time. Data lives
  in Turso; interrupted analyst investigations and rate-limit counters are in process memory
  and are lost on a restart or sleep.
- **Timeout.** The blueprint sets `AEGIS_LLM_TIMEOUT_SECONDS=60` per model request, which
  suits a hosted model.
- **Dashboard.** The Streamlit dashboard has no login: anyone with its URL can use it and the
  analyst, which spends model tokens on your key. Share the URL only with reviewers, set a
  spending limit at the provider if it offers one, and revoke the key when the review ends.
- To disable the analyst on a deployment, set `AEGIS_LLM_PROVIDER=none`.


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

### Turso on Render

The API blueprint is `render.yaml`; the full procedure is
[RENDER_DEPLOYMENT.md](RENDER_DEPLOYMENT.md). For the database it sets
`AEGIS_DATABASE_BACKEND=turso` and takes `TURSO_DATABASE_URL` / `TURSO_AUTH_TOKEN` as
`sync: false` secrets entered in the Render dashboard; no disk and no `AEGIS_DATABASE_PATH`
(Render Free's disk is ephemeral). Run `python scripts/check_turso.py` (read-only) against
the production database before the first deploy.

Keep one worker: the shared Turso connection and the LLM provider cooldowns are per process.
