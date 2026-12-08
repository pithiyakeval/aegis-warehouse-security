# AEGIS — Phase 0 Architecture Audit

> **Historical document.** This audit describes the flat prototype as it was on 2026-12-07.
> File names here (`memory.py`, `dashboard_app.py`, ...) refer to that layout. The 2026-12-08
> restructuring moved them into `src/aegis/`; see the migration map in [ARCHITECTURE.md](ARCHITECTURE.md).
> Since then: the missing `RLock` has been added, validation and evidence/metrics logic left the
> dashboard, and two V10 dashboard crashes (Warehouse Map *Inspect*, review *Save/Acknowledge*) were fixed.

Audit date: 2026-12-07. Scope: everything in `warehouse_brain/` except `venv/`.
Every statement below was checked against the source or by running code.

## 1. Repository state

| Item | Finding |
|---|---|
| Version control | `.git` exists in `warehouse_brain/` on branch `master` with **no commits**. Every file is untracked. There is no `.gitignore`, so `venv/`, `__pycache__/` and `.pytest_cache/` would be committed by a plain `git add .`. |
| Python | 3.13.7 in `venv/` |
| Declared deps | `pydantic`, `pytest`, `streamlit`, `pandas` (unpinned). `altair` is used directly but only installed as a Streamlit transitive dependency. |
| LLM / API deps | None installed (`anthropic`, `openai`, `fastapi`, `langgraph`, `sqlalchemy` are all absent). |
| LLM access | No `ANTHROPIC_API_KEY` or `OPENAI_API_KEY` set. **Ollama is installed locally** with `ministral-3:3b` and `gemma3:4b`. |
| `src/aegis/` | `__init__.py` and `main.py` are empty files (a scaffold, not used by anything). |
| Dashboard filename | The V10 UI is `dashboard_app.py` (there is no `dashboard_app_aegis_enterprise_v10.py` in the repo). |

## 2. Test results (actually run)

| Check | Result |
|---|---|
| `python -m compileall` | OK, no syntax errors |
| `python -m pytest` | **84 passed** in 0.75 s (reader 12, memory 16, rules 17, incidents 15, Q&A 18 functions; some are parametrised) |
| README claim | "108 passed". The difference is `test_dashboard.py`, which **is missing**. The pytest cache shows its 23 tests last ran as **failed**, which suggests they broke when the V10 UI replaced the earlier dashboard. |
| Dashboard smoke test (Streamlit AppTest, headless) | All 9 pages render without exceptions with the full scripted day **and** after Reset (empty state). The incident detail view, Copilot question chip, severity filter and Reset also ran without errors. |

## 3. Module responsibility map

```
scenario.py  ──Observation──▶ keyword_reader.py ──ParsedObservation──▶ memory.py ──Sighting[]──▶ rules.py ──RuleHit[]──▶ incidents.py ──Notification[]
 (11 scripted      (models.py)    (word lists → Detection)   (schema.py)       (SQLite: frames,           (7 rule fns)          (in-memory
  text frames)                                                                   detections, visits,                              correlation)
                                                                                 dwell)
                       pipeline.py `Brain` wires the chain and keeps `frames: list[FrameResult]` in RAM
                       qa.py answers questions from Memory.search() + IncidentManager.search()
                       dashboard_app.py renders everything from one Brain held in st.session_state
```

