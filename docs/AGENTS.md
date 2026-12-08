# Agent architecture (planned, not implemented)

**Status: no LLM, agent runtime, or tool registry exists in this codebase.**
The dashboard's "AI agents" page shows a capability map and the execution trace
of the deterministic pipeline. This document defines the boundaries future agent
work must respect.

## Principles

- Agents are specialised and few. Two agents must not do the same job under
  different names.
- Agents call **application use cases** through typed tools. They never import
  infrastructure or touch a database connection.
- Prefer deterministic code. Use an LLM only where language understanding or
  generation adds real value.
- Every run is recorded: agent, workflow ID, start/finish, input references,
  tools called, model/provider, token usage, errors, retries, approvals, outcome.
  Raw prompts are not stored when they could contain sensitive data.
- Workflows are controlled graphs with a step limit, not open-ended loops.

## Planned order

| Milestone | Capability | Shape |
|---|---|---|
| 3 | Incident explanation | Deterministic retrieval (`incident_evidence`) → one LLM call → citation validation → deterministic fallback |
| 3 | Shift handover / daily report | Deterministic aggregation → LLM narration that separates *facts* from *interpretation* |
| 4 | Read-only copilot | Typed tools (`search_observations`, `get_incident`, `get_zone_activity`, …) with `application/copilot.py` as fallback |
| 4+ | Response planning | Proposes actions as records that need human approval; never executes them |

## Placement

```
src/aegis/
  application/ports.py           LLMProvider protocol (structured output, timeouts, usage)
  infrastructure/llm/            provider adapters (Ollama first, then Anthropic, OpenAI-compatible)
  agents/                        tools, typed state, workflows, prompts (call application only)
```

LangGraph will be evaluated in Milestone 4, once workflows need branching,
checkpointing, or resumable human approval. Until then, plain typed Python
functions are simpler and easier to test. See ADR 0004.

## Safety boundaries

See [SECURITY.md](SECURITY.md). In short: read-only tools first, human approval
for consequential actions, no arbitrary SQL/code/shell/network access,
observation text treated as untrusted data, and every claim tied to evidence IDs.
