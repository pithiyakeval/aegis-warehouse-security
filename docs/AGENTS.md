# Agent architecture

**Status: one language-model feature exists, the AI analyst** (see
[AI_AGENT_ARCHITECTURE.md](AI_AGENT_ARCHITECTURE.md)). It is a single, bounded,
operator-triggered loop: a model (Ollama) chooses among nine read-only evidence tools, and
AEGIS executes them and validates the citations. There is no autonomous agent, multi-agent
system or workflow engine. The dashboard's "AI agents" page shows the deterministic pipeline's
components and execution trace. This document defines the boundaries agent work must respect;
the plan below is kept for reference and was only partly followed.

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

## Placement (as built)

```
src/aegis/
  domain/llm.py                  chat DTOs shared by the port and the adapter
  application/analyst/llm.py     ChatModel protocol (tools, JSON-schema output, max tokens, status)
  application/analyst/tools.py   the nine typed read-only tools (call EvidenceService / MissionQueries)
  application/analyst/agent.py   the bounded loop, prompts and citation validation
  infrastructure/llm/ollama.py   the Ollama adapter (the only provider)
```

The planned `agents/` package was not created: the tools and the loop are application
use cases like the others, and the architecture test keeps LLM SDKs out of that layer.

LangGraph will be evaluated in Milestone 4, once workflows need branching,
checkpointing, or resumable human approval. Until then, plain typed Python
functions are simpler and easier to test. See ADR 0004.

## Safety boundaries

See [SECURITY.md](SECURITY.md). In short: read-only tools first, human approval
for consequential actions, no arbitrary SQL/code/shell/network access,
observation text treated as untrusted data, and every claim tied to evidence IDs.
