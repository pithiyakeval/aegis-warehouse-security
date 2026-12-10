# AEGIS: Warehouse Security Intelligence

AEGIS turns drone and camera observations into explainable security incidents.
It reads what was seen, remembers it, applies deterministic security rules,
merges repeated alerts into one incident with recorded evidence, and answers
operators' questions. A Streamlit command centre sits on top.

> **Status: prototype on simulated data.** Input is 11 scripted text observations
> (06–07 Dec 2026), stored simulated missions, or text typed into the dashboard. No camera
> or drone is connected. The one language-model feature is the **AI analyst**, which
> investigates a stored mission with read-only tools through a local Ollama model (default
> `ministral-3:3b`); everything else is deterministic. Do not use for live security or
> emergency dispatch.

## Features (implemented)

- **Keyword perception**: text → structured detections (object, colour, activity, unidentified), with negation handling.
- **Event memory (SQLite)**: every frame indexed, with visit counting per day and dwell time per location.
- **Seven deterministic rules**: smoke/fire, person in a restricted area at night, unknown vehicle after hours, loitering at a gate, animal in grain storage, low drone battery, repeat vehicle.
- **Incident correlation**: repeated hits become one incident. Notifications only for NEW, ESCALATED, or UPDATED.
- **Evidence IDs**: every hit, incident, and notification references the stored observation (`OBS-n`).
- **AI analyst (LLM)**: ask about a stored mission; a local Ollama model (`ministral-3:3b`) calls nine read-only evidence tools (at most 4 rounds, 8 calls), and AEGIS validates every evidence ID it cites. Structured findings with severity, stored evidence, tool trace, limitations and follow-ups. See [docs/AI_AGENT_ARCHITECTURE.md](docs/AI_AGENT_ARCHITECTURE.md).
- **Copilot Q&A**: deterministic question answering with an evidence table (not an LLM).
- **REST API (FastAPI)**: read stored missions, frames, telemetry, timeline and correlations; create missions and drive their lifecycle. OpenAPI docs at `/docs`. API-key authentication (operator and read-only keys) and per-key rate limits; without a key it is localhost only.
- **Command centre**: twelve workspaces (Overview, Command Center, Live Operations, Warehouse Map, Incident Center, Event Explorer, Video Intelligence, AI Analyst, AI Copilot, AI Agents, Analytics, System Settings).

## Quick start (Windows PowerShell)

```powershell
cd warehouse_brain
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e ".[dev]"

aegis-dashboard          # opens the command centre on http://localhost:8501
aegis-api                # REST API on http://127.0.0.1:8000 (docs at /docs)
python -m pytest -q      # run the test suite
```

