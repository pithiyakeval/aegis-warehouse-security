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
| Incidents, notifications (scripted-day replay) | `IncidentManager` (Python objects) | Process / session; **not persisted** |
| Mission analyses: detections, rule hits and their basis, incidents, notifications | SQLite (schema v4 + v5 tables, below) | Same as the mission store |
| Incident reviews, notes, audit trail | SQLite (`incident_reviews`, `incident_notes`, `incident_audit`) | Same as the mission store |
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
resolves them back to frames and hits. These `OBS-n` / `INC-n` references are
**session-scoped**: they exist only in the browser session that produced them, are never
persisted evidence, and the evidence resolver reports them as such. Stored missions use the
typed evidence IDs below; future LLM output must cite those.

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

## Mission security analysis (schema version 4)

`scripts/analyse_mission.py --mission ID` (or `bootstrap.build_mission_analysis(store).analyse(id)`)
runs the frames of a finished, correlated mission through the keyword reader, the rules
engine and `IncidentManager`, and stores the evidence chain in one transaction:

```
video_frames ─► analysed_frames ─► frame_detections
                     │
                     └─► rule_hits ◄── incident_evidence ──► mission_incidents
```

| Table | Key | Holds |
|---|---|---|
| `mission_analyses` | `mission_id` | analysis version, settings and evidence fingerprints, reader, settings JSON, counts, `analysed_at` (UTC) |
| `analysed_frames` | `frame_id` | time, location as reported (NULL = not reported), correlation quality, telemetry ID and offset, battery and altitude as read (NULL = unknown), rules that could not be evaluated |
| `frame_detections` | (frame, ordinal) | object type, label, colour, activity, unidentified |
| `rule_hits` | `<frame_id>-H<nn>` | rule, level, title, reason, recommendation, incident key, location, time |
| `mission_incidents` | `<mission>-I<nnn>` | key, location, level, title, reason, recommendation, opened/last seen, OPEN/CLOSED (automatic, not the review status), close time, rule IDs |
| `incident_evidence` | (incident, hit) | which hits are the evidence of which incident, in order; each hit belongs to exactly one incident |

No record can point into another mission. Most foreign keys are composite with
`mission_id`. The rest link through IDs that belong to exactly one mission:
`frame_detections` (and, in v5, `rule_hit_basis`) refer to their frame or rule hit by ID
alone, and CHECK constraints make those IDs embed the mission. A frame ID must be
`<mission_id>-F<number>`, a rule hit ID `<frame_id>-H<nn>`, and a v5 basis or notification
row's hit ID must start with its own frame ID. Every foreign key cascades from the mission,
so removing the simulated demo still works.
A frame with no battery reading has rule 6 recorded as unavailable. A frame with no
location is not evaluated at all; its detections are kept. A second analysis with the
same settings and evidence writes nothing; one with different settings or evidence is
refused and the stored analysis is kept. See ADR 0006.

## Evidence provenance and the derived timeline (schema version 5, analysis version 2)

Version 2 of the analysis also records, in the same transaction:

| Table | Key | Holds |
|---|---|---|
| `incident_notifications` | `<incident_id>-N<nn>` | NEW / ESCALATED / UPDATED, the incident's level then, title, reason, recommendation, the triggering hit and frame, site-local time |
| `rule_hit_basis` | (hit, ordinal) | DETECTION (which detection of the frame), TELEMETRY (rule 6: the frame's analysed telemetry record) or HISTORY (rules 4 and 7: earlier sightings), with the facts the rule evaluated as JSON |

`mission_analyses.perception_modality` is `TEXT_DESCRIPTION`: detections are read from the
frame's text by the `keyword` reader (simulated perception, no image analysed).

```
rule_hits ─► rule_hit_basis ─► frame_detections | analysed_frames.telemetry_id
incident_evidence ─► incident_notifications
```

**Evidence IDs** (ADR 0007): mission ID; frame `<m>-F000123`; telemetry `<m>-T000045`;
detection `<frame>-D01`; rule hit `<frame>-H01`; incident `<m>-I001`; notification
`<incident>-N01`; audit entry `AUD-<n>`. `EvidenceService.resolve` returns the one stored
record an ID names, or reports it as not found, session-scoped (`OBS-n`, `INC-n`), or
ambiguous (more than one stored reading; listed, never guessed). New mission IDs may not end
in an evidence suffix (D10); existing ones are kept.

**The event timeline is derived, not stored.** `EvidenceService.events` builds it from the
tables above on every request: mission start, frames, detections, rule hits, incidents opened
and closed, notifications, mission end, then human review actions. Events are ordered by
site-local time and then cause before effect; review actions have only a UTC system time and
come last. Each event lists the evidence IDs it is derived from.

**Every read states its provenance and limitations**: simulated or recorded data, perception
modality and method, producer, analysis version, fingerprints, and notes such as "detections
were read from TEXT descriptions" or "analysis version 1: notifications and basis were not
recorded". A version 1 analysis is served unchanged.

**The scripted day as a mission.** `python scripts/load_scripted_mission.py --database FILE
[--analyse]` stores the eleven scripted observations as the simulated mission
`AEGIS-SCRIPTED-DAY` (11 frames, 11 telemetry records, all EXACT). Its analysis gives the same
9 rule hits, 5 incidents and 6 notifications as the dashboard replay (tested). Session reviews
are not merged into it.

## Migrations

`PRAGMA user_version` records the schema version: 0 = unversioned (anything written
before Stage 3), 1 = event memory (`frames`, `detections`), 2 = video intelligence,
3 = incident review, 4 = mission security analysis, 5 = notifications, rule-hit basis and
perception modality. Version 4 is frozen: new tables go into new versions.
Opening a database applies the missing versions, each in one `BEGIN IMMEDIATE`
transaction together with the version bump. An older file keeps all its rows. A file
with a newer version than the code is refused and left untouched.

**Backup before upgrade.** Before a file database with data is upgraded, a copy is
written next to it as `<name>.pre-v<N>-<UTC time>.backup.db`, under the migration's write
lock, and verified (integrity check, schema version, row count and content digest of every
table). If the backup cannot be made or verified within 60 seconds, the upgrade is refused
and the database is not modified. Backups are not tracked by Git and are not deleted
automatically. In-memory and empty databases need no backup.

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
- Mission frames produce detections, rule hits and incidents only when the mission is
  analysed (`scripts/analyse_mission.py` or `POST /missions/{id}/analysis`), and only from the
  frame TEXT. The dashboard does not show stored mission incidents yet.
- Search over mission frames is substring search on the description (no object-level
  search, no embeddings).
- `import_recording` writes one transaction per frame. Fine for demo-sized missions;
  bulk import of very large missions would need batching.
- The timeline shows up to 500 frames per page, and the telemetry view the first 1000
  records.
