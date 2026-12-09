# ADR 0006: Persisted mission evidence chain with derived IDs and refused re-analysis

Status: accepted (2026-12-08), Milestone 3 Stage A

## Context
Stored drone missions (frames, telemetry, correlation) were never run through the
rules. Incidents existed only in memory, with per-session IDs (`INC-n`, `OBS-n`).
So nothing stable existed for a human review, an explanation or a citation to
point at. The detection, rule and incident logic already exists and is tested; it
must not be duplicated or changed.

## Decision
`application/mission_analysis.py` runs the frames of a **finished** mission
through the existing keyword reader (the `TextDetector` port), `evaluate` and
`IncidentManager`. Visit and dwell memory is a fresh in-memory
`ObservationRepository` that is discarded after the run. Schema v4 stores the
result in six new tables:
- `mission_analyses`
- `analysed_frames`
- `frame_detections`
- `rule_hits`
- `mission_incidents`
- `incident_evidence`

**IDs are derived from data:**
- a rule hit is `<frame_id>-H<nn>`, its position in the engine's output for that frame;
- an incident is `<mission>-I<nnn>`, its opening order.

CHECK constraints enforce both formats. Composite foreign keys keep every record
inside one mission; they rely on two new unique indexes, on
`video_frames(frame_id, mission_id)` and `telemetry(telemetry_id, mission_id)`.
The migration checks those columns for duplicates first and refuses to upgrade
a damaged file. Mission incidents are reviewed through the existing v3 review
service, with `incident_reference = incident_id`.

**Readiness.**
- The mission must be COMPLETED or FAILED, because a running mission can still
  receive frames.
- Every frame must have a stored correlation result.
  - A MISSING result is analysed.
  - A correlation that was never computed blocks the analysis.

**Missing data is explicit.**
- Battery and altitude are optional on `ParsedObservation`.
- A frame without a battery reading records rule 6 as unavailable.
- A frame without a location is not evaluated at all. No rule runs, and it is kept
  out of visit/dwell memory and incident correlation. Its `location_id` stays NULL
  and its detections are stored.
- No placeholder location is ever substituted. An unavailable rule is never a
  "nothing found" result.

**Idempotency.** Two SHA-256 fingerprints of canonical JSON are stored:
- *settings*: rule configuration, reader, incident close times, visit gap and analysis version;
- *evidence*: the mission, every frame, its correlation result and the matched
  telemetry. `correlated_at` is excluded, so an identical re-correlation is not a change.

Analysing again with both unchanged writes nothing. If either changed, the analysis
is **refused** (`ConflictingRecordError`) and the stored records are kept, because
incidents may already carry human reviews.

**Atomicity.**
- The whole analysis is written in one `BEGIN IMMEDIATE` transaction.
- The "already analysed?" check runs under the same write lock, and the primary key
  enforces one analysis per mission.
- A writer that loses a race re-reads the stored analysis and compares both fingerprints.

## Alternatives
- **Re-implement detection, rules and incident grouping for missions:** two copies
  of the security logic would drift.
- **Generate incident IDs from a counter or UUID:** they would not be reproducible,
  so citations and reviews could not be re-checked.
- **Replace a stored analysis when the settings change:** this silently orphans human
  reviews and rewrites evidence. Versioned re-analysis is deferred until it is designed.
- **Evaluate location-less frames under a placeholder location:** a real location
  with that name would be confused with a missing one, and location-dependent text
  and keys would carry an invented value. Making `location` optional throughout the
  engine and `Incident` would have required dashboard changes.
- **Treat uncorrelated frames as MISSING:** "not computed" would look like "no telemetry".

## Consequences
- Every incident, rule hit and frame of a mission has a permanent, citable ID that joins
  back to `video_frames`. Stage B (incident context) and Stage C (explanation and
  citation validation) can rely on that.
- A smoke or vehicle sighting in a frame without a location raises no incident. It
  is reported as NOT_EVALUATED with its detections, never as quiet.
- Visit and dwell memory is per mission; repeat visits across missions are not counted.
- Notifications (NEW / ESCALATED / UPDATED) are not stored.
- An incident still open when the mission ends is stored as OPEN. `IncidentManager`
  closes incidents only when a later frame arrives.
- Changing a rule threshold does not re-analyse missions that were already analysed.
- Once a database is opened by this version (schema v4), older AEGIS builds refuse it.
