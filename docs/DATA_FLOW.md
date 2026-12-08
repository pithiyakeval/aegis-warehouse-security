# Data flow: observation → incident

Today all input is **scripted text** (`infrastructure/simulation/demo_scenario.py`)
or text an operator types into the dashboard. Nothing comes from a live camera or drone.

```
Observation (Pydantic, validated: altitude ≥ 0, battery 0–100)
   │
   ▼  application.ingestion.validate_observation
   │     rejects blank text and anything older than the last processed frame
   ▼  ObservationReader  (infrastructure.perception.keyword_reader)
ParsedObservation  {timestamp, location, telemetry, detections[], raw_text, reader}
   │
   ▼  ObservationRepository.save_frame  (infrastructure.database.sqlite)
   │     one transaction: INSERT frame → frame_id
   │     per detection: domain.sightings.decide_visit / decide_presence_start
   │     INSERT detection (entity_key, visit_no, visit_start, presence_start)
(frame_id, Sighting[])   ← visit number, dwell time at THIS location, previously seen
   │
   ▼  domain.security_rules.engine.evaluate(parsed, sightings, config, frame_id)
RuleHit[]  {rule id/name, level, title, reason, recommendation, incident_key, frame_id}
   │
   ▼  domain.incidents.correlation.IncidentManager.process(hits, now)
   │     closes quiet incidents (10 min; hazards 60 min)
   │     groups hits by incident_key → NEW / ESCALATED / UPDATED / silent repeat
   │     records frame_id in Incident.evidence_frame_ids
Notification[]  {kind, incident_id, level, title, reason, recommendation, frame_id}
   │
   ▼  SecurityPipeline appends FrameResult(parsed, hits, notifications, frame_id)
```

## Where each fact lives

| Fact | Stored in | Lifetime |
|---|---|---|
| Frames, detections, visits, presence | SQLite (`frames`, `detections`) | `:memory:` by default (process lifetime). With `AEGIS_DATABASE_PATH` set to a file, on disk |
| Rule hits, frame results | `SecurityPipeline.frames` (Python list) | Process / session |
| Incidents, notifications | `IncidentManager` (Python objects) | Process / session; **not persisted** |
| Reviewer, notes, acknowledgement | `st.session_state["aegis_review"]` | Browser session |
| Missions, video frames, telemetry, correlation results | SQLite (`missions`, `video_frames`, `telemetry`, `frame_telemetry`) | `:memory:` by default (one browser session). With `AEGIS_DATABASE_PATH` set, on disk and kept across restarts |
| Rule thresholds | `st.session_state` → `RuleConfig` | Browser session |

The replayed demo DAY (observation pipeline) always uses an in-memory database:
each replay builds a fresh pipeline, and replaying into a file would mix runs,
because incidents are not persisted yet. The MISSION STORE follows
`AEGIS_DATABASE_PATH`: replaying a mission is idempotent, so a file is safe.

## Key definitions

- **Visit**: sightings of the same `entity_key` (type:label:colour) within the visit
  gap (30 min). Numbered per calendar day, site-wide: "blue truck, visit #2 today".
- **Presence / dwell**: an unbroken run of sightings of the same `entity_key` **at one
  location**. It does not reset at midnight. Loitering (rule 4) uses it.
- **Identity**: AEGIS cannot tell two people apart from text. `entity_key` groups
  look-alike sightings, and the rule text never claims "the same person".
- **Incident closed**: "no hits for the close window". This is a correlation state,
  not a human resolution.

## Evidence references

Every `RuleHit.frame_id`, `Notification.frame_id`, and
`Incident.evidence_frame_ids` entry is the `frames.id` of a stored observation.
The dashboard shows them as `OBS-<id>`. `application.incidents.incident_evidence`
resolves them back to frames and hits. Future LLM output must cite these IDs.

# Data flow: mission → frames → telemetry correlation (Milestone 2, Stage 3)

Missions are stored records: the simulated demo mission, or a recording imported
through `MissionIngestion`. Nothing streams from a live drone or video feed. Mission
frames are stored and searchable, but are **not yet** passed through perception or the
security rules (that is Stage 4), so loading a mission creates no alert.

```
MissionRecording (domain)                      e.g. infrastructure/simulation/demo_mission.py
   │
   ▼  MissionIngestion.create_mission   VideoMission(CREATED) → missions          [replay: no-op / conflict]
   ▼  MissionIngestion.start_mission    domain VideoMission.start → UPDATE … WHERE status = expected
   ▼  MissionIngestion.ingest_frame     domain accept_frame (running mission, increasing frame number,
   │                                    time not going backwards) → video_frames  [replay: no-op / conflict]
   ▼  MissionIngestion.ingest_telemetry domain check_telemetry_belongs (same mission AND drone)
   │                                    → telemetry, one transaction per batch    [replay: no-op / conflict]
   ▼  MissionIngestion.complete_mission domain complete + check_mission_end (not before the last frame)
   ▼  MissionIngestion.correlate_mission
          telemetry sorted by (time, sequence); binary search per frame;
          domain correlate_telemetry(mission, frame time, frame location, nearby records, tolerance)
          → frame_telemetry (all results of the mission replaced in one transaction)
```

