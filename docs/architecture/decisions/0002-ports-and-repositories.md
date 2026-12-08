# ADR 0002: Ports for repositories and readers, introduced only when used

Status: accepted (2026-12-08)

## Context
The application needs event memory and a way to read observations. Both will
change: SQLite → PostgreSQL, keyword reader → vision or LLM reader.

## Decision
`application/ports.py` declares `ObservationRepository` and `ObservationReader` as
`typing.Protocol`s. Infrastructure implements them; `bootstrap/container.py`
injects them into `SecurityPipeline`. Visit and presence *decisions* moved to pure
functions in `domain/sightings.py`; the repository only queries and stores.
Incident, notification, note, audit, and agent-run repositories are **not** created
yet: incidents remain in-memory domain objects until Milestone 2 persists them.

## Alternatives
- Abstract base classes: more ceremony. Protocols allow structural typing, and
  mypy checks them.
- Creating every repository now: empty abstractions with nothing to test.

## Consequences
Swapping storage or reader touches one adapter and one wiring line. Milestone 2
adds its repositories beside the existing one.