**AI analyst.** Install [Ollama](https://ollama.com/download), run `ollama pull ministral-3:3b`,
then start the dashboard with a database file and open **Intelligence → AI analyst**:

```powershell
$env:AEGIS_DATABASE_PATH = "data\aegis.db"
$env:AEGIS_LLM_TIMEOUT_SECONDS = "300"   # CPU-only laptops need minutes per question
python scripts\load_demo_mission.py
aegis-dashboard
```

Without Ollama the analyst says the model is unavailable and answers nothing.

To use Groq's hosted GPT-OSS instead of a local model, set the provider and your key in the
environment (never in a committed file):

```powershell
$env:AEGIS_LLM_PROVIDER = "groq"
$env:GROQ_API_KEY = "<your key>"         # AEGIS_GROQ_MODEL defaults to openai/gpt-oss-20b
$env:GEMINI_API_KEY = "<your key>"       # optional: automatic fallback to gemini-3.8-flash
```

With both keys set, a Groq rate limit, quota or outage hands the investigation to Gemini
(Google's `google-genai` SDK, native function calling) without repeating any tool. The answer
says so. `AEGIS_LLM_PROVIDER=gemini` selects Gemini directly; `AEGIS_LLM_FALLBACK=none` turns
the fallback off.

See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for details and the Render preparation.

The dashboard loads the scripted day automatically. In the sidebar you can replay
it, send your own observation (try "Smoke rising near the gate"), or change the
rule thresholds and re-run.

## REST API

The API serves the stored mission data the dashboard shows. Run the two in separate
terminals against the same database file:

```powershell
$env:AEGIS_DATABASE_PATH = "data\aegis.db"
python scripts\load_demo_mission.py     # simulated demo mission AEGIS-DEMO-001 (optional)
aegis-api                               # or: uvicorn aegis.interfaces.api.app:app --host 127.0.0.1 --port 8000
```

- Swagger UI: <http://127.0.0.1:8000/docs> · ReDoc: <http://127.0.0.1:8000/redoc> · contract: `/openapi.json`
- Endpoints, error codes, timestamp and pagination rules: [docs/API.md](docs/API.md)
- **Authentication.** Set `AEGIS_API_KEY` (and optionally a read-only `AEGIS_API_READ_KEY`) before exposing it; clients send `Authorization: Bearer <key>`. Without a key it binds to `127.0.0.1` by default and must stay there; `AEGIS_ENV=production` refuses a public address without a key. See [docs/SECURITY.md](docs/SECURITY.md#http-api).

**Postman.** Import [`docs/postman/AEGIS_API.postman_collection.json`](docs/postman/AEGIS_API.postman_collection.json)
(**Import** → select the file). The collection *AEGIS API v1* uses the variable `base_url`
(default `http://127.0.0.1:8000`), reads the demo mission by default, captures
`frame_id` from "List frames", and creates uniquely named test missions on each run.
Start the API and load the demo mission first, then use **Run collection** or send
requests one by one.

## Screenshots

Not captured yet. Run `aegis-dashboard` to see the live UI.

## Project layout

```
src/aegis/
  core/            configuration, logging, exceptions
  domain/          observations, sightings, security rules, incidents, locations
  application/     use cases (pipeline, copilot, incident & analytics queries) + ports
  infrastructure/  SQLite repository, keyword reader, scripted demo scenario
  bootstrap/       dependency wiring
  interfaces/dashboard/   Streamlit app: workspaces, components, state, services, styles
  interfaces/api/         FastAPI app: routers, schemas, error mapping (/api/v1)
tests/             unit · integration · api · dashboard (headless)
scripts/           terminal demos
docs/              architecture, data flow, security, agents, ADRs, audit
```

## Documentation

| Document | Contents |
|---|---|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Layers, dependency rules, module map, migration map |
| [docs/DATA_FLOW.md](docs/DATA_FLOW.md) | Observation → incident processing, where each fact lives |
| [docs/API.md](docs/API.md) | REST API: endpoints, conventions, error codes, Postman |
| [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) | Setup, commands, tests, lint, type checks, conventions |
| [docs/SECURITY.md](docs/SECURITY.md) | Current security posture and rules for future work |
| [docs/FEATURE_SPEC.md](docs/FEATURE_SPEC.md) | AI analyst: scope, requirements, acceptance criteria |
| [docs/AI_AGENT_ARCHITECTURE.md](docs/AI_AGENT_ARCHITECTURE.md) | AI analyst: components, tools, loop, limits, validation, failures |
| [docs/DEMO_SCENARIOS.md](docs/DEMO_SCENARIOS.md) | The four demonstration scenarios and their real results |
| [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) | Local run with Ollama; Render preparation |
| [docs/AGENTS.md](docs/AGENTS.md) | Agent boundaries and the original plan |
| [docs/architecture/decisions/](docs/architecture/decisions/) | Architecture decision records |
| [docs/ARCHITECTURE_AUDIT.md](docs/ARCHITECTURE_AUDIT.md) | Phase 0 audit of the original prototype |

## Roadmap

1. **Milestone 2:** persist incidents, notifications, notes, and an audit log; human incident lifecycle (NEW → ACKNOWLEDGED → INVESTIGATING → RESOLVED → CLOSED).
2. **Milestone 3:** LLM provider port (Ollama first) and evidence-grounded incident explanation.
3. **Milestone 4:** typed read-only tools and a controlled investigation workflow.
4. Later: user identities and per-mission roles, PostgreSQL, live camera/drone ingestion, React front end.
