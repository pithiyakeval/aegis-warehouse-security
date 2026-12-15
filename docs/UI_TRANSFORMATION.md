# UI transformation: UI-1 (design system, shell, Incident Intelligence)

Status: implemented locally and validated. Not deployed. The theme in `.streamlit/config.toml` is applied (approved for local use; see "Streamlit theme").

## Design system

- **Tokens.** `src/aegis/interfaces/dashboard/styles/tokens.py` is the only source of colours, type, spacing, radius and motion. The stylesheet (`styles/aegis.css`) reads them as CSS custom properties. Charts and HTML snippets import them directly.
- **Roles.** These are enforced by `tests/dashboard/test_ui_foundation.py`.
  - The amber accent is for interaction only: primary buttons, the active navigation marker, selection and focus. It is never used for severity, state or charts.
  - Severity always shows a glyph, a label and a colour: ◆ CRITICAL, ▲ HIGH, ● MEDIUM, ○ LOW.
  - Provenance has three independent tags:
    - storage: STORED or SESSION;
    - source: RECORDED or SIMULATED;
    - producer: DETERMINISTIC or MODEL.
- **Contrast.** Every text token reaches at least 4.5:1, and every marker and the focus ring at least 3:1, on the canvas and on surfaces 1 and 2. A test checks this.
- **Fonts.** Inter and JetBrains Mono (latin 400/500/600, woff2) are self-hosted in `static/fonts/` with their OFL licences, so the app makes no external font requests. They load only when static serving and `theme.fontFaces` are enabled in `config.toml`. Until then, the system font stack is used.

## Shell

- **Routing.** `st.navigation(position="hidden")` handles routing. `shell.render_navigation` draws the grouped links: Operations, Intelligence, Evaluation & System, Simulation Lab.
- **Planned destinations** are listed disabled with a "Planned" tag. They are not pages.
- **Status strip.** Every item states its basis:
  - Data store: *configured*. It shows a file name or "Turso", never a URL or a full path.
  - Missions: *read*, from the cached fleet read.
  - Analyst: *probed*, cached for 60 s.
  - Sensors: *declared*, because none exists in this build.
  - Read time (UTC).
  - A Refresh button.
- **Unchanged:** internal workspace titles, URL paths and widget keys. The display labels changed only.

## Incident Intelligence (`workspaces/incident_intelligence.py`)

**Layout**
- Queue: filters, then review NEW first, then severity, then most recently opened.
- Master-detail with tabs: Summary, Timeline, Evidence, Frames, Telemetry, Notifications, Review and Provenance.

**Evidence**
- The relationship graph is a build-free Streamlit component. Labels use `textContent` only.
- Nodes are keyboard-focusable; Enter and Space activate them.
- The "Inspect evidence" select box is the equivalent control for keyboard users and tests.

**Selection**
- Choose a queue row or an ID in the select box.
- `?incident=<id>` opens an incident and follows the selection, so the link can be shared.
- From a frame, the operator can open another incident that has a rule hit on the same frame.

## Read and write boundaries

| Surface | Reads | Writes |
|---|---|---|
| Incident Intelligence | `EvidenceReader` → read-only `EvidenceService` | **None.** The module imports no writable service; a spy test and a byte-identical database dump confirm this. |
| Stored review panel | the dossier's `ReviewView` | **None.** Controls are disabled and the reason is shown. |
| Simulation review of a stored incident | — | Session-state objects only, never a database. |
| Session Incidents (scripted session) | session pipeline | An in-memory review store for this browser session. |
| Overview activity and health | `StoredReviewActivity` (no write method) | None |
| Mission Control and AI Analyst | unchanged | **Unchanged and still able to write:** demo load and removal, re-correlation, running an analysis. A later write-gating milestone should decide on these. |

Reviews already stored in the configured database are not migrated, deleted or changed. Reviews of scripted session incidents written there before UI-1 stay as they are. They are simply no longer shown in Session Incidents.

## Query budgets (statements on the configured database)

Measured on the seeded fleet: the demo mission plus 12 synthetic missions, 50 incidents. Each statement is one HTTP request on Turso.

| Interaction | Budget | Measured |
|---|---|---|
| First load of Incident Intelligence (queue, status strip) | ≤ 8 | 6 |
| Rerun (filters, tabs, any interaction without new data) | 0 | 0 |
| Opening an incident (dossier) | ≤ 40 | 18–25 (largest: AEGIS-SYN-006-I005) |
| Opening a frame's evidence | ≤ 20 | 15 |
| Re-opening a cached incident | 0 | 0 |

`tests/dashboard/test_incident_intelligence.py` enforces these budgets.

**Limitations**
- No incident is opened automatically, so the first load stays within its budget.
- Opening a store connection also runs the schema check (`initialise`) on its own connection. That cost is outside the budgets above and is paid once per session.
- The Overview page still reads on every rerun, as it did before UI-1 (7 statements). Its redesign belongs to UI-3.

## Streamlit theme

`.streamlit/config.toml` (approved) carries:
- the theme colours, taken from the tokens;
- `fontFaces` for Inter and JetBrains Mono, served from `interfaces/dashboard/static/fonts`;
- `server.enableStaticServing`;
- `client.toolbarMode = "minimal"` (no Deploy item).

The `aegis-dashboard` launcher passes the same colours, static serving and toolbar mode as
flags (`src/aegis/main.py`), so the theme holds whatever directory it starts from.
`tests/unit/test_dashboard_theme.py` keeps the file, the flags and the tokens in step.

Limitation: `fontFaces` cannot be passed as a flag. Started outside the repository root, the
dashboard falls back to the system font stack (colours unchanged). Hosting configuration
(Render, Streamlit Cloud) was not changed.

## Responsive behaviour (checked at 1440, 1024, 768 and 390 px)

- Incident Intelligence shows the queue and the detail side by side from 1280 px and stacks them below that (`.st-key-ii_split` in `aegis.css`), so neither is squeezed.
- At 768 px and below, the navigation is a drawer. Streamlit closes it after a tap only for its own page list, so `shell.py` adds a small script-only component (`aegis_nav_drawer`) that presses the drawer's collapse button after a navigation tap. It reads and sends no data.
- The evidence graph scales down to 72% of its natural width, then scrolls sideways inside its own card (phones). No page scrolls horizontally at any of the four widths.
