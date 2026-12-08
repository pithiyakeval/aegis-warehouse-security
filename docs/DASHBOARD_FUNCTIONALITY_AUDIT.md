# Dashboard functionality audit

Audit date: 2026-12-08. Scope: `src/aegis/interfaces/dashboard/` and every
application, bootstrap and persistence module it depends on.

Baseline before any change: 310 tests passed; `ruff check .` clean; `mypy`
(project config) clean; `mypy --strict src` **8 errors**, all in the dashboard
(`components/charts.py`, `state.py`).

## 1. Root cause: why "Video Intelligence" (and every other sidebar link) is blank

The dashboard had **two navigation systems at once**:

1. Its own workspace selector: an `st.radio(key="nav")` in `sidebar.py`, with
   `app.py` dispatching to `pages.RENDERERS[ss.nav]`. This one works.
2. Streamlit's **automatic multipage navigation**. Streamlit treats any folder
   named `pages/` next to the entry script as a list of standalone page
   scripts and adds a link for each one at the top of the sidebar. `app.py`
   sits next to `src/aegis/interfaces/dashboard/pages/`, so Streamlit listed
   *App, AI Agents, AI Copilot, Analytics, Command Center, Event Explorer,
   Incident Center, Live Operations, System Settings, Video Intelligence,
   Warehouse Map* — exactly the sidebar the user reported.

Clicking one of the auto-generated links makes Streamlit execute, for example,
`pages/video_intelligence.py` **as a script**. That module only *defines*
`render(ctx)`; nothing calls it, `set_page_config`/styles/session state are
never initialised, and no exception is raised. Result: an empty page with no
error. Only "App" (the real entry script) rendered anything.

Reproduced headlessly with Streamlit's `AppTest` (`switch_page` to each
auto-discovered page):

| Script | Exceptions | Markdown blocks | Tables |
|---|---|---|---|
| `app.py` | 0 | 56 | — |
| `pages/video_intelligence.py` | 0 | 0 | 0 |
| `pages/command_center.py` | 0 | 0 | 0 |
| `pages/incident_center.py` | 0 | 0 | 0 |

The existing dashboard tests never caught it because they set
`session_state["nav"]` directly and so only exercised navigation system 1.

**Fix:** declare navigation explicitly with `st.navigation` / `st.Page` (which
disables folder auto-discovery), rename the module folder from `pages/` to
`workspaces/` so it can never be auto-discovered again, and add regression
tests that the navigation lists exactly the intended workspaces and that each
one renders page-specific content.

A second, independent reason Video Intelligence can look empty: the mission
store uses `AEGIS_DATABASE_PATH`, which defaults to `:memory:` (AEGIS reads
process environment variables only; `.env` is not loaded). The simulated
mission AEGIS-DEMO-001 that exists on disk is in `scripts/data/aegis_demo.db`
(the loader was run from `scripts/` with a relative path). Unless the dashboard
is started with `AEGIS_DATABASE_PATH` pointing to that file, each browser
session starts with an empty in-memory store. The page then shows a
"no missions" state with a load button — usable, but the data source was not
explained well enough.

## 2. Architecture as found

- Routing: `app.py` → `render_sidebar` (radio `nav`) → `RENDERERS[ss.nav](ctx)`.
  Cross-page jumps set `ss.nav` in button callbacks (`pick_incident(go=True)`,
  `inspect_zone`).
- Data: `ss.pipeline` (`SecurityPipeline`) is **always in memory** per session
  (`build_demo_pipeline`), replaying the scripted demo day: observations,
  detections, rule hits, incidents and notifications. Incidents are not
  persisted anywhere.
- Mission store: `ss.video` (`VideoIntelligence` from the container) over
  SQLite (`AEGIS_DATABASE_PATH`): missions, video frames, telemetry, stored
  telemetry correlation. Reads go through `MissionQueries`.
- Layering is respected (`tests/unit/test_architecture.py`): dashboard imports
  application + bootstrap only. Some pages call the `ObservationRepository`
  port (`pipeline.observations.search`) directly instead of an application
  query.
- Exception handling: no silent `except` in `src`. Dashboard callbacks catch
  `AegisError` and show it. There is **no page-level error boundary**: an
  unexpected error (e.g. `sqlite3.OperationalError` on a locked file) would
  replace the page with a raw traceback.

## 3. Page-by-page findings

Status key: **F** functional, **P** partially functional, **B** broken/blank via
the auto-generated links (all pages), **M** misleading element present.

### App (entry script) — F via its own radio; header **M**
- Current: header + whatever the radio selects. No overview page of its own.
- Broken/misleading: header chip "SIMULATION ONLINE" with a glowing green
  "live" dot — a live-system indicator for scripted data.
- Missing: platform overview, system health, mission summary, incident
  summary, navigation shortcuts, recent activity.
- Required: new **Overview** workspace as the default page; honest header
  status chips (simulated data, drone link offline, LLM not configured) and a
  real Refresh action.
- Acceptance: lands on Overview; every health tile is computed from a probe
  or labelled as a static build capability; shortcuts navigate.

### Command Center — P, **M**
- Data: pipeline stats, incidents, frames, notifications.
- Works: KPI/severity/location cards filter an in-page focus panel; CSV export;
  priority queue opens Incident Center.
