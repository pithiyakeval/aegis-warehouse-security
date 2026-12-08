# ADR 0001: Modular monolith with Clean Architecture layers

Status: accepted (2026-12-08)

## Context
AEGIS started as ten flat modules plus a 1,138-line Streamlit file holding UI,
evidence lookup, metrics, and validation. Upcoming work (persistence, an API,
LLM providers, agents) would each have to reach into that tangle.

## Decision
One Python package `src/aegis` with layers `domain`, `application`,
`infrastructure`, `interfaces`, `bootstrap`, plus `core`. Dependencies point
inward, and `tests/unit/test_architecture.py` enforces this. A single deployable
unit; no services.

## Alternatives
- *Keep the flat layout*: cheapest now, but every new capability couples to Streamlit.
- *Microservices*: separate deployables for ingestion/rules/UI. Unjustified at this
  scale; adds network failure modes and operations work with no benefit yet.

## Consequences
Clear places for future work and testable seams. Imports are longer, and some
small modules exist, but no module exists without real code.
