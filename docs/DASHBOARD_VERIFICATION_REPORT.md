# Dashboard verification report

Date: 2026-12-08. Streamlit 1.68.0, Python 3.13.7.
Companion to [DASHBOARD_FUNCTIONALITY_AUDIT.md](DASHBOARD_FUNCTIONALITY_AUDIT.md), which records the
problems found before this work.

## How it was verified

1. **Automated (headless Streamlit `AppTest`):** `tests/dashboard/test_dashboard.py` (existing,
   updated) and `tests/dashboard/test_workspaces.py` (new). They cover every workspace's rendering,
   navigation, filters, search, empty and error states, the database integration and the critical
   interactions.
2. **The real application in a real browser.** The command was
   `streamlit run src/aegis/interfaces/dashboard/app.py --server.port 8611`, with
   `AEGIS_DATABASE_PATH` set to a *scratch copy* of `scripts/data/aegis_demo.db`, so no project data
   was changed. Headless Google Chrome was driven over the DevTools protocol. Each workspace was
   opened by its URL. For every page the run recorded the URL, the rendered text, any Streamlit
   exception blocks or error alerts, and a full-page screenshot, and each screenshot was reviewed by
   eye. A second run clicked through the interactions listed below.

### Defects found only by the real-browser run (fixed and regression-tested)

| Defect | Cause | Fix | Test |
|---|---|---|---|
| Opening any workspace URL directly (deep link, bookmark, browser refresh) showed the **Overview** instead | Session state defaulted `nav` to `"Overview"`, and on a session's first run that looked like a navigation request | `nav` stays `None` until the first render, so the URL decides the page ([state.py](../src/aegis/interfaces/dashboard/state.py)) | `test_fresh_session_opened_at_a_workspace_url_stays_there`, which fails on the old default; `test_deep_links_are_kept_and_requests_are_followed` |
| Incident center **Priority** filter looked like "CRITICAL, HIGH" while all four levels were selected; the MEDIUM and LOW chips were cut off in the narrow column | "All" was represented as every option selected | An empty selection now means *All priorities* and shows that placeholder, like the Location and Review filters | Covered by the Command center drill-down tests |

`AppTest` always starts a session on the default page, which is why the deep-link defect was invisible
to it.

### Real-browser results

All 11 destinations, opened by URL:

| URL | Workspace content present | Streamlit exceptions | Error alerts |
|---|---|---|---|
| `/` (Overview, the default page) | yes | 0 | 0 |
| `/command-center` | yes | 0 | 0 |
| `/live-operations` | yes | 0 | 0 |
| `/warehouse-map` | yes | 0 | 0 |
| `/incident-center` | yes | 0 | 0 |
| `/event-explorer` | yes | 0 | 0 |
| `/video-intelligence` | yes | 0 | 0 |
| `/ai-copilot` | yes | 0 | 0 |
| `/ai-agents` | yes | 0 | 0 |
| `/analytics` | yes | 0 | 0 |
| `/system-settings` | yes | 0 | 0 |

The sidebar lists the 11 workspaces in four sections: Operations, Investigation, Intelligence and
System. There are no extra auto-discovered entries. The server log shows no errors or tracebacks.

Interactions clicked in the browser, all passed:

- A sidebar link opens Incident center, and another returns to Overview.
- The Overview shortcut button (a callback) opens Event explorer.
- In Event explorer, **Next ▶** moves the detail view from OBS-11 to OBS-10.
- A browser refresh on `/event-explorer` stays on Event explorer.
- **Open in Incident center** in the Command center focus panel opens Incident center.
- `/video-intelligence` shows AEGIS-DEMO-001 from the configured database without any load step,
  with 24 of 24 frames listed.
- The copilot chip **Stored missions** answers with evidence IDs that include AEGIS-DEMO-001.

`/overview` is not a URL. Streamlit serves the default page at `/`, so `/overview` shows "Page not
found" and then opens the main page, which is the Overview. Nothing in the app links to `/overview`.

## Quality gates (final run)

| Gate | Result |
|---|---|
| `pytest` (full suite) | 528 passed, 0 failed |
| `ruff check .` | All checks passed |
| `mypy` (project configuration) | Success: no issues found in 89 source files |
| `mypy --strict src` | Success: no issues found in 89 source files |

Baseline before this work: 310 tests passed and Ruff was clean; `mypy --strict src` reported 8 errors.

## Page by page

The header on every page shows the workspace title and summary, then chips: **DATA · SIMULATED**,
**DRONE LINK · OFFLINE**, **LLM · NOT CONFIGURED**, and the time of the last observation. A
**Refresh data** button sits at the right. Every workspace runs inside an error boundary. An
`AegisError`, which is an expected refusal such as a busy database, shows its actionable message. Any
other exception is logged with its traceback and shown as an error; the traceback appears on the
page only outside `production`.

