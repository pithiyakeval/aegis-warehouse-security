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
| Secrets | Model keys (`AEGIS_OLLAMA_API_KEY`, `GROQ_API_KEY`, `GEMINI_API_KEY`), the Turso token (`TURSO_AUTH_TOKEN`) and the API keys (`AEGIS_API_KEY`, `AEGIS_API_READ_KEY`). Read from the environment only, hidden from `repr`, shown as "set (hidden)" in the dashboard, never logged or returned. `.env*` files are git-ignored |
| Authentication / roles | **API:** bearer API keys, an operator key (`AEGIS_API_KEY`, every operation) and an optional read-only key (`AEGIS_API_READ_KEY`, GET/HEAD). Required by `AEGIS_ENV=production` on a non-loopback host. Single-tenant: no per-mission permissions, no user identities. **Dashboard:** no login; anyone who can open it can use every control |
| HTTP API | FastAPI on `127.0.0.1:8000` by default. Mission create/lifecycle and correlation writes, the mission analysis and the AI analyst (operator key, or localhost without keys); read-only evidence. No delete, no frame/telemetry upload, no review writes. See [HTTP API](#http-api) |
| Audit log | Mission-incident review changes (status, assignment, notes) are stored with an append-only audit trail (`incident_audit`, cited as `AUD-n`). The actor is a typed name, **not an authenticated identity**. The scripted-day replay's review state is session-local |
| Persistence | With `AEGIS_DATABASE_PATH` set to a file: observations, missions, frames, telemetry, mission analyses (incidents, notifications, rule-hit basis) and reviews. The scripted-day replay's incidents are in memory |
| Database upgrades | Before a file database is migrated, a verified backup is written next to it (`*.pre-v<N>-*.backup.db`); without one the upgrade is refused. Backups hold the same data as the database: protect and delete them like it. They are git-ignored |
| External calls | The dashboard stylesheet loads fonts from Google Fonts. The AI analyst sends the question, mission evidence excerpts and tool results to the configured model endpoint (`AEGIS_OLLAMA_BASE_URL`): local Ollama by default, so nothing leaves the machine; a hosted endpoint receives that evidence |
| AI analyst | A language model chooses among nine read-only tools; AEGIS executes them. No SQL, file, shell or network tool exists. Cited evidence IDs are validated before display. It writes nothing. See [AI analyst](#ai-analyst-language-model) |

**Do not use this prototype as a live security or emergency-dispatch system.**

## HTTP API

What the REST API (`interfaces/api`, [API.md](API.md)) does today:

- **API-key authentication (`interfaces/api/security.py`).** With `AEGIS_API_KEY` set, every
  route except `/api/v1/health` and `/api/v1/health/live` needs `Authorization: Bearer <key>`;
  otherwise `401 UNAUTHORIZED` (with `WWW-Authenticate: Bearer`). Keys are at least 32
  characters, compared in constant time, and never logged: logs and rate-limit buckets use a
  12-hex-character SHA-256 fingerprint. `AEGIS_API_READ_KEY` (optional, must differ) may only
  use GET/HEAD; other methods get `403 FORBIDDEN`. Mission analysis and the AI analyst need
  the operator key.
- **Production refuses to run without it.** `AEGIS_ENV=production` with a non-loopback
  `AEGIS_API_HOST` and no `AEGIS_API_KEY` stops at start-up. Without keys (development) the API
  is unauthenticated: keep it on `127.0.0.1` (the default); binding it elsewhere exposes the
  mission create/lifecycle writes to anyone who can reach the port.
- **Authorization is per role, not per mission.** AEGIS is single-tenant: a valid key may read
  every mission. No security scheme is declared in OpenAPI (the description states the
  scheme), so Swagger UI's "Try it out" sends no key.
- **Rate limits (when keys are set).** Per key, a sliding 60-second window:
  `AEGIS_API_RATE_LIMIT_PER_MINUTE` (default 120) for all requests and
  `AEGIS_API_ANALYST_RATE_LIMIT_PER_MINUTE` (default 6) for analyst questions; 20 failed
  authentications per minute per client address. Over a limit: `429 RATE_LIMITED` with
  `Retry-After`. The limits are process-local (one instance, one limiter). Behind Render's
  proxy the client address is the proxy's, so the failed-authentication limit is shared by
  all unauthenticated callers; it never blocks a valid key.
- **Security headers.** `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`,
  `Referrer-Policy: no-referrer`, a `default-src 'none'` Content-Security-Policy and
  `Cache-Control: no-store` on API responses (not on `/docs`), and HSTS in production.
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
- **One evidence write (D8).** `POST /missions/{id}/analysis` runs the deterministic analysis.
  With API keys it needs the operator key. Without keys it is mounted only when the bind
  address (`AEGIS_API_HOST`, or `aegis-api --host`) is a loopback address, and it refuses every
  client whose socket address is not loopback (`403 LOCALHOST_ONLY`); that check trusts the TCP
  client address, so a reverse proxy or port forward **on the same machine** makes remote
  clients look local. It is idempotent and never replaces a stored analysis. Review changes
  have no API endpoint.
- **Evidence reads are read-only and honest.** Evidence IDs are validated against a strict
  pattern and resolved by exact match; an ID with two stored readings is reported as
  ambiguous, never guessed, and session IDs (`OBS-n`, `INC-n`) are never served as evidence.
  Responses state provenance (simulated data, text-based perception) and limitations. Frame
  descriptions and review notes in responses are untrusted text.
- **No destructive endpoints.** There is no delete. The simulated demo mission is
  removed only by the CLI (`scripts/load_demo_mission.py --reset`), which refuses
  real missions.
- **Not implemented:** user identities (OIDC) and per-mission authorization, role checks in
  the application use cases (planned roles below), an audit log of API writes (who, what,
  when), a shared (multi-instance) rate limiter, and request size limits. TLS is terminated by
  the hosting platform (Render) and is not configured by AEGIS.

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
- **Exposure.** The API routes need the operator key (and are rate limited per key); without
  keys they exist only on a loopback-bound API and answer only local clients. A deployed
  dashboard has no login: anyone with its URL can ask questions, which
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
