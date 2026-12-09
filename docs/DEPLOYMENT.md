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