### Overview
- **Renders:** a situation summary; system health tiles marked *probed now* or *declared, build
  capability*; mission counts by lifecycle state; incident counts by severity and review status;
  shortcuts to every workspace; recent notifications; and recent operator actions.
- **Data source:** the session's pipeline, the mission store and the incident review store (both in
  the configured SQLite database).
- **Interactions:** the workspace shortcuts, **Open Video intelligence**, and **Open incident** on
  each incident.
- **Empty and error states:** "No incident has been reviewed yet", and the no-missions guidance.
- **Tests:** `test_landing_page_is_the_overview`, `test_overview_shortcuts_navigate`, and the
  per-page render test.
- **Limitations:** none beyond the data being simulated.

### Command center
- **Renders:** KPI cards (observations, detections, rule hits, incidents, open incidents,
  notifications), severity and location cards, a focus panel showing exactly what was clicked, a
  patrol timeline, the risk mix and the priority queue.
- **Data source:** the session pipeline, through `services.py` view models.
- **Interactions:** every card filters the focus panel. **Open in …** carries those filters to the
  workspace that owns the data (for example, Open incidents → Incident center with status Open;
  Rule hits + Gate A → Event explorer with type Rule hits and location Gate A). **Clear filters** and
  **CSV** also work.
- **Tests:** `test_open_incidents_card_opens_the_incident_center_filtered_to_open`,
  `test_rule_hits_card_opens_the_event_explorer_with_the_same_filters`, plus the existing card and
  filter tests.
- **Limitations:** the static "agent" cards were removed; agent activity is on the AI agents page.

### Live operations
- **Renders:** an **OFFLINE** notice (there is no live drone, camera or telemetry link), and a status
  board that keeps the states RUNNING, COMPLETED, FAILED, SIMULATED, CONNECTED, OFFLINE and
  NOT CONFIGURED distinct. Also stored missions with their lifecycle state, the observation stream
  with level and zone filters, and the notification stream.
- **Data source:** the session pipeline, the mission store, and health probes.
- **Tests:** `test_live_operations_distinguishes_states`.
- **Limitations:** a stored mission is shown as *recorded (imported)*, never as a live connection.

### Warehouse map
- **Renders:** a **schematic** of the four configured zones, labelled "not to scale and not
  georeferenced". Marker size is the number of observations, colour is the highest incident severity,
  and the label is the incident count. Zone cards show observations, incidents, stored video frames
  and the last observation time.
- **Interactions:** **Show details** opens zone details (incidents, recent observations, video
  frames). **Open in Event explorer / Video intelligence** carries the zone across.
  **Inspect … in Command center** applies the zone filter there.
- **Empty states:** "No zone selected".
- **Tests:** `test_warehouse_map_zone_details`.
- **Limitations:** no real coordinates exist, so the map is a schematic by design.

### Incident center
- **Renders:** filters for automatic status, priority, location, review status and text search; the
  incident list; and incident detail with evidence observations (OBS IDs), rule hits and the timeline.
  Review status, assignee, notes and the audit history are **persisted** in the configured database.
- **Interactions:** status changes are limited to the allowed transitions (New → Acknowledged /
  Investigating / False alarm; Acknowledged → Investigating / Resolved / False alarm; Investigating →
  Resolved / False alarm; Resolved / False alarm → Investigating). Also assign, and add a note. Every
  action needs an operator name and writes an append-only audit row (enforced by database triggers).
  Writes use optimistic concurrency.
- **Empty and error states:** "No incident matches every filter"; "Operator name is required"; an
  empty note is refused; a transition that isn't allowed is refused with its reason; "No video frame
  is linked".
- **Tests:** `test_review_note_and_acknowledgement_are_persisted_with_an_audit_trail`,
  `test_review_without_an_operator_name_is_refused_and_not_stored`,
  `test_review_status_filter_and_incident_text_search`,
  `test_incident_detail_states_that_no_video_frame_is_linked`, plus
  `tests/integration/pipeline/test_incident_review.py` and the migration tests (schema v3,
  append-only audit).
- **Limitations:** there are no user accounts, so operator names are self-declared, and the page says
  so. Incidents come from the session's scripted day; reviews are keyed by a stable incident reference
  so a replay finds them again. Nothing links an incident to a stored video frame, and the page says
  that too.

### Event explorer
- **Renders:** an Observations tab with text search; location, event type, object type and alert
  level filters; a date and time range; and a table with OBS, INC and rule-hit counts. Below it is an
  event detail view: the raw text shown verbatim as untrusted input, detections, rule hits, and the
  incidents that cite the observation. A Detection search tab is also present.
- **Interactions:** filters, **Reset filters**, **CSV**, the observation selector, **◀ Previous /
  Next ▶**, and **Open INC-n**, which goes to Incident center with that incident selected.
- **Error states:** a time range whose end is before its start is rejected with a message.
- **Tests:** `test_event_filters_search_and_detail`, `test_event_detail_steps_and_opens_the_incident`,
  `test_event_explorer_rejects_a_reversed_time_range`, and `tests/integration/pipeline/test_events.py`.

