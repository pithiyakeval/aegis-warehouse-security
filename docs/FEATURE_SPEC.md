# Feature specification: AI analyst

## Problem

A security operator reviewing a drone patrol has stored frames (text descriptions),
telemetry, rule hits and incidents, spread over several screens. Answering "what happened at
Gate A, and how sure are we?" means searching, cross-referencing times and opening incident
dossiers by hand. The AI analyst does that investigation on request and shows its work.

## Users

- **Security operator.** Asks questions about a finished patrol and reviews the cited evidence.
- **Shift supervisor / reviewer.** Checks why the analyst said something: which tools ran,
  which records back each finding, what is uncertain.

## Scope

In scope:

- Questions about **one stored mission at a time**, asked in the dashboard (AI analyst
  workspace) or through the localhost API.
- A language model (Ollama, default `ministral-3:3b`) that chooses among **nine read-only
  evidence tools**; AEGIS executes them through `EvidenceService` and `MissionQueries`.
- A **structured answer**: answer, summary, findings (title, explanation, severity, time,
  evidence IDs, and the stored records behind them), incidents, recommendations, tools used,
  limitations, confidence.
- **Follow-up questions** in the same conversation.
- **Honest status**: the model is shown as connected only when probed as reachable,
  installed and able to call tools.

Out of scope (not built):

- Computer vision. Frames are text descriptions (simulated perception), and the analyst
  never claims otherwise.
- Identity or entity tracking. Repeated descriptions are reported as repeated
  descriptions, not as the same person or vehicle.
- Any write or action: changing severities, incidents or reviews, notifications, dispatch,
  drone control.
- Multi-agent orchestration, autonomous runs, multiple LLM providers, authentication.

## User flow (dashboard)

1. Open **Intelligence → AI analyst**. The status row shows the probed model state.
2. Pick a mission. If it has not been through the deterministic security analysis, the page
   says so and offers **Run deterministic security analysis**; without it the analyst can
   still read frames and telemetry but there are no incidents.
3. Pick a demonstration question or type one; press **Investigate**.
4. The answer appears with confidence, findings and severity, the stored records behind each
   finding, retrieved incidents, recommendations, limitations, any removed citations, and the
   table of tools executed.
5. Ask a follow-up; earlier answers stay listed. **New conversation** starts over.

## Functional requirements

| ID | Requirement | Implemented in | Verified by |
|---|---|---|---|
| FR-1 | The model chooses tools through native tool calling; AEGIS executes the calls and returns the results | `application/analyst/agent.py` | `test_agent.py::test_requested_tools_are_executed…` |
| FR-2 | Nine tools: `search_frames`, `get_frame_details`, `get_mission_details`, `search_telemetry`, `get_mission_timeline`, `get_correlated_evidence`, `search_incidents`, `get_incident_details`, `get_mission_summary` | `application/analyst/tools.py` | `test_tools.py` (each tool on real data) |
| FR-3 | Tool arguments are validated; invalid arguments, unknown tools and missing evidence return an error result the model can read | `tools.py` argument models | `test_tools.py::test_invalid_arguments…`, `…missing_evidence…` |
| FR-4 | Tools read through the application services only; no SQL, no direct database access by the model | `tools.py` | `test_tools.py::test_tools_never_touch_sql_directly`, architecture test |
| FR-5 | Evidence of another mission is refused | `AnalystTools._own` | `test_tools.py::test_evidence_of_another_mission_is_refused` |
| FR-6 | At most 4 rounds and 8 tool executions per question; at most 10 results per search | `agent.py`, `tools.py` | `test_agent.py::test_rounds_are_bounded`, `…tool_executions_are_bounded`, `test_tools.py::test_search_results_are_capped` |
| FR-7 | The answer follows a fixed schema; an unusable answer is retried once, then reported as no answer | `schemas.py`, `agent.py` | `test_agent.py::test_an_unusable_answer…`, `…no_valid_answer…` |
| FR-8 | Only evidence IDs retrieved in this question (or re-verified from earlier turns) may be cited; others are removed and listed | `agent.py::_validated` | `test_agent.py::test_citations_that_were_not_retrieved…` |
| FR-9 | Finding times must match retrieved records | `agent.py::_validated` | `test_agent.py::test_a_time_not_in_the_evidence…` |
| FR-10 | Facts (stored records, incidents, tool trace) are kept apart from interpretation (model text) | `schemas.py`, workspace | `test_agent.py::test_the_answer_is_structured…` |
| FR-11 | Follow-up questions keep context; earlier citations are re-verified | `Conversation`, `agent.py` | `test_agent.py::test_a_follow_up…`, `…tampered_conversation…` |
| FR-12 | Model availability is probed, not assumed; failures give a clear reason and no answer | `infrastructure/llm/ollama.py` | `test_llm_provider.py`, `test_analyst_api.py::test_a_disabled_model…` |
| FR-13 | Dashboard workspace: mission, status, questions, answer, findings, evidence, tools, follow-ups | `workspaces/ai_analyst.py` | `test_analyst_dashboard.py` |
| FR-14 | API: status and ask endpoints, localhost-only, absent on a public bind | `interfaces/api/routers/analyst.py` | `test_analyst_api.py` |
| FR-15 | The analyst writes nothing to the database | all of the above | `test_analyst_api.py::test_the_analyst_writes_nothing` |

## Non-functional requirements

- **Configuration** by environment variables only (`AEGIS_LLM_*`, `AEGIS_OLLAMA_*`); the API
  key is never logged, shown or returned.
- **No new dependencies.** Ollama is called with the standard library.
- **Timeouts** per model request (`AEGIS_LLM_TIMEOUT_SECONDS`, default 90 s). On a CPU-only
  laptop a question takes minutes (measured in [DEMO_SCENARIOS.md](DEMO_SCENARIOS.md)).
- **Deterministic tests.** The test suite replaces only the model with a scripted one;
  database, services and tools are real. A live smoke test is opt-in.

## Acceptance scenarios

The four demonstration questions, run with the real model and with the scripted model, are
in [DEMO_SCENARIOS.md](DEMO_SCENARIOS.md):

- A: Gate A investigation.
- B: repeated vehicles or people, without identity claims.
- C: full mission summary.
- D: follow-up, "Which evidence supports your most serious finding?"

## Known limitations

- Answers are model interpretation. The model can misphrase a fact even when its citations
  are valid; Scenario A shows one example. Severity in a finding is the model's label; the
  incident level shown beside it is the stored one.
- The 3B model does not always fill the structured `findings`. In Scenario C it answered
  correctly in text but returned no findings, so nothing was cited and confidence was capped
  at 0.5. The incidents table still shows the stored facts.
- Search is literal word matching over text descriptions, widened only by the fixed label
  vocabulary.
- Slow on CPU. On the development laptop one question took several minutes.
- The dashboard has no login. A deployed instance lets anyone with the URL ask questions.