| Module | What it really does |
|---|---|
| `models.py` | Pydantic `Observation`: timestamp, drone_location, altitude ≥ 0, battery 0–100, camera_text. No ID, source, or camera concept. |
| `schema.py` | `Detection` (object_type ∈ person/vehicle/animal/smoke/fire, label, colour, activity, unidentified) and `ParsedObservation` (adds `reader` name). No confidence. |
| `keyword_reader.py` | Splits text into clauses, finds object words, handles negation ("no smoke"), looks ±3–4 words for colour/activity/"unidentified". Deterministic and offline. |
| `memory.py` | SQLite tables `frames` and `detections`. Computes *visits* (same entity within 30 min = same visit) and *dwell time*. Read API: `search`, `frames`, `object_summary`. |
| `rules.py` | 7 deterministic rules (smoke/fire, person in restricted area at night, unknown vehicle after hours, loitering at gate, animal in grain zone, low battery, repeat vehicle). `RuleConfig` holds thresholds. Each `RuleHit` has rule id/name, level, title, reason, recommendation and an `incident_key`. |
| `incidents.py` | Groups hits by `incident_key` into one open incident; emits NEW / ESCALATED / UPDATED notifications; auto-closes after 10 min of silence (60 min for hazards). **Pure in-memory Python lists.** |
| `pipeline.py` | `Brain.process(obs)`: read → save → evaluate → correlate. Reader is injectable. |
| `qa.py` | Regex/keyword intent router over 7 intents (summary, objects, battery, counting, time window, incidents, object/place). Returns answer text and evidence rows. Not an LLM. |
| `dashboard_app.py` | 1,138-line single file: CSS, session state, data shaping, components, 9 page renderers. |

## 4. Answers to the 16 audit questions

**1. What exactly works today?**
The full text pipeline: parse → store → visit/dwell tracking → 7 rules → incident correlation with deduplicated notifications → deterministic Q&A with evidence rows → 9-page dashboard (filters, CSV export, manual observation injection with time-order validation, rule-threshold re-runs). All verified by tests or the headless smoke run.

**2. What is simulated?**
All input. `scenario.py` is 11 hand-written sentences from 06 Dec 09:00 to 07 Dec 03:00. There is one notional drone. Nothing reads from a camera, a video stream or telemetry. "Detections" are words in a sentence, not vision output, and they carry no confidence score.

**3. What is actually persistent?**
Nothing, in practice. `Memory` can take a file path (a test proves it survives a restart), but the dashboard and `Brain` always use `":memory:"`. Frames and detections are in SQLite **in RAM**. Rule hits, incidents, notifications and `brain.frames` are Python objects only. They are never written to SQLite.

**4. What is session-local?**
Everything. Each browser session builds its own `Brain` in `st.session_state`. Rule thresholds, investigation notes, reviewer assignment and "acknowledged" flags (`ss.aegis_review`) disappear on refresh or Reset.

**5. How does an observation move through the pipeline?**
`Brain.process`: `read_observation` makes a `ParsedObservation` → `Memory.save` inserts one `frames` row plus one `detections` row per detection and returns `Sighting`s (visit number, dwell, previously seen) → `rules.evaluate` runs the frame rules (battery) and per-sighting rules → `IncidentManager.process` first closes stale incidents, then groups hits by `incident_key` and opens, escalates, updates or silently counts → a `FrameResult(parsed, hits, notifications)` is appended to `brain.frames`.

**6. How are detections represented?**
A Pydantic `Detection` (type/label/colour/activity/unidentified). In SQLite each also gets `entity_key = "type:label:colour"`, `visit_no` and `visit_start`. There is no detection confidence, bounding box, track ID or camera ID.

**7. How are rules evaluated?**
Plain functions, each returning a `RuleHit` or `None`. Frame rules get the `ParsedObservation`. Sighting rules get each `Sighting` (memory context included). No priority or short-circuiting: every rule runs. Thresholds come from a frozen-by-convention `RuleConfig`. No rule versioning.

**8. How are incidents created and correlated?**
By string key, e.g. `person:Gate A` or `hazard:smoke:Zone C`. Open incident + same key → merge. Higher level → ESCALATED (title, reason and recommendation are replaced). A new rule id on the same key → UPDATED. Otherwise silent. Lifecycle is only `open`/`closed`, and "closed" means **"no new hits for N minutes"**, not "resolved by a human". Closing is only evaluated when the next frame arrives.

**9. How does the Q&A engine retrieve evidence?**
`answer()` extracts location (regex `gate|zone a–d`), object (word lists), day ("today"/"yesterday", relative to the *latest frame*), and time range ("between X and Y", wraps midnight). It then routes by regex intent to `Memory.search` or `IncidentManager.search`. `_evidence_rows()` **re-parses the question independently** to build the evidence table, so the answer and the evidence table are produced by two parallel code paths that could disagree. Answers cite times and places but **no frame or incident IDs**.

