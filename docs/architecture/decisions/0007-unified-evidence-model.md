# ADR 0007: Unified evidence model — typed IDs, recorded provenance, derived timeline

Status: accepted (2026-12-08), Phase 1. Decisions D1–D11 in [PHASE_1_PLAN.md](../../PHASE_1_PLAN.md).

## Context
ADR 0006 stored a mission's evidence chain: frames, detections, rule hits and
incidents. Several gaps remained before an explanation or agent layer could rely on it.

- **Notifications were not stored.** NEW, ESCALATED and UPDATED notifications existed
  only in the session pipeline.
- **The basis of a rule hit was not stored.** A hit said *that* a rule fired, not *which*
  detection, telemetry value or earlier sighting it fired on.
- **There was no single way to resolve an ID.** Each kind of record had its own lookup, and
  `OBS-n` and `INC-n` looked like evidence even though they are session-only.
- **Provenance was implicit.** Nothing said that detections come from frame *text*
  (simulated perception) rather than images.
- **The scripted day was session-only.** Its incidents could not be compared with a stored
  analysis.
- **The API and future agent tools needed one read path,** not one per caller.

## Decision

**Typed evidence IDs (`domain/evidence.py`).** `EvidenceKind` covers ten kinds:

| Kind | ID | Scope |
|---|---|---|
| Mission | the mission ID | stored |
| Frame | `<m>-F000123` | stored |
| Telemetry | `<m>-T000045` | stored |
| Detection | `<frame>-D01` | stored |
| Rule hit | `<frame>-H01` | stored |
| Incident | `<m>-I001` | stored |
| Notification | `<incident>-N01` | stored |
| Audit entry | `AUD-<rowid>` | stored |
| Session observation | `OBS-n` | session |
| Session incident | `INC-n` | session |

`candidate_refs(id)` returns **every** reading of an ID. A mission ID created before
Phase 1 may end in `-F000001` and so be read as a frame as well.

- From now on, `create_mission` rejects mission IDs that end in a reserved suffix
  (`-[FTDHIN]<digits>`) or look like `OBS-n`, `INC-n` or `AUD-n` (D10).
- Existing missions keep their IDs.

**Resolution never guesses.** `EvidenceService.resolve` checks each stored reading:

| Stored readings | Result |
|---|---|
| None, and no session reading | `EvidenceNotFoundError` |
| None, but a session reading | `SessionScopedEvidenceError` |
| More than one, or one plus a session reading | `AmbiguousEvidenceIdError`, listing every candidate |
| Exactly one | that record |

**Schema v5 (D1).** v4 is frozen. v5 makes these changes:

- `incident_notifications`: one row per notification. It has foreign keys to its incident
  and to the `incident_evidence` row of the hit that triggered it, and a CHECK on its ID
  grammar.
- `rule_hit_basis`: one row per basis item, with these kinds:
  - DETECTION: a detection of the hit's frame.
  - TELEMETRY: the frame's analysed telemetry record. Used for rule 6, and only for rule 6.
  - HISTORY: the facts of earlier sightings that rules 4 and 7 used.

  Each row stores the facts the rule evaluated. Foreign keys and CHECKs keep a TELEMETRY
  item tied to the frame's own telemetry and a DETECTION item tied to its own frame.
- `mission_analyses.perception_modality`, default `TEXT_DESCRIPTION`. The existing
  `reader` column is the perception method (`keyword`).
- A unique index on `analysed_frames(frame_id, telemetry_id)`, the target of the basis
  foreign key.

**Analysis version 2.**

- **Notifications.** `MissionAnalysis` stores the notifications. Each one links to its
  triggering hit by identity (`Notification.trigger`), not by matching text.
- **Basis.** `rule_basis()` builds the basis of every hit from the same inputs the engine
  used. If no basis can be built, it raises an error rather than invent one.
- **Version 1 analyses** are served unchanged with a limitation note. Re-analysis is
  refused, because the version is part of the stored-versus-current comparison. Nothing
  is rewritten.

**Pre-upgrade backup (D9).** Before migrating a file database to a newer version,
`schema.initialise` backs it up.

- **How the copy is made.** It is taken under the migration's write lock, through a
  separate read-only connection, in steps, with a 60 s limit.
- **Naming.** The backup is `<stem>.pre-v<N>-<UTC timestamp>.backup.db`.
- **Verification.** The backup must pass `integrity_check`, report the same
  `user_version`, and have the same row count and content digest per table.
