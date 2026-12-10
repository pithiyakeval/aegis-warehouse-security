# Production smoke test

Run this after every deployment of the API (see [RENDER_DEPLOYMENT.md](RENDER_DEPLOYMENT.md)).
It checks the deployed service end to end against the existing production mission
`AEGIS-DEMO-001` **without changing anything**.

**Status:** the script and its checks are tested in-process against the real API app
(`tests/analyst/test_smoke_production_script.py`, scripted model, local SQLite). It has **not
yet been run against a deployed service**: that needs the deployment and its keys, which only
the operator has.

## What it does and never does

`scripts/smoke_production.py` sends:

- GET requests: liveness, readiness, the mission, its stored analysis and incidents, and the
  analyst status;
- two GETs that must be refused: one with no key and one with a wrong key;
- with `--ask` only: analyst questions (two questions and one follow-up), plus, if an
  investigation is interrupted, one resume. The analyst reads evidence and writes nothing;
- with `--ask` only, afterwards: one `GET /api/v1/evidence/{id}` per cited evidence ID, at most
  40, to check each citation against its stored record (see
  [Citation verification](#citation-verification)).

The script never creates, starts, completes, fails, correlates or analyses a mission, and never
seeds, resets or deletes anything. Every other method or path is refused inside the script
before any request is sent; a test covers this. The key comes from the environment and is never
printed. Response bodies are not printed in full.

## Run it

PowerShell, from the repository root with the virtual environment active:

```powershell
$env:AEGIS_SMOKE_BASE_URL = "https://<your-service>.onrender.com"
$env:AEGIS_SMOKE_API_KEY  = Read-Host -MaskInput "Operator key"   # not echoed, not in history

python scripts\smoke_production.py            # 1) platform, auth, reads, analyst status (no tokens spent)
python scripts\smoke_production.py --ask      # 2) also asks the analyst (spends Groq/Gemini tokens)

# Optional: also keep a private JSON report (never overwrites; smoke-reports\ is git-ignored)
python scripts\smoke_production.py --ask --report "smoke-reports\smoke-$(Get-Date -Format yyyyMMdd-HHmmss).json"

Remove-Item Env:AEGIS_SMOKE_API_KEY           # when done
```

Bash (Codespace):

```bash
export AEGIS_SMOKE_BASE_URL="https://<your-service>.onrender.com"
read -rs -p "Operator key: " AEGIS_SMOKE_API_KEY && export AEGIS_SMOKE_API_KEY && echo
python scripts/smoke_production.py && python scripts/smoke_production.py --ask
unset AEGIS_SMOKE_API_KEY
```

Options:

- `--mission ID` (default `AEGIS-DEMO-001`);
- `--question "..."`, repeatable, replaces the default questions;
- `--expect-provider groq` (`''` to skip);
- `--timeout 120` (seconds per request);
- `--require-analysis`: fail, instead of skip, when the mission was never analysed (see below).
  Use it once the mission is known to have a stored analysis;
- `--report PATH`: also save a private JSON report to a new `.json` file (see
  [Saved report](#saved-report-private)). Without it nothing is written.

The base URL must be `https://`, or `http://` for localhost only, because the key travels with
every request. The first request after an idle period can take about a minute while Render Free
starts the service.

Each check prints `PASS`, `FAIL` or `SKIP`, and the run ends with `N passed, N failed,
N skipped` and the failed and skipped checks. Exit code `0` means no check failed; `1` means at
least one did, or that a requested `--report` could not be written. The printed output contains
no secrets, but `NOTE` lines can quote provider notices; keep it, like the report, as a private
operational record.

### Skipped: the mission was never analysed

Analysing a mission is a separate, permanent write (`POST /missions/{id}/analysis`; re-analysis
is not supported), which the smoke test never sends. A mission that was loaded but not analysed
answers `GET /missions/{id}/analysis` with **exactly HTTP 404 `ANALYSIS_NOT_FOUND`**. Only that
response is reported as:

```
SKIP  stored analysis exists: HTTP 404 ANALYSIS_NOT_FOUND: the mission was never analysed. ...
```

It is not a failure, but it is not a pass either: such a mission has no incidents, so with
`--ask` the analyst can cite only frames and telemetry. Every other response to that request
still fails: another 404 code (for example `MISSION_NOT_FOUND`), a 404 without that code, 401,
500 or 503. Pass `--require-analysis` to make the skip a failure too.

Do **not** clear the skip by analysing the production mission from here. That is a production
write and needs its own approval.

### Citation verification

After the questions, every evidence ID cited by a finding is resolved with
`GET /api/v1/evidence/{id}` and compared with what the answer said about it:

| Problem code | Fails when |
|---|---|
| `INVALID_ID` | the ID does not match the API's evidence-ID pattern `^[A-Za-z0-9][A-Za-z0-9_.-]{0,119}$`. It is **never requested** |
| `NOT_RESOLVED` | the lookup is not 200: `EVIDENCE_NOT_FOUND`, `SESSION_SCOPED_EVIDENCE`, `AMBIGUOUS_EVIDENCE_ID` (409), 503... |
| `ID_MISMATCH` / `MISSION_MISMATCH` | the stored record has another ID, or belongs to another mission |
| `KIND_MISMATCH` | the answer described it as another kind (frame, incident, ...) |
| `LEVEL_MISMATCH` | the level the answer showed differs from the stored record's level |
| `TIME_MISMATCH` | the answer gave it a time the stored record does not hold (see the time rules below) |
| `TIME_INVALID` | the answer gave it a time that cannot be read as an ISO 8601 time |
| `NOT_DESCRIBED` | its description is empty, generic, or "its details could not be read back" |

A finding's own time must also be one that its cited records hold (`TIME_MISMATCH` or
`TIME_INVALID`, as above).

Time rules, at seconds precision:

- A time **with an offset** (`Z`, `+01:00`, ...) is compared as a UTC instant:
  `2026-12-01T03:10:00+01:00` and `2026-12-01T02:10:00Z` match; `2026-12-01T02:10:00+01:00`
  and `2026-12-01T02:10:00Z` do not.
- A time **without an offset** is the platform's site-local event time (`occurred_at`,
  `timestamp`). The site's time zone is not recorded, so it is compared only with the record's
  other naive times, as written.
- A naive time and an offset-aware time are never compared with each other. If the record
  holds no time of the same form, the time is not checked (no failure is claimed).
- A null or blank time means none was stated. A record's own unreadable time fields are ignored.

IDs are de-duplicated across answers; at most **40** are looked up per run, and any beyond that
are reported as one `SKIP  citation verification limit`. When no finding cites anything (for
example on a mission that was never analysed), `cited evidence matches the stored records` is
skipped.

What this proves, and what it does not: each citation names a real stored record of this
mission and the answer did not misreport its kind, level or time. The lookup uses the same
evidence resolver as the analyst, so a defect in that resolver itself would not be caught.
The descriptions' wording is not compared. Removed citations are still only noted.

### Saved report (private)

`--report PATH` writes a JSON report (`schema_version` 1) after the run: also when checks
failed, and also when the run stopped on an exception (the exception is then raised as before).

- **Never overwrites.** An existing file is refused before any request is sent. The report is
  written to a temporary file in the same folder, flushed, then linked into place, which fails if
  a file appeared meanwhile (`REPORT NOT WRITTEN`, exit code 1). Nothing partial is left behind.
- **Explicit allowlist.** It holds only: run times and options; the target's scheme, host and
  port; each check's status, name and detail; each request's method, path, status, duration,
  `X-Request-ID` and error code; per question, a 12-character SHA-256 of the question, the
  investigation and conversation IDs, status, interruption and resume facts, provider and model
  names, model-call stages and durations, confidence, label and confidence basis (only the
  agent's known sentences; anything else is `[withheld: unrecognised basis line]`), finding
  severities and their evidence IDs, cited, retrieved and removed evidence IDs, and notices as
  codes (`PROVIDER_SWITCH`, `SIMPLER_RETRY_SUCCEEDED`, `FINALIZER_WROTE_ANSWER`, `RESUMED`,
  `NO_VALID_ANSWER`, `OTHER`); and the citation verification results.
- **Every value must be recognised, not merely look harmless.** A server-supplied value is kept
  only if it is:
  - a number;
  - a known API or provider error code;
  - a known provider (`groq`, `gemini`, `ollama`) or a model of a known family (for example
    `openai/gpt-oss-20b`, `gemini-2.5-flash`, `llama-3.3-70b-versatile`);
  - a 32-hex investigation, conversation or request ID;
  - an evidence ID of the tested mission, in the platform's own ID structure;
  - a request path in one of the script's own shapes.

  Check names and details must match the script's own templates in full, with only such values
  in their slots. A present but unrecognised value, even a plain word such as `Password`, is
  saved as `[withheld]`; an unrecognised ID in a list is left out (removed citations also keep
  their total count). The printed output is not filtered.
- **Never included:** the key or any header carrying it, the question text, answers, summaries,
  finding titles and explanations, recommendations, limitations, evidence descriptions or
  contents, reasoning, notice text, provider error messages, exception messages.
- **Private.** It still names the deployment host, the mission and its evidence IDs. Keep it in
  `smoke-reports/` (git-ignored), do not commit it, publish it or attach it to public issues.
  On POSIX the file is created readable by its owner only; on Windows it inherits the folder's
  permissions.

The `X-Request-ID` values and investigation IDs let an operator find the matching lines in the
Render log.

## Checks and what a failure means

| Check | Passes when | If it fails |
|---|---|---|
| liveness | `/api/v1/health/live` is 200 | service not running: see the Render deploy log |
| readiness (database available) | `/api/v1/health` is 200 and the database is available | Turso unreachable, wrong credentials, or the schema was refused: run `python scripts/check_turso.py` (read-only) |
| database is persistent | `persistent: true` | the service is not using Turso: check `AEGIS_DATABASE_BACKEND` |
| security headers | `nosniff`, `X-Frame-Options: DENY`, a CSP, HSTS on https, `X-Request-ID` | a proxy is stripping headers, or the wrong app is deployed |
| no key is refused | 401 `UNAUTHORIZED` | **critical**: the API is open. Suspend the service and check `AEGIS_API_KEY` |
| 401 names the Bearer scheme | `WWW-Authenticate: Bearer` | old build deployed |
| a wrong key is refused | 401 (or 429 once the failed-auth limit is hit) | **critical**, as above |
| mission is readable / labelled simulated | 200, `simulated: true` | wrong key, or the mission is absent from this database: the script stops here |
| stored analysis exists | 200. **SKIP** on exactly 404 `ANALYSIS_NOT_FOUND`, unless `--require-analysis` | any other response: the API or database is failing (503), the route or mission is missing (another 404), or the key was refused (401). With `--require-analysis`, a 404 `ANALYSIS_NOT_FOUND` also fails: the mission was never analysed in production. **Do not** run the analysis POST from the smoke test; it is a separately approved step |
| incidents are readable | 200 | |
| analyst model is ready / active provider | status `ready: true`, provider `groq` | `GROQ_API_KEY` missing or invalid, or Groq cooling down (see `notice`) |
| fallback provider is configured | `fallback.configured: true` | `GEMINI_API_KEY` missing |
| *question N*: status COMPLETE | the investigation finished | `NO_VALID_ANSWER`: the model's final answer failed validation twice |
| *question N*: no tool-argument schema errors | no tool call failed with "Extra inputs are not permitted" or "not an argument of" | regression of the `search_incidents` `mission_id` fix |
| *question N*: every evidence item is described | no evidence summary is empty or "Retrieved by a tool." | regression of the evidence-description fix |
| *question N*: citations were retrieved | every cited ID is among the evidence the answer lists. This only checks the answer is consistent with itself; the stored records are checked by the citation rows below | citation validation regression |
| *question N*: confidence calibrated for simulated data | `confidence` ≤ 0.7 on simulated data | calibration regression (the old behaviour returned the model's 0.95) |
| *question N*: confidence basis explained | `confidence_basis` is not empty | |
| *question N*: answering provider recorded | `final_answer_provider` is set | |
| interrupted investigation resumed | only if all providers failed mid-investigation: one resume after `Retry-After` returned 200 | the providers stayed down: try again later. Partial evidence was returned with the 503 |
| follow-up keeps the conversation ID | the follow-up answer has the same `conversation_id` | |
| cited evidence matches the stored records | every cited ID looked up was verified (`N/N`). **SKIP** when no finding cites anything | see the `citation <id> matches its stored record` lines and their problem codes |
| citation *ID* matches its stored record | (only printed on failure) | the answer misreported a stored record, or the record cannot be resolved: see [Citation verification](#citation-verification) |
| a cited ID is a valid evidence ID | (only printed on failure) | an answer cited something that is not an evidence ID; it was not requested |
| *label*: a finding's time is held by its cited records | (only printed on failure) | the finding's time is not one its cited records hold |
| citation verification limit | **SKIP** only: more than 40 cited IDs; the rest were not looked up | |

`NOTE` lines are information only, for example the provider switch notices ("Groq rate limit
reached. Continuing investigation with Gemini."), the number of findings, durations and the
investigation IDs. A provider switch is not a failure: it shows the fallback working.

## Manual spot checks (optional)

```powershell
$api  = "$env:AEGIS_SMOKE_BASE_URL/api/v1"
$auth = @{ Authorization = "Bearer $env:AEGIS_SMOKE_API_KEY" }
Invoke-RestMethod "$api/health"                                     # public
Invoke-WebRequest "$api/missions/AEGIS-DEMO-001" -SkipHttpErrorCheck | Select-Object StatusCode   # 401
Invoke-RestMethod "$api/missions/AEGIS-DEMO-001" -Headers $auth     # 200
Invoke-RestMethod "$api/analyst/status" -Headers $auth
```

(`-SkipHttpErrorCheck` needs PowerShell 7. In Windows PowerShell 5.1 the 401 is raised as an
error, which is also the expected result.)

## Acceptance

A deployment is accepted only when:

1. `python scripts/smoke_production.py --ask` reports `0 failed`. A `stored analysis exists`
   skip is acceptable only when the mission is known not to have been analysed, and it must be
   recorded with the result; the same applies to a `cited evidence matches the stored records`
   skip, which follows from it;
2. the Render log for the run shows `analyst answered` lines with `status=COMPLETE` and no
   `ERROR` lines;
3. the output shows which provider answered (Groq, or Gemini after a Groq rate limit).

**Gemini.** The fallback happens only when Groq is rate limited or unavailable. A rejected or
missing Groq key is a configuration error and is deliberately **not** passed on to Gemini, so
an invalid key cannot be used to force it. Mocked tests cover the switch
(`tests/analyst/test_llm_fallback.py`, `tests/analyst/test_resilience.py`). To check Gemini
itself on the deployment (the key, the model, and that it accepts AEGIS's tool schemas), with
the operator's approval:

1. In Render, set `AEGIS_LLM_PROVIDER=gemini`. This restarts the service.
2. Run `python scripts/smoke_production.py --ask --expect-provider gemini`.
3. Set `AEGIS_LLM_PROVIDER=groq` again and re-run the smoke test.
