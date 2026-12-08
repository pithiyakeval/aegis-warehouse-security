# ADR 0004: Provider-independent LLM port; no LangGraph yet

Status: accepted (2026-12-08). Implementation is deferred to Milestone 3.

## Context
AEGIS will use LLMs (local Ollama is available; Anthropic and OpenAI-compatible
providers later). Provider SDK objects must not leak into use cases, and LLM output
must never override deterministic rules.

## Decision
An `LLMProvider` protocol in `application/ports.py` exposing structured operations
(prompt + JSON schema → validated result, with timeout, retry, and usage metadata).
Adapters live in `infrastructure/llm/`. The first use case is evidence-grounded
incident explanation, with mechanical citation validation and a deterministic
fallback. LangGraph is re-evaluated in Milestone 4, when workflows need branching,
checkpointing, or resumable human approval.

## Alternatives
- Calling one SDK directly from use cases: provider lock-in, hard to test.
- LangChain/LangGraph from day one: dependency weight before any multi-step
  workflow exists.

## Consequences
No AI dependencies are installed today. Optional extras (`llm`, `api`) are added
to `pyproject.toml` by the milestones that need them.
