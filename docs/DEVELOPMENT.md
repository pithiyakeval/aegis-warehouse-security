# Development guide (Windows PowerShell)

## Setup

Requires Python 3.11+ (the project pins 3.13 in `.python-version`).

```powershell
cd warehouse_brain
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e ".[dev]"
```

If PowerShell refuses to run `Activate.ps1`, allow local scripts for your user once:
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

The existing checkout also has an older environment in `venv\`, which already has
the package installed in editable mode. Either environment works. `.venv\` is the
documented default.

## Run

```powershell
aegis-dashboard                      # Streamlit command centre at http://localhost:8501
aegis-dashboard --server.port 8600   # extra flags go to `streamlit run`
```

Equivalent without the console script:
`streamlit run src\aegis\interfaces\dashboard\app.py`

Terminal demos:

```powershell
python scripts\run_demo.py            # reader
python scripts\run_memory_demo.py     # memory + owner questions
python scripts\run_rules_demo.py      # the 7 rules
python scripts\run_incidents_demo.py  # what the owner receives
```

### Simulated demo mission (stored missions)

The Video intelligence workspace reads missions from SQLite. Without configuration
the store is in memory and per browser session; use **Load simulated demo mission**
on that page. To keep missions across restarts, point AEGIS at a file:

```powershell
$env:AEGIS_DATABASE_PATH = "data\aegis.db"
python scripts\load_demo_mission.py                         # loads AEGIS-DEMO-001 (repeatable)
python scripts\load_demo_mission.py --database data\aegis.db # or give the file explicitly
python scripts\load_demo_mission.py --reset                  # remove ONLY the demo mission, then reload
aegis-dashboard                                              # Video intelligence shows the stored mission
```

Running the loader again writes nothing new. `--reset` deletes only missions marked
simulated; real missions are refused. The demo is generated data, not a drone recording.

### REST API

```powershell
$env:AEGIS_DATABASE_PATH = "data\aegis.db"                    # same file as the dashboard
aegis-api                                                     # http://127.0.0.1:8000, docs at /docs
aegis-api --host 127.0.0.1 --port 8010                        # override for one run
uvicorn aegis.interfaces.api.app:app --host 127.0.0.1 --port 8000   # equivalent, without the script
```

Run the dashboard and the API in separate terminals; they share the database file.
Without `AEGIS_DATABASE_PATH` the API uses a throw-away in-memory database and logs a
warning. Endpoints, error codes and the Postman collection: [API.md](API.md).

`aegis-api` is a console script, so it exists only after `pip install -e ".[dev]"` (or
`".[api]"`) has been run with this version of `pyproject.toml`. If pip reports
`WinError 32` ("file is being used by another process"), a running `aegis-dashboard.exe`
is locking the scripts folder: stop the dashboard, then rerun the install.

## Quality checks

```powershell
python -m pytest -q                       # all tests (dashboard tests take ~55 s)
python -m pytest -q -m "not dashboard"    # fast suite, ~3 s
python -m pytest -q --cov                 # with branch coverage
ruff check .                              # lint (ruff check . --fix to auto-fix)
mypy                                      # type check (strict for domain/application/core)
pre-commit install                        # optional: run ruff + mypy on every commit
```

## Test layout

| Folder | What | Speed |
|---|---|---|
| `tests/unit/domain` | Pure domain policies | ms |
| `tests/unit/application` | Use cases (validation, queries) | ms |
| `tests/unit/infrastructure` | Keyword reader | ms |
| `tests/unit/core` | Configuration | ms |
| `tests/unit/test_architecture.py` | Layer dependency rules, no empty modules | ms |
| `tests/integration/database` | SQLite repository, migrations, threading | ms |
| `tests/integration/database` | Also: schema migrations, mission-store repositories | ms–3 s |
| `tests/integration/pipeline` | Rules, incidents, copilot over the full pipeline | ms |
| `tests/integration/video` | Mission ingestion, replay policy, correlation, queries, demo mission | ~2 s |
| `tests/api` | REST API through FastAPI's `TestClient` over a temporary SQLite file: every endpoint, errors, CORS, persistence, OpenAPI and Postman contract | ~45 s |
| `tests/dashboard` | Headless Streamlit AppTest of every page and key interaction | ~55 s |

## Conventions

- New business rules go in `domain/`, with pure-function unit tests.
- New external technology goes in `infrastructure/`, behind a port declared in
  `application/ports.py`, and is wired in `bootstrap/container.py`.
- Dashboard pages call application functions. They never run SQL, evaluate
  rules, or change incidents directly.
- API routers do the same: they take `MissionQueries` / `MissionIngestion` through
  `interfaces/api/dependencies.py`, never a repository or connection. New error types
  get a status and stable `code` in `interfaces/api/errors.py` and a row in API.md.
- Log with `logging.getLogger(__name__)` and `extra={...}`. Never log secrets.
- Do not add a module before it has real code (`test_no_empty_placeholder_modules`).
- Add tests for every behaviour change. Never weaken an assertion to go green.

## Configuration

See `.env.example`. AEGIS reads process environment variables only:

```powershell
$env:AEGIS_LOG_LEVEL = "DEBUG"
aegis-dashboard
```
