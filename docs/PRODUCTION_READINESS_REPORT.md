# Production readiness report: AEGIS API on Render

Date: 2026-12-10. Branch: `feature/milestone-3-evidence-chain`, on top of commit `f51e621`.
All changes are uncommitted in the working tree. Nothing has been deployed, and no production
database was read or written during this work.

## Verdict

**Ready for a first, supervised deployment. Not yet verified as production-ready.**

Every local gate passes: tests, lint, strict types, packaging, a clean-install boot, the
deployment configuration checks and the secret scan. The critical security gap found at the
start is closed.

Production readiness is **not claimed**. The deployed service has not been run against Turso,
Groq or Gemini, and those are the parts no local test can prove. The claim can be made once
[PRODUCTION_SMOKE_TEST.md](PRODUCTION_SMOKE_TEST.md) reports `0 failed` against the deployment,
with `--ask`.

## Definition of done

| Requirement | Status | Evidence |
|---|---|---|
| Verified functionality | **Local: yes. Live: no** | full suite below; live smoke pending |
| No critical security issues | Yes (one found and fixed) | section "Security" |
| Traceable evidence | Yes | every cited ID retrieved in the investigation; every evidence item described from its stored record (`test_evidence_quality.py`) |
| Calibrated output | Yes | deterministic caps with a stated basis (AGENT_HARDENING_REPORT.md §4) |
| Tested fallback | Mocked: yes. Live: no | `test_llm_fallback.py`, `test_resilience.py`; the Gemini step in the smoke test |
| Investigation state survives recoverable failures | Yes, within one process | interrupted → 503 with partial evidence → resume without re-running tools; lost on restart |
| Secure API | Yes, for a single tenant | API keys, roles, rate limits, headers, production guards |
| Turso selected in production | Yes | `render.yaml` sets `AEGIS_DATABASE_BACKEND=turso`; a test checks it |
| All tests and checks pass | Yes | section "Gates" |
| Verified Render instructions | Checked against Render's docs (2026-12-10) and a local clean-install boot; **not executed on Render** | RENDER_DEPLOYMENT.md |
| Accurate readiness report | This document | |

## Gates (actual results)

