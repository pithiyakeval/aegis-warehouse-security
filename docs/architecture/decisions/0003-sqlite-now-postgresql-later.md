# ADR 0003: SQLite now, PostgreSQL later

Status: accepted (2026-12-08)

## Context
Data volume is tiny (scripted demo). Production will need concurrent writers,
durable incidents, and an audit log.

## Decision
Keep SQLite (stdlib, zero setup) behind `ObservationRepository`. The connection
uses `check_same_thread=False` (Streamlit uses a different thread per action) and
an `RLock` serialises every use, so one repository is safe to share between
threads. Writes are transactional. Schema changes are additive, idempotent
migrations in `schema.py` that run before the schema script, so older database
files are upgraded, never discarded. The database path comes from
`AEGIS_DATABASE_PATH` (default `:memory:`).

## Alternatives
- PostgreSQL now: needs a server and drivers before persistence of incidents exists.
- SQLAlchemy/Alembic now: worthwhile once there are several tables and two
  dialects. Revisit in Milestone 2.

## Consequences
No setup for development. PostgreSQL arrives as a second adapter implementing the
same ports; domain and application code do not change.