- **On failure** the upgrade is refused and the database is left untouched.
- **Skipped** for in-memory and empty databases.
- **Git.** Backups are never tracked: `*.db` and `data/*` are git-ignored.

**Provenance on every read.** Read models carry `Provenance`:

- `source`: SIMULATED or RECORDED.
- `perception_modality` and `perception_method`.
- `producer`: `mission-analysis` or `video-ingestion`.
- The analysis version and both fingerprints.
- `simulated_perception`, true for text-based perception.

They also carry `limitations`. These are plain-language notes on simulated data, text
perception, site-local time, a version 1 analysis, or a mission that was never analysed.

**One read service (`application/evidence.py`).** `EvidenceService` provides the
mission summary, incident list, incident dossier, incident review, frame evidence, event
timeline and resolver.

- It depends only on ports; the new one is `EvidenceRepository`.
- The REST API uses it now. The dashboard (after separate approval, D11) and the Phase 3
  agent tools will use the same service.
- **Dossier evidence list.** A dossier lists in `allowed_ids` exactly the evidence IDs it
  contains, plus every hit ID of the incident.
- **Dossier fingerprint.** The dossier carries a SHA-256 fingerprint of its canonical
  content.

**A derived timeline (D7).** `EvidenceRepository.events` builds `EvidenceEvent`s from
the stored tables with one SQL `UNION ALL` per request. Nothing about the timeline is
stored.

- **Event kinds:** mission start and end, frame, detection, rule hit, incident opened and
  closed, notification, and review action.
- **Order** is the site-local time, then a causal rank, then a sequence number. Causal rank
  means cause before effect, and an incident's close before the next frame's hits.
- **Review actions** have only a UTC system time. They sort last and are left out of
  time-filtered queries.

**Scripted day as a mission (D5).** `AEGIS-SCRIPTED-DAY` (`scripts/load_scripted_mission.py`)
stores the eleven scripted observations as a simulated mission with eleven frames and
eleven EXACT-matched telemetry records. Parity tests show that its analysis equals the
session pipeline: the same 9 hits, 5 incidents and 6 notifications, with identical text.
Session review histories are not merged into mission reviews (D6).

**API (D8).** The read endpoints are additive. `POST /missions/{id}/analysis` is the only
evidence write. It is mounted only when the API is bound to a loopback address, and it
refuses non-loopback clients with `403 LOCALHOST_ONLY`. Review writes stay out of the API
until authentication exists.

## Alternatives
- **Store the timeline.** It would duplicate the evidence and could drift from it.
  Deriving it keeps a single source of truth.
- **Rewrite stored version 1 analyses as version 2.** That changes evidence that may
  already be under human review. Serving version 1 with a note is honest and loses
  nothing.
- **Infer notification triggers or rule basis after the fact by matching text.** That
  is fragile and could cite the wrong record. Recording them during the run is exact.
- **Resolve an ambiguous ID by precedence (e.g. "frame wins").** Silent guessing is what
  the evidence model exists to prevent.
- **Reject old mission IDs with reserved suffixes.** That would break existing data.
  They are kept and flagged as ambiguous instead.
- **Back up with the lock-holding connection.** SQLite's online backup cannot copy
  through a connection that holds `BEGIN IMMEDIATE`: it loops on LOCKED forever. A
  separate read-only connection with a time limit is used instead.
- **Use an `agents/` package or an LLM for any of this.** Everything here is
  deterministic. Agents are Phase 3 and will call these services.

## Consequences
- **Citable IDs.** Every stored fact behind an incident (frame, telemetry, detection, hit,
  basis, notification, audit entry) has a typed ID that resolves to exactly one record or
  is reported as missing, session-only or ambiguous.
- **Text perception is labelled.** Simulated, text-based perception is labelled as such on
  every response; nothing presents it as computer vision.
- **Backup and compatibility.** Opening a v4 file with this version creates a verified
  backup next to it and upgrades it to v5. Older AEGIS builds then refuse the file, so the
  API and dashboard must be restarted together.
- **Re-analysis.** A version 1 analysis stays version 1: it is not re-analysed as version 2.
  The simulated demo can be removed and reloaded. Versioned re-analysis of other missions is
  still deferred, as in ADR 0006.
- **Localhost check behind a proxy.** The loopback check trusts the socket's client
  address. A reverse proxy on the same machine makes every client look local, so such a
  deployment needs authentication (Phase 7) first.
