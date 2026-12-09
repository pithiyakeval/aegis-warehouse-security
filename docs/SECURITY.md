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
| Secrets | One optional secret: `AEGIS_OLLAMA_API_KEY`, for a hosted model endpoint. Read from the environment only, hidden from `repr`, shown as "set (hidden)" in the dashboard, never logged or returned. `.env*` files are git-ignored |
| Authentication / roles | **Not implemented.** Anyone who can open the dashboard or reach the API can use every control and endpoint |
| HTTP API | FastAPI on `127.0.0.1:8000` by default. Unauthenticated. Mission create/lifecycle and correlation writes, plus a localhost-only mission analysis and AI analyst; read-only evidence. No delete, no frame/telemetry upload, no review writes. See [HTTP API](#http-api) |
| Audit log | Mission-incident review changes (status, assignment, notes) are stored with an append-only audit trail (`incident_audit`, cited as `AUD-n`). The actor is a typed name, **not an authenticated identity**. The scripted-day replay's review state is session-local |
| Persistence | With `AEGIS_DATABASE_PATH` set to a file: observations, missions, frames, telemetry, mission analyses (incidents, notifications, rule-hit basis) and reviews. The scripted-day replay's incidents are in memory |
| Database upgrades | Before a file database is migrated, a verified backup is written next to it (`*.pre-v<N>-*.backup.db`); without one the upgrade is refused. Backups hold the same data as the database: protect and delete them like it. They are git-ignored |
| External calls | The dashboard stylesheet loads fonts from Google Fonts. The AI analyst sends the question, mission evidence excerpts and tool results to the configured model endpoint (`AEGIS_OLLAMA_BASE_URL`): local Ollama by default, so nothing leaves the machine; a hosted endpoint receives that evidence |
| AI analyst | A language model chooses among nine read-only tools; AEGIS executes them. No SQL, file, shell or network tool exists. Cited evidence IDs are validated before display. It writes nothing. See [AI analyst](#ai-analyst-language-model) |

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
- **One evidence write, localhost only (D8).** `POST /missions/{id}/analysis` runs the
  deterministic analysis. It is mounted only when the bind address (`AEGIS_API_HOST`, or
  `aegis-api --host`) is a loopback address, and it refuses every client whose socket address is
  not loopback (`403 LOCALHOST_ONLY`). It is idempotent and never replaces a stored analysis.
  The check trusts the TCP client address: a reverse proxy or port forward **on the same
  machine** makes remote clients look local, so do not put one in front of the API before
  authentication exists. Review changes have no API endpoint.
- **Evidence reads are read-only and honest.** Evidence IDs are validated against a strict
  pattern and resolved by exact match; an ID with two stored readings is reported as
  ambiguous, never guessed, and session IDs (`OBS-n`, `INC-n`) are never served as evidence.
  Responses state provenance (simulated data, text-based perception) and limitations. Frame
  descriptions and review notes in responses are untrusted text.
- **No destructive endpoints.** There is no delete. The simulated demo mission is
  removed only by the CLI (`scripts/load_demo_mission.py --reset`), which refuses
  real missions.
- **Not implemented, required before any network exposure:** authentication
  (e.g. OIDC or API keys from a secret store, never hardcoded), role checks in the
  application use cases (planned roles below), rate limiting, TLS via a reverse
  proxy, an audit log of API writes (who, what, when), and request size limits at
  the proxy.

## AI analyst (language model)

How the rules below are applied to the one language-model feature
([AI_AGENT_ARCHITECTURE.md](AI_AGENT_ARCHITECTURE.md)):

- **Read-only, typed tools only.** The model can request nine tools with Pydantic-validated
  arguments (unknown fields rejected, limits capped). They call `EvidenceService` and
  `MissionQueries`; the mission is fixed by the operator, and evidence of another mission is
  refused. There is no SQL, write, shell, file or network tool. At most 4 rounds and 8 tool
  executions per question.
- **Evidence or silence.** Every cited ID must have been returned by a tool for this question
  (or re-verified from an earlier turn); others are removed and listed. Findings with no valid
  evidence are dropped. The model's text is labelled as interpretation; incident levels shown
  come from the stored deterministic analysis.
- **No authority.** The analyst cannot change severities, incidents, reviews or notifications,
  and dispatches nothing.
- **Prompt injection.** Frame descriptions and notes reach the model only as tool results
  (data). A crafted description could still mislead the model's wording; it cannot widen the
  tools, reach other missions, or get an unverified ID shown. This residual risk is why model
  text is labelled as interpretation.
- **Exposure.** The API routes exist only on a loopback-bound API and answer only local
  clients. A deployed dashboard has no login: anyone with its URL can ask questions, which
  spends model tokens. Never expose a local Ollama (port 11434) to the internet; use a hosted
  endpoint with an API key instead (docs/DEPLOYMENT.md).
- **Provider keys.** `AEGIS_OLLAMA_API_KEY`, `GROQ_API_KEY` and `GEMINI_API_KEY` come only from the environment.
  They are excluded from `Settings` reprs, shown on the settings page only as "set (hidden)",
  and never logged; the Groq and Gemini adapters also redact their key if it is echoed in an error. The fallback status shows only whether the Gemini key is set. `AEGIS_GROQ_BASE_URL` must be `https://`
  (plain `http://` only to localhost), so the key is not sent in clear text. `.env.example`
  holds an empty placeholder only.
- **Model reasoning.** Groq GPT-OSS returns a separate reasoning text. It is kept only to send
  back to Groq on the next tool round. It is not shown, stored in the conversation, returned
  by the API or logged.
- **Failures are explicit.** An unavailable, missing or slow model is reported
  (`LLM_UNAVAILABLE`); nothing is generated in its place.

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
5. **Evidence or silence.** Generated statements must cite stored evidence IDs
   (ADR 0007), validated mechanically with `EvidenceService.resolve` and, for an
   incident, restricted to its dossier's `allowed_ids`. Session references (`OBS-n`,
   `INC-n`) are not evidence. Missing evidence is reported as missing.
6. **Secrets** come from environment variables or a secret manager. They are never
   committed, logged, or sent to the browser.
7. **Planned roles**: Security Operator, Shift Supervisor, Security Administrator,
   System Administrator. Authorisation is enforced in application use cases, not
   in the UI.
8. **Audit everything consequential**: who, what, when, why, and with what evidence.
   Audit records are append-only.

## Reporting a problem

This is a private prototype. Report security issues directly to the project owner.