- Misleading: "AI operations layer" cards with hard-coded states ("Rules engine
  active", "Core pipeline active") that are not health checks.
- Missing: KPI cards do not open the corresponding workspace.
- Required: keep the in-page focus panel, add an "Open in workspace" action
  that navigates to Event Explorer / Incident Center / Live Operations with
  the same filters applied; remove the static agent cards.
- Acceptance: each KPI card filters; "Open in workspace" lands on the right
  page with matching filter values.

### Video Intelligence — B (via auto link); F/P via radio
- Data: `MissionQueries` (missions, frames, telemetry, correlation).
- Works (via radio): mission selector, metadata, frame timeline, telemetry
  charts/gaps, text/location/time search, frame inspector, re-run correlation,
  load/remove simulated demo.
- Missing: previous/next frame navigation; object filter; detection
  information; image placeholder; evidence references panel; search and
  detail panel are disconnected; data-source guidance when the store is empty
  in memory.
- Required: unified frame explorer (mission, time, location, object, text
  filters → results → detail panel with prev/next); text-derived detections
  clearly labelled (keyword reader on the description, simulated perception,
  not computer vision, not stored); honest image placeholder; evidence IDs.
- Acceptance: AEGIS-DEMO-001 discoverable when `AEGIS_DATABASE_PATH` points to
  a database containing it; prev/next move through the filtered frames;
  filters match `MissionQueries` results.

### Event Explorer — P
- Data: `pipeline.observations.search` (detections), `table_for(frames)`.
- Works: detection search by object type, label, location, alert, time.
- Missing: observation IDs (evidence references), free-text search, event-type
  filter, event detail view, link to related incidents.
- Required: application-level event query (`application/events.py`); table of
  observations with `OBS-n` IDs; detail panel with detections, rule hits,
  notifications and linked incidents (navigate to Incident Center).
- Acceptance: every filter changes results consistently with the query
  function; detail shows the exact rule hits for the observation.

### Incident Center — P, **M**
- Data: in-memory incidents; evidence via `incident_evidence`.
- Works: list, status/priority/location filters, detail, evidence table,
  notification history.
- Misleading: "Acknowledge for review" and "Save review notes" only write to
  session state and show success toasts; not persisted, no audit.
- Missing: persisted notes, human review status, assignment, audit history;
  video-frame evidence linkage (does not exist in the backend — incidents are
  raised from the observation pipeline, video frames are not yet run through
  perception/rules).
- Required: persisted incident review workflow (domain transitions,
  application service, SQLite adapter, schema v3) with notes and an audit
  trail; only actions that persist are shown; explicit statement that no
  video-frame evidence is linked.
- Acceptance: status change/assignment/note are written to the configured
  database, appear in the audit history, invalid transitions are refused with
  a clear message.

### AI Copilot — P
- Data: deterministic `answer_question` over the pipeline.
- Works: question form, example chips, evidence table, history.
- Missing: evidence IDs, relevant timestamps per evidence item, limitations,
  mission/frame questions. Empty-state answer refers to a "replay slider" that
  does not exist.
- Required: `AnswerResult` with evidence IDs and limitations; mission-history
  and video-frame questions via `MissionQueries`; deterministic label kept.
- Acceptance: every evidence row carries an ID; questions with no evidence
  state the limitation; no LLM is implied.

### AI Agents — P, **M**
- Data: static module list + execution trace from frames.
- Misleading: static "ACTIVE" states presented as module status.
- Required: computed component status (counts, last run) for the
  deterministic pipeline, rule catalogue with hit counts, explicit
  "not configured / not connected" for LLM and vision, real executable actions
  (re-run day, ask copilot, open correlation).
- Acceptance: every status value is derived from data or labelled static.

### Analytics — P
- Works: KPI row, observations per hour, incidents per zone, severity donut,
  incident table.
- Missing: incidents over time, detection distribution, mission statistics.
- Acceptance: each chart has an empty state; numbers match application
  aggregations.

### Live Operations — P, **M**
- Works: observation stream with filters, notification stream.
- Misleading: page title implies live operations; mission status absent.
- Required: status board distinguishing RUNNING / COMPLETED / FAILED /
  SIMULATED / OFFLINE; mission activity; Refresh.
- Acceptance: drone link shown OFFLINE; missions show their stored status.

### Warehouse Map — P
- Works: 2×2 schematic zone cards with counts; "Inspect" jumps to Command
  Center with a location filter.
- Broken UX: the page's own "Selected zone details" only appears after
  returning from Command Center.
- Missing: event/incident markers; video-frame counts per location.
- Required: schematic marker chart (explicitly not to scale / not
  georeferenced), in-page zone details, keep the Command Center jump.

### System Settings — P, **M**
- Misleading: "Replay scripted day" and "Load full day" do the same thing;
  integration list is static text presented as status.
- Missing: actual configuration values, database status (path, persistence,
  schema version, record counts), version information.
- Required: configuration table from `Settings` (no secrets — only AEGIS
  settings are read), database status probe, honest integration labels.

## 4. Cross-cutting requirements

- Design system: one stylesheet, severity colours as CSS variables, status
  badges, consistent section/empty/error components, fewer glows/gradients.
- Error boundary per page: `AegisError` → actionable message; unexpected
  errors → logged with traceback and shown (traceback hidden in production).
- Timestamps: one formatting module; event times are site-local (as stored);
  operator actions are UTC and labelled as such.
- `mypy --strict src` clean.