**10. Biggest architectural limitations** (ordered by impact)

1. **Evidence is not referenced by ID.** `RuleHit` has no frame/detection ID. `Incident` stores only a frame *count*. The dashboard reconstructs incident evidence by matching `incident_key` within the incident's time window (`dashboard_app.evidence`). This blocks the core goal of citing observation IDs in AI output.
2. **Confirmed false positive in loitering (rule 4).** `entity_key` ignores location, and dwell is computed across locations. Repro: "A worker walking near the gate" at Gate A at 10:00, the same sentence at Gate B at 10:10 → **HIGH "Person loitering at Gate B … The same person has stayed at Gate B for 10 minutes."** Any two person sightings within 30 minutes anywhere are treated as one continuous presence.
3. **No persistence of incidents, notifications or reviews**, so there can be no audit trail.
4. **Incident status conflates "correlation window expired" with workflow state.** The target lifecycle (NEW → ACKNOWLEDGED → INVESTIGATING → RESOLVED → CLOSED) needs a separate field. Auto-close must not mark something "resolved".
5. **Dashboard owns domain logic**: evidence reconstruction, frame severity (`frame_level` assumes `frame_id - 1 == list index`), zone metrics, execution trace and review state all live in the UI file.
6. **Identity is over-claimed.** `entity_key` treats every uncoloured "person" as one entity, and rule texts say "the same person". Only text is available, so identity cannot be established.
7. **Visit and dwell tracking reset at midnight** (`day` filter). A person present 23:50 → 00:05 restarts at visit 1, dwell 0. This delays night loitering detection, exactly when it matters.
8. **Thread safety.** The handoff states memory uses `check_same_thread=False` **plus a `threading.RLock`**. Only the first is true: **there is no lock**. It is safe today only because each Streamlit session owns a private in-RAM DB and reruns are sequential. A shared or file-backed DB (FastAPI, background workers) will need the lock or a connection-per-request design.
9. No logging, no config file or env-based settings, no IDs on observations, no source/camera abstraction.
10. Minor UI issues: the sidebar battery colour uses `DEFAULT.battery_low_pct` rather than the configured threshold. The header reads "AUTONOMOUS SECURITY INTELLIGENCE" although nothing is autonomous. The "AI agents" page labels deterministic modules "Risk analyst" and "Incident investigator" agents (marked ACTIVE). Fonts load from Google at runtime, which fails offline and leaks usage to a third party.

**11. Best first LLM use case.**
**Incident explanation.** Its input is small and fully structured (one incident, its rule hits, its evidence frames). It is read-only, and its output can be validated mechanically: every cited `OBS-n`/`INC-n` must exist in the supplied context. A deterministic template remains the fallback. It requires limitation 1 to be fixed first.

**12. LangGraph now or later?**
**Later.** The first workflows are linear (retrieve → prompt → validate → fall back). A plain Python function with a typed state object covers them, has no new dependency and is easier to test. Re-evaluate at Phase 4 when there is real branching, checkpointed human approval, or resumable multi-step runs.

**13. First agent workflows.**
(a) *Incident explanation*: deterministic retrieval, one LLM call, citation validation. (b) *Shift handover report*: deterministic aggregation of open incidents and recent notifications, then LLM narration with facts and interpretations separated. (c) *Copilot with read-only tools* (search_observations, get_incident, get_zone_activity), with the current `qa.py` as the fallback router.

**14. What must stay deterministic.**
Parsing baseline, visit/dwell computation, all seven rules and their severities, incident correlation and escalation, notification emission, lifecycle transitions and their authorisation, counts and statistics shown in the UI. An LLM may explain and recommend. It never sets a level or status.

**15. What goes behind FastAPI interfaces (later).**
Ingest observation; query observations/detections; list/get incidents with evidence; incident lifecycle transitions, notes and assignment; notifications; rule config read/update (approval-gated); Q&A/explanation endpoints; health. The `Brain` and repositories must be importable without Streamlit first.

