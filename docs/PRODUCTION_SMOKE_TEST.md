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
  investigation is interrupted, one resume. The analyst reads evidence and writes nothing.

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
- `--timeout 120` (seconds per request).

The base URL must be `https://`, or `http://` for localhost only, because the key travels with
every request. The first request after an idle period can take about a minute while Render Free
starts the service.

Exit code `0` means every check passed. Keep the printed output with the release notes; it
contains no secrets.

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
| stored analysis exists | 200 | the mission was never analysed in production. **Do not** run the analysis POST from the smoke test; it is an approved, separate step |
| incidents are readable | 200 | |
| analyst model is ready / active provider | status `ready: true`, provider `groq` | `GROQ_API_KEY` missing or invalid, or Groq cooling down (see `notice`) |
| fallback provider is configured | `fallback.configured: true` | `GEMINI_API_KEY` missing |
| *question N*: status COMPLETE | the investigation finished | `NO_VALID_ANSWER`: the model's final answer failed validation twice |
| *question N*: no tool-argument schema errors | no tool call failed with "Extra inputs are not permitted" or "not an argument of" | regression of the `search_incidents` `mission_id` fix |
| *question N*: every evidence item is described | no evidence summary is empty or "Retrieved by a tool." | regression of the evidence-description fix |
| *question N*: citations were retrieved | every cited ID was retrieved in this investigation | citation validation regression |
| *question N*: confidence calibrated for simulated data | `confidence` ≤ 0.7 on simulated data | calibration regression (the old behaviour returned the model's 0.95) |
| *question N*: confidence basis explained | `confidence_basis` is not empty | |
| *question N*: answering provider recorded | `final_answer_provider` is set | |
| interrupted investigation resumed | only if all providers failed mid-investigation: one resume after `Retry-After` returned 200 | the providers stayed down: try again later. Partial evidence was returned with the 503 |
| follow-up keeps the conversation ID | the follow-up answer has the same `conversation_id` | |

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

1. `python scripts/smoke_production.py --ask` reports `0 failed`;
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
