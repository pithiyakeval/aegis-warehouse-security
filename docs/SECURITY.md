# Security design

AEGIS supports decisions about physical security. Its own failures (a false
alert, a missed alert, an invented fact, an unauthorised action) have real
consequences. This document records the current posture and the rules future
work must follow.

## Current posture (honest status)

| Area | Status |
|---|---|
| Input | Scripted text and operator-typed text only. No camera, drone, or network ingestion |
| Validation | Pydantic field constraints on `Observation`, plus `validate_observation` (non-blank, time-ordered) |
| Output escaping | Every dynamic value rendered as HTML in the dashboard goes through `html.escape` (`components/cards.esc`) |
| SQL | Parameterised queries only. No string-built SQL from user input |
| Concurrency | One SQLite connection per repository, guarded by an `RLock`; writes are transactional |
| Secrets | None used. Configuration comes from environment variables; `.env*` files are git-ignored |
| Authentication / roles | **Not implemented.** Anyone who can open the dashboard or reach the API can use every control and endpoint |
| HTTP API | FastAPI on `127.0.0.1:8000` by default. Unauthenticated. Mission create/lifecycle and correlation writes only; no delete, no frame/telemetry upload. See [HTTP API](#http-api) |
| Audit log | **Not implemented.** Review notes and acknowledgements are session-local |
| Persistence | Observations only, and only if `AEGIS_DATABASE_PATH` is a file. Incidents are in memory |
| External calls | The dashboard stylesheet loads fonts from Google Fonts. Nothing else leaves the machine |

**Do not use this prototype as a live security or emergency-dispatch system.**

## HTTP API

What the REST API (`interfaces/api`, [API.md](API.md)) does today:

- **No authentication or authorisation.** It does not pretend to have any: no
  security scheme is declared in OpenAPI. It binds to `127.0.0.1` by default
  (`AEGIS_API_HOST`). Binding it to another interface exposes every endpoint,
  including writes, to anyone who can reach the port.
- **CORS is off** unless `AEGIS_API_CORS_ORIGINS` lists exact origins. `*` is refused,
  credentials are not allowed, and only GET and POST are permitted.
- **Validated input.** Mission and frame IDs must match a strict pattern (no `/`,
  `..`, spaces or quotes) and are checked before any lookup. Bodies forbid unknown
  fields, so `simulated` and `status` cannot be set directly. Page sizes are capped
  at 100, and search text at 200 characters. Search text is bound as an SQL
  parameter and matched literally (`%`, `_` and quotes are data). No parameter is
  used as a file path.
- **No information leaks.** Errors are `{"error": {code, message, details}}`. 500 and
  503 messages are fixed strings. SQL, file paths, stack traces, environment values
  and rejected input are not returned. Unexpected failures are logged with the
  `X-Request-ID`, which is the only detail the client receives. `/health` reports
  whether the database is available and persistent, never where it is.
- **No destructive endpoints.** There is no delete. The simulated demo mission is
  removed only by the CLI (`scripts/load_demo_mission.py --reset`), which refuses
  real missions.
- **Not implemented, required before any network exposure:** authentication
  (e.g. OIDC or API keys from a secret store, never hardcoded), role checks in the
  application use cases (planned roles below), rate limiting, TLS via a reverse
  proxy, an audit log of API writes (who, what, when), and request size limits at
  the proxy.

## Rules for future work

1. **Deterministic rules are the authority.** An LLM may explain or recommend. It
   never sets a severity, opens or closes an incident, or overrides a rule.
2. **Human approval for consequential actions**: closing a critical incident,
   escalation, dispatch, external notifications, drone operation, rule changes,
   permission changes.
3. **Least-privilege tools.** Agents start with read-only, typed tools that call
   application use cases. No arbitrary SQL, Python, shell, filesystem, or network
   access. Agents never touch database connections.
4. **Untrusted input stays data.** Observation text, notes, and documents can
   contain prompt-injection attempts. They are passed to models as quoted data,
   never as instructions, and they cannot change tool permissions.
5. **Evidence or silence.** Generated statements must cite existing `OBS-n` /
   incident IDs, and citations are validated mechanically. Missing evidence is
   reported as missing.
6. **Secrets** come from environment variables or a secret manager. They are never
   committed, logged, or sent to the browser.
7. **Planned roles**: Security Operator, Shift Supervisor, Security Administrator,
   System Administrator. Authorisation is enforced in application use cases, not
   in the UI.
8. **Audit everything consequential**: who, what, when, why, and with what evidence.
   Audit records are append-only.

## Reporting a problem

This is a private prototype. Report security issues directly to the project owner.