| Gate | Result |
|---|---|
| Baseline, before changes | 1218 passed, 13 skipped; ruff clean; mypy strict clean (119 files) |
| `pytest` (full suite, repo venv) | **1362 passed, 13 skipped, 0 failed** on the combined tree (this work plus the Turso stream's settings-table test) |
| New tests | 142 from this work (tool hardening 50, evidence quality 20, resilience 10, analyst API 4, API security 23, deployment config 17, smoke script 18), plus 2 from the Turso stream (`tests/dashboard/test_system_settings_table.py`: every setting is listed on the settings page; secrets show only "set (hidden)") |
| Skipped tests | 13, all opt-in live tests (Ollama, Groq, Gemini, Turso), which need credentials |
| `ruff check .` | All checks passed (ruff 0.17.6) |
| `mypy --strict src` | no issues in 121 source files (mypy 2.4.1); `scripts/smoke_production.py` is also clean under strict |
| Wheel build | `aegis-0.2.0-py3-none-any.whl`, 127 files, both console scripts, no `.env` or `.db` inside |
| Render build, simulated | fresh venv, Python 3.13.7, `pip install ".[api]"`: succeeded |
| Clean-install boot | the installed `aegis-api` in `AEGIS_ENV=production` (local SQLite file, throwaway key): ready in 3.2 s; health 200; 401 without a key, 200 with it; CSP, HSTS and nosniff present; key absent from logs |
| Production guard, clean install | `AEGIS_ENV=production` without persistent storage refuses to start |
| Memory | about 79 MB working set after start-up with the Groq and Gemini model built, on Windows (Render Free has 512 MB); Streamlit and pandas are not loaded by the API |
| Deployment config | `render.yaml` parsed and checked against Settings, the entry point, the health route and the secret rules (17 tests) |
| Secret scan | 31 changed or new files scanned for Groq, Google, JWT, OpenAI and bearer key patterns, private keys, Turso and Render hosts, and personal e-mails: one match, the deliberate fake `AIza_SECRET_GEMINI_KEY_never_logged` in a test that asserts keys are never logged. No `.env` file in the change set |
| Mutation checks | 7 of 7 caught: 5 in the analyst (AGENT_HARDENING_REPORT.md); 2 in API security (reader write check disabled; key comparison accepting any key) |

## Security

**Critical finding, fixed.** Before this work, binding the API to a public address (as
`aegis-api --host 0.0.0.0` on Render does) exposed mission create, start, complete, fail and
correlate **without any authentication**. Only the analysis write and the analyst were
restricted to localhost.

Now:

- **Authentication.** `Authorization: Bearer` API keys. The operator key (`AEGIS_API_KEY`)
  allows everything; an optional read key (`AEGIS_API_READ_KEY`) allows GET/HEAD only. Keys are
  at least 32 characters and compared in constant time against every key. They are never
  logged: logs carry a 12-character SHA-256 fingerprint.
- **Production guard.** `AEGIS_ENV=production` on a non-loopback host without a key refuses to
  start. A test checks this, and the clean-install boot confirmed it.
- **Authorization.** Mission analysis and the analyst require the operator key. Analyst tools
  stay bound to one mission.
- **Rate limits.** A per-key sliding minute (120 requests; 6 analyst questions), and 20 failed
  authentications per client per minute. A limited request gets `429 RATE_LIMITED` with
  `Retry-After`.
- **Headers.** `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, a
  `default-src 'none'` CSP and `no-store` on API responses, plus HSTS in production.
- **CORS.** Off unless exact origins are listed. When on, `Authorization` is allowed, and CORS
  is the outermost middleware, so a 401 or 429 still carries CORS headers.
- **Health.** `/api/v1/health` and `/api/v1/health/live` are public, and say only
  up/down/persistent.
- **Errors.** No SQL, paths, stack traces, environment values or keys in responses. The new
  401, 403 and 429 responses use the standard error envelope with fixed messages; tests assert
  the exact 401 body and that the key is absent from it.

**Not provided (by design, documented):**

- user identities and per-mission authorization (single-tenant);
- an audit log of API writes;
- request size limits (Render's proxy applies its own);
- an OpenAPI security scheme, so Swagger's "Try it out" sends no key.

## Database

- The API uses 4c's Turso adapter unchanged. On start-up a populated database is **verified,
  never migrated or seeded**. A populated database at another schema version is refused, and
  health answers 503. Only a completely empty database is provisioned, so the URL must be
  checked; RENDER_DEPLOYMENT.md, step 4, covers this.
- No migration is part of this release, so a code rollback needs no database action.
- The production mission `AEGIS-DEMO-001` was not touched. The smoke test only reads it.
- `tests/unit/core/test_config.py` and `tests/integration/database/test_turso_container.py` pass
  unchanged.

## Contract changes (documented and tested)

- **New:** `POST /missions/{id}/analyst/investigations/{investigation_id}/resume`; error codes
  `UNAUTHORIZED` (401), `FORBIDDEN` (403), `RATE_LIMITED` (429) and `INVESTIGATION_NOT_FOUND`
  (404); `503 LLM_UNAVAILABLE` details for interrupted investigations; additive response fields
  (AGENT_HARDENING_REPORT.md §5).
- **Changed meaning:** `confidence` is now calibrated by AEGIS; the model's value is in
  `model_confidence`.
- **Changed access:** with `AEGIS_API_KEY` set, every non-health route needs a key. Without
  keys, local development behaves exactly as before.
- Documented in API.md, SECURITY.md, README.md, DEPLOYMENT.md (Render section) and the Postman
  collection, which now sends `Bearer {{api_key}}` from an empty variable.

## Test assertions changed (intentional, not weakened)

| Test | Before | After | Why |
|---|---|---|---|
| `tests/analyst/test_agent.py` (simulated answer) | `confidence == 0.9` (the model's raw number) | `model_confidence == 0.9`, `confidence == 0.7`, label MODERATE, basis mentions simulated | encoded the over-confidence this work fixes |
| `tests/api/test_openapi.py::test_no_authentication_is_claimed` | the description must say there is no authentication | replaced by `test_authentication_is_described_as_implemented`: the description must name the key variables, the Bearer scheme, 429, single-tenant and the public health route, and claim no OAuth or login | authentication now exists |
| `tests/api/test_openapi.py` endpoint set | 25 operations | 26: plus the resume route | new route |
| `tests/api/test_openapi.py::test_collection_metadata` | the collection has no `auth` | bearer auth from `{{api_key}}`, and `api_key` must be empty | the key is entered in Postman, never committed |

No test was deleted or skipped to make the suite pass.

## Remaining risks

| Risk | Impact | Mitigation |
|---|---|---|
| No live verification yet (Render, Turso, Groq, Gemini) | unknown production behaviour | run the smoke test after the first deploy, with `--ask` and the Gemini step |
| Gemini acceptance of the tightened tool schemas unverified | fallback could fail when Groq is limited | the Gemini step of the smoke test; then the 503 + resume path keeps the gathered evidence |
| Render Free sleeps after 15 min and starts in about 1 min | first request slow; pending investigations and rate-limit counters lost | client timeout ≥ 90 s; a paid plan for real use |
| Process-local rate limiter and pending store | must stay on one instance | documented; shared store needed before scaling |
| Behind Render's proxy, every client has the proxy's address | the failed-auth limit is shared by all unauthenticated callers (valid keys are never blocked) | acceptable for a single-tenant review deployment |
| Health check must answer within 5 s and does one Turso query | a Turso slowdown restarts the instance | region chosen next to the database |
| One shared operator key, no user identity | no per-person accountability or revocation | rotate on any doubt; identities are future work |
| The Streamlit dashboard has no login (unchanged, outside this deployment) | anyone with its URL can spend model tokens | provider spending limits; share the URL narrowly |
| Calibration caps are rules, not statistics | the number is a bound, not a probability | `confidence_basis` explains it |

## Required secrets (Render dashboard, never committed)

| Variable | Source |
|---|---|
| `TURSO_DATABASE_URL`, `TURSO_AUTH_TOKEN` | Turso: the production database and a token for it |
| `GROQ_API_KEY` | console.groq.com |
| `GEMINI_API_KEY` | Google AI Studio |
| `AEGIS_API_KEY` | generated by Render (`generateValue`) |
| `AEGIS_API_READ_KEY` | optional, added by hand |

A Groq or Gemini key that has ever been pasted into a chat, an editor selection or a log should
be rotated before deployment.

## Rollback and post-deployment verification

See [RENDER_DEPLOYMENT.md](RENDER_DEPLOYMENT.md#6-rollback) (Render rollback to either of the two
previous deploys; no database action needed for this release; suspend for an emergency) and
[PRODUCTION_SMOKE_TEST.md](PRODUCTION_SMOKE_TEST.md).

## Approval needed before

1. Committing and pushing these changes (the operator controls all Git operations).
2. Creating the Render Blueprint and the first deploy.
3. Running `scripts/smoke_production.py --ask`, which spends Groq and Gemini tokens.
4. Any write to the production database. None is part of this release.