### Video intelligence
- **Renders:** a storage notice naming the configured database; a mission selector (AEGIS-DEMO-001
  is found automatically when it exists in the configured database); a **SIMULATED DATA** banner;
  lifecycle badges and metadata (status, start and end, duration, frame and telemetry counts);
  correlation quality; and tabs for the Frame explorer, Mission timeline and Telemetry.
- **Frame explorer:** filters for date and time range, location, object (derived from the text, and
  labelled *simulated perception, not computer vision*) and description text. Results come with
  frame ID, frame number, timestamp, location, description, telemetry match and offset. The frame
  detail shows an honest image placeholder ("NO IMAGE STORED · SIMULATED TEXT FRAME"), detections,
  correlated telemetry, and evidence references (mission, frame and telemetry IDs).
  **◀ Previous / Next ▶** step through the filtered results.
- **Actions:** **Re-run telemetry correlation**, and **Load / Remove demo mission**, which affects the
  demo mission only.
- **Empty states:** guidance when no missions are stored, naming the env var and the seeding script.
- **Tests:** `test_frame_explorer_object_filter_and_detections`, `test_previous_next_frame_navigation`,
  `test_frames_without_images_get_an_honest_placeholder_and_evidence_ids`,
  `test_demo_mission_is_discoverable_in_the_configured_database`,
  `tests/integration/video/test_frame_insights.py`, plus the existing video tests.
- **Limitations:** frames are stored text descriptions. No images, video decoding or computer vision
  exist. The object scan is capped at 10,000 frames, and the cap is reported, not hidden.

### AI copilot
- **Renders:** a **NOT CONFIGURED** notice (answers come from deterministic keyword retrieval; no
  language model is configured), example chips, and a question form. Each answer shows the matched
  records, **Evidence IDs** (INC-, OBS- and mission IDs), timestamps, supporting records, explicit
  **limitations**, and the question history.
- **Coverage:** objects, locations, incidents, time windows, battery, stored missions, and video
  frames by object.
- **Error states:** "Type a question first"; a question that matches no supported pattern says so in
  its limitations.
- **Tests:** `test_copilot_shows_evidence_ids_and_limitations`,
  `test_copilot_answers_about_stored_missions`, `test_copilot_rejects_an_empty_question`, and
  `tests/integration/pipeline/test_copilot_evidence.py`.
- **Limitations:** no LLM and no free-form generation. An empty result is labelled as absence of
  matching records, not as proof that nothing happened.

### AI agents
- **Renders:** a notice that AEGIS runs **no autonomous agents**. Component tiles show *measured*
  activity (keyword reader, rules engine, incident correlation, copilot, mission store) or *declared*
  absence (LLM provider, computer vision, agent runtime). There is also the rule catalogue with hits
  this session, and the execution trace per observation with OBS evidence IDs.
- **Actions:** each runs a real operation: **Re-run the scripted day**, **Ask the copilot**,
  **Re-run telemetry correlation**, **Inspect rule hits**.
- **Tests:** the per-page render test, `tests/unit/domain/test_rule_catalogue.py`, and
  `tests/unit/application/test_system_status.py`.

### Analytics
- **Renders:** KPIs; incidents over time by severity; severity distribution; detection distribution;
  incidents by location; observation activity; mission statistics; and incident response per
  incident.
- **Empty states:** every chart and table has its own empty state, for example "No incidents in this
  session." and "No missions are stored."
- **Tests:** `test_analytics_empty_states_after_reset`, and the per-page render test.

### System settings
- **Renders:** each AEGIS setting with its environment variable, effective value and source
  (environment or default). Only `AEGIS_*` settings are listed, and no other environment value is
  read or shown. Also database status (mission store, review store, and a schema-version probe that
  expects v3), integration status, rule thresholds, software versions, and simulation controls
  (**Reload scripted day**, **Reset session data**).
- **Tests:** `test_settings_show_configuration_and_never_other_environment_values`, which plants an
  `ANTHROPIC_API_KEY` and asserts it never appears.
- **Limitations:** configuration is read-only here; changing it means setting environment variables
  and restarting.

## Error handling verified

- `test_unexpected_error_is_shown_logged_and_contained`: a renderer that raises shows an error and
  the traceback outside production, writes a log record, and the other workspaces keep working.
- `test_refused_operation_shows_an_actionable_message`: a `DatabaseUnavailableError` shows its
  actionable message.
- Health probes report `ERROR` with a logged warning instead of swallowing failures
  (`test_system_status.py`).

## Known limitations (by design, stated in the UI)

- Observations are a scripted, in-memory simulation per browser session. There is no drone link,
  video stream, computer vision, LLM, external alert delivery or agent runtime.
- Stored missions are imported or simulated records in SQLite.
- There is no authentication, so review operator names are self-declared.
- Nothing links incidents to stored video frames.
