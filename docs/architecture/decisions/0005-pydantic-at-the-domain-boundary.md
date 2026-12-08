# ADR 0005: Pydantic models for observations; dataclasses elsewhere in the domain

Status: accepted (2026-12-08)

## Context
"The domain must not depend on frameworks." `Observation`, `Detection`, and
`ParsedObservation` were already Pydantic models, and their constraints (battery
0–100, altitude ≥ 0, known object types) are validation rules the tests rely on.

## Decision
Keep those three as Pydantic models in `domain/observations.py`. Pydantic is a
validation library, not an application framework: it has no I/O and no UI. All
other domain types (`Sighting`, `RuleHit`, `Incident`, `Notification`, `RuleConfig`)
remain dataclasses. The architecture test forbids Streamlit, FastAPI, SQL drivers,
pandas, Altair, and LLM SDKs in the domain, but allows Pydantic.

## Alternatives
Rewriting them as dataclasses plus hand-written validation: more code and a risk
of behaviour change, for no practical isolation gain.

## Consequences
API schemas can reuse or wrap these models. Pydantic is a domain dependency,
deliberately.