**16. Complete before a React migration.**
Evidence IDs end to end; persistent incidents, notes and audit log in SQLite; the incident lifecycle service; domain logic moved out of `dashboard_app.py`; a restored dashboard test suite; the first LLM feature working behind a provider interface. Migrating the UI before these exist would just move the same gaps into TypeScript.

## 5. Feature inventory: real vs. placeholder

| Workspace | Real (data-driven) | Placeholder / static / session-only |
|---|---|---|
| Command Center | KPIs, severity/location filters, focus table, CSV, patrol timeline, risk donut, priority queue, notifications | "AI operations layer" cards are hard-coded text |
| Live Operations | Observation table with level/zone filters, notification stream | "Live" = replay of the scripted day |
| Warehouse Map | Per-zone counts and highest level, zone drill-down | 2×2 card grid, not a floor plan (the UI says so) |
| Incident Center | Cards, filters, evidence table (time-window heuristic), rule list, timeline | Reviewer, notes, acknowledge are session-only |
| AI Agents | Execution trace derived from frames/hits | Module cards are static; deterministic modules shown as "agents" |
| Analytics | Hourly activity, risk by zone, severity donut, incident table | — |
| AI Copilot | `qa.py` with evidence rows, question history | No LLM (labelled correctly) |
| Event Explorer | Filters, search, CSV, frame log | — |
| System Settings | Threshold display, replay/reset | Integration list is static text |

## 6. Technical debt (prioritised)

| # | Item | Risk | Effort |
|---|---|---|---|
| 1 | Loitering false positive across locations | High (false HIGH alert) | S |
| 2 | No frame IDs on hits/incidents | High (blocks AI citations) | S |
| 3 | Dashboard test suite missing | High (no UI regression net) | S |
| 4 | No git baseline / no `.gitignore` | High (no rollback) | XS |
| 5 | Incidents/notifications/reviews not persisted | High | M |
| 6 | Workflow status conflated with correlation close | Medium | M |
| 7 | Domain logic inside `dashboard_app.py` | Medium | M |
| 8 | Midnight reset of visits/dwell | Medium | S |
| 9 | No RLock; in-RAM DB only | Medium (later) | S |
| 10 | Q&A answer and evidence built by separate parsers | Medium | S |
| 11 | No logging/config; unpinned requirements; README out of date | Low | S |
| 12 | "Autonomous" header wording, agent labelling, battery colour, external fonts | Low | XS |

## 7. Implementation plan

**Milestone 1: Evidence integrity (Phase 1, low risk). Done 2026-12-07, 118 tests passing**
- Fix the cross-location loitering false positive (per-location presence tracking for dwell, also across midnight).
- Carry `frame_id` on every `RuleHit` and `FrameResult`, and keep `evidence_frame_ids` on every `Incident`.
- Restore a dashboard smoke/regression test suite.
- Add `.gitignore`. Correct the README test count.

**Milestone 2: Persistence and incident workflow (Phase 1–2)**
- Repository layer over SQLite for incidents, incident↔frame links, notifications, notes and audit log, with transactional writes and an `RLock`. File-backed DB path from config.
- Separate `correlation_state` (active/quiet) from `workflow_status` (NEW → ACKNOWLEDGED → INVESTIGATING → RESOLVED → CLOSED), with a transition table and tests.
- Move evidence, zone metrics and trace building out of the dashboard into a service module.

**Milestone 3: First LLM feature (Phase 3)**
- `llm/` package: `LLMProvider` protocol, an Ollama adapter (local, no cost, already installed), an Anthropic adapter when a key is configured, timeouts/retries, and a deterministic fallback.
- Incident explanation with JSON output and citation validation. The dashboard shows "AI interpretation" separately from facts.

**Milestone 4: Tool registry and read-only copilot (Phase 4)**
- Typed read-only tools over the repositories, an agent-run trace table, and `qa.py` as the fallback. Re-evaluate LangGraph here.

Milestones 5+ (RAG over notes/SOPs, live integrations, FastAPI + React) follow the handoff roadmap once the above exist.