## Tables (schema version 2)

| Table | Key | Holds | Notes |
|---|---|---|---|
| `missions` | `mission_id` | name, source, drone, property, status, start/end, failure reason, `simulated`, metadata, `created_at`/`updated_at` | `frame_count` is derived (COUNT of frames), never stored |
| `video_frames` | `frame_id` = `<mission>-F<6 digits>` | mission, frame number, time, description, source, location, `image_reference` (path/URI only), telemetry reference, processing status, metadata | UNIQUE (mission, frame number); CHECK that the ID matches; FK to mission, ON DELETE CASCADE |
| `telemetry` | `telemetry_id` = `<mission>-T<6 digits>` | sequence, drone, time, lat/lon, altitude, heading, speed, battery, zone, metadata | UNIQUE (mission, sequence); CHECK that the ID matches; FK to mission |
| `frame_telemetry` | `frame_id` | telemetry ID (nullable), match quality, time difference, location conflict, note, tolerance used, `correlated_at` | CHECKs: MISSING ⇔ no telemetry ID ⇔ no time difference; EXACT ⇒ difference 0 |

Indexes: frames by (mission, time), time, (location, time); telemetry by (mission, time),
(drone, time), time; missions by start, (property, start), (drone, start); correlation by
(mission, quality) and telemetry ID.

## Migrations

`PRAGMA user_version` records the schema version: 0 = unversioned (anything written
before Stage 3), 1 = event memory (`frames`, `detections`), 2 = video intelligence.
Opening a database applies the missing versions, each in one `BEGIN IMMEDIATE`
transaction together with the version bump. An older file keeps all its rows. A file
with a newer version than the code is refused and left untouched.

## Stable identifiers

A frame ID is stable only if its mission ID is. Real missions must be created with an
explicit, unique `mission_id` from the caller; AEGIS never derives mission identity from
frame content or timestamps. The demo uses the fixed ID `AEGIS-DEMO-001`, so every load
produces the same frame and telemetry IDs.

## Replay and conflict policy

Re-sending a stored record is safe. If it is identical, nothing is written (outcome
`DUPLICATE`). If it has the same identity but different content, `ConflictingRecordError`
is raised and the stored record is kept. A frame's `processing_status` is AEGIS's
processing state, not content, and is ignored in the comparison. Lifecycle steps
repeated with the same time are no-ops. A telemetry batch is all-or-nothing.
`import_recording` is not one transaction, but every step is idempotent, so an
interrupted import is resumed by running it again.

Frames of one mission are expected from one writer at a time. Duplicate inserts from
concurrent writers are still caught by the unique constraints, and lifecycle updates are
optimistic (`ConcurrentUpdateError` if the status changed after it was read).

## Timestamps

Event times (mission start/end, frames, telemetry) are **naive site-local time**, as in
the rest of AEGIS (night rules depend on the local hour). Timezone-aware values are
rejected at the domain boundary rather than converted. They are stored as fixed-width
ISO-8601 text with microseconds, so text order equals time order and values round-trip
exactly. `created_at`, `updated_at` and `correlated_at` are system record times in UTC.

All missions are assumed to belong to one site. Comparing missions from sites in
different timezones would be wrong. The migration path for multi-site use: add a site
timezone to `missions`, convert at ingestion, and store UTC alongside the local time in a
new schema version. Existing rows keep their local time.

## Correlation

The quality is always labelled: EXACT (telemetry at the frame's time), APPROXIMATE
(nearest within `AEGIS_TELEMETRY_TOLERANCE_SECONDS`, default 10 s, boundary inclusive),
MISSING (nothing within the tolerance; no telemetry ID, no position is assumed). Only
the mission's own telemetry is considered. If the frame and the telemetry name
different zones, the result is flagged (`location_conflict`) and neither is changed.
Results are deterministic, record the tolerance used, and a re-run replaces them. A
frame with no stored result shows as "not correlated", not as a match.

## Known limitations

- No live drone, camera or video stream. Frame descriptions are text.
- Mission frames do not yet produce detections, rule hits or incidents (Stage 4).
- Search over mission frames is substring search on the description (no object-level
  search, no embeddings).
- `import_recording` writes one transaction per frame. Fine for demo-sized missions;
  bulk import of very large missions would need batching.
- The timeline shows up to 500 frames per page, and the telemetry view the first 1000
  records.
