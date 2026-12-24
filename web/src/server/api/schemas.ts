import { z } from "zod";

import { EVIDENCE_KINDS, FINGERPRINT_SCOPES } from "@/lib/evidence";
import { LEVELS, REVIEW_STATUSES } from "@/lib/vocabulary";

/**
 * Zod mirrors of the FastAPI response contracts (interfaces/api/schemas, see docs/NEXTJS_MIGRATION.md
 * §3). Objects are not `strict`: the API may add fields without breaking the frontend, but every
 * field the UI reads is checked. A response that does not match is reported as a contract error,
 * never patched up.
 *
 * Timestamps stay strings: event times are site-local ISO 8601 WITHOUT an offset and must not be
 * parsed with `new Date()` (see lib/time.ts).
 */

export const Level = z.enum(LEVELS);
export type Level = z.infer<typeof Level>;

export const ReviewStatus = z.enum(REVIEW_STATUSES);
export type ReviewStatus = z.infer<typeof ReviewStatus>;

export const AutoStatus = z.enum(["OPEN", "CLOSED"]);
export type AutoStatus = z.infer<typeof AutoStatus>;

export const MissionStatus = z.enum(["CREATED", "PROCESSING", "COMPLETED", "FAILED"]);
export type MissionStatus = z.infer<typeof MissionStatus>;

export const CorrelationQuality = z.enum(["EXACT", "APPROXIMATE", "MISSING"]);
export type CorrelationQuality = z.infer<typeof CorrelationQuality>;

const Json = z.record(z.string(), z.unknown());

export const Pagination = z.object({
  page: z.number().int(),
  page_size: z.number().int(),
  total_items: z.number().int(),
  total_pages: z.number().int(),
});

export const ErrorResponse = z.object({
  error: z.object({ code: z.string(), message: z.string(), details: z.unknown().optional() }),
});

export const Health = z.object({
  journal: z.enum(["durable", "session_only", "unavailable"]).optional(),
  worker: z.enum(["recent", "unobserved", "stale", "unavailable"]).optional(),
  name: z.string().optional(),
  api_version: z.string().optional(),
  app_version: z.string().optional(),
  status: z.enum(["ok", "unavailable"]),
  database: z.object({ status: z.enum(["available", "unavailable"]), persistent: z.boolean().nullable() }),
});
export type Health = z.infer<typeof Health>;

export const Mission = z.object({
  mission_id: z.string(),
  mission_name: z.string(),
  source_id: z.string(),
  drone_id: z.string(),
  property_id: z.string(),
  status: MissionStatus,
  started_at: z.string().nullable(),
  ended_at: z.string().nullable(),
  duration_seconds: z.number().nullable(),
  failure_reason: z.string().nullable(),
  simulated: z.boolean(),
  frame_count: z.number().int(),
  metadata: Json,
});
export type Mission = z.infer<typeof Mission>;

export const MissionPage = z.object({ items: z.array(Mission), pagination: Pagination });

const IncidentFields = {
  incident_id: z.string(),
  mission_id: z.string(),
  ordinal: z.number().int(),
  incident_key: z.string(),
  location: z.string(),
  level: Level,
  title: z.string(),
  reason: z.string(),
  recommendation: z.string(),
  opened_at: z.string(),
  last_seen: z.string(),
  auto_status: AutoStatus,
  closed_at: z.string().nullable(),
  rule_ids: z.array(z.number().int()),
  evidence_hit_ids: z.array(z.string()),
};

export const Incident = z.object(IncidentFields);
export type Incident = z.infer<typeof Incident>;

export const IncidentListItem = z.object({ ...IncidentFields, review_status: ReviewStatus });
export type IncidentListItem = z.infer<typeof IncidentListItem>;

export const IncidentPage = z.object({ items: z.array(IncidentListItem), pagination: Pagination });

/** GET /incidents: every mission's incidents in one batched read. */
export const FleetIncidentPage = IncidentPage.extend({
  mission_total: z.number().int(),
  missions_read: z.number().int(),
  missions_truncated: z.boolean(),
});

export const Provenance = z.object({
  source: z.enum(["SIMULATED", "RECORDED"]),
  perception_modality: z.string().nullable(),
  perception_method: z.string().nullable(),
  simulated_perception: z.boolean(),
  producer: z.string(),
  analysis_version: z.number().int().nullable(),
  config_fingerprint: z.string().nullable(),
  evidence_fingerprint: z.string().nullable(),
});
export type Provenance = z.infer<typeof Provenance>;

export const AnalysisHeader = z.object({
  analysis_version: z.number().int(),
  provenance_recorded: z.boolean(),
  reader: z.string(),
  perception_modality: z.string(),
  analysed_at: z.string(),
  config_fingerprint: z.string(),
  evidence_fingerprint: z.string(),
  frame_count: z.number().int(),
  detection_count: z.number().int(),
  hit_count: z.number().int(),
  incident_count: z.number().int(),
  notification_count: z.number().int(),
  basis_count: z.number().int(),
});
export type AnalysisHeader = z.infer<typeof AnalysisHeader>;

export const RuleHit = z.object({
  hit_id: z.string(),
  mission_id: z.string(),
  frame_id: z.string(),
  ordinal: z.number().int(),
  rule_id: z.number().int(),
  rule_name: z.string(),
  level: Level,
  title: z.string(),
  reason: z.string(),
  recommendation: z.string(),
  timestamp: z.string(),
  location: z.string(),
  incident_key: z.string(),
});
export type RuleHit = z.infer<typeof RuleHit>;

export const HitBasis = z.object({
  hit_id: z.string(),
  ordinal: z.number().int(),
  kind: z.enum(["DETECTION", "TELEMETRY", "HISTORY"]),
  evidence_id: z.string(),
  frame_id: z.string(),
  detection_ordinal: z.number().int().nullable(),
  telemetry_id: z.string().nullable(),
  facts: Json,
});
export type HitBasis = z.infer<typeof HitBasis>;

export const Telemetry = z.object({
  telemetry_id: z.string(),
  mission_id: z.string(),
  sequence: z.number().int(),
  drone_id: z.string(),
  timestamp: z.string(),
  latitude: z.number().nullable(),
  longitude: z.number().nullable(),
  altitude_m: z.number().nullable(),
  heading_deg: z.number().nullable(),
  speed_mps: z.number().nullable(),
  battery_pct: z.number().nullable(),
  location_id: z.string().nullable(),
  missing_fields: z.array(z.string()),
  metadata: Json,
});
export type Telemetry = z.infer<typeof Telemetry>;

export const TelemetryPage = z.object({ items: z.array(Telemetry), pagination: Pagination });

/** A stored frame as listed per mission (`FrameResponse`). */
export const Frame = z.object({
  frame_id: z.string(),
  mission_id: z.string(),
  frame_number: z.number().int(),
  timestamp: z.string(),
  description: z.string(),
  source_id: z.string(),
  location_id: z.string().nullable(),
  image_reference: z.string().nullable(),
  telemetry_reference: z.string().nullable(),
  processing_status: z.enum(["PENDING", "PROCESSED", "FAILED"]),
  metadata: Json,
});
export type Frame = z.infer<typeof Frame>;

export const FramePage = z.object({ items: z.array(Frame), pagination: Pagination });

export const EventKind = z.enum([
  "MISSION_STARTED",
  "FRAME",
  "DETECTION",
  "RULE_HIT",
  "INCIDENT_OPENED",
  "NOTIFICATION",
  "INCIDENT_CLOSED",
  "MISSION_COMPLETED",
  "MISSION_FAILED",
  "REVIEW_ACTION",
]);
export type EventKind = z.infer<typeof EventKind>;

/** One entry of a mission's event history (`EventResponse`): `summary` is the API's own text. */
export const MissionEvent = z.object({
  event_id: z.string(),
  kind: EventKind,
  occurred_at: z.string().nullable(),
  recorded_at: z.string().nullable(),
  sequence: z.number().int(),
  mission_id: z.string(),
  subject_id: z.string(),
  refs: z.array(z.string()),
  summary: z.string(),
});
export type MissionEvent = z.infer<typeof MissionEvent>;

export const EventPage = z.object({ items: z.array(MissionEvent), pagination: Pagination });

export const TelemetryLink = z.object({
  quality: CorrelationQuality,
  telemetry_id: z.string().nullable(),
  time_difference_seconds: z.number().nullable(),
  location_conflict: z.boolean(),
  note: z.string(),
  tolerance_seconds: z.number(),
});
export type TelemetryLink = z.infer<typeof TelemetryLink>;

export const Detection = z.object({
  detection_id: z.string(),
  frame_id: z.string(),
  ordinal: z.number().int(),
  object_type: z.string(),
  label: z.string(),
  colour: z.string().nullable(),
  activity: z.string().nullable(),
  unidentified: z.boolean(),
});
export type Detection = z.infer<typeof Detection>;

export const AnalysedFrame = z.object({
  telemetry_quality: CorrelationQuality,
  telemetry_id: z.string().nullable(),
  telemetry_offset_seconds: z.number().nullable(),
  location_id: z.string().nullable(),
  battery_pct: z.number().nullable(),
  altitude_m: z.number().nullable(),
  unavailable_rules: z.array(z.number().int()),
});

export const FrameRecord = z.object({
  frame_id: z.string(),
  mission_id: z.string(),
  frame_number: z.number().int(),
  timestamp: z.string(),
  description: z.string(),
  source_id: z.string(),
  location_id: z.string().nullable(),
  image_reference: z.string().nullable(),
  processing_status: z.enum(["PENDING", "PROCESSED", "FAILED"]),
  metadata: Json,
  telemetry_link: TelemetryLink.nullable(),
  telemetry: z.array(Telemetry),
  analysis: AnalysedFrame.nullable(),
  detections: z.array(Detection),
  limitations: z.array(z.string()),
});
export type FrameRecord = z.infer<typeof FrameRecord>;

export const Notification = z.object({
  notification_id: z.string(),
  incident_id: z.string(),
  mission_id: z.string(),
  ordinal: z.number().int(),
  kind: z.enum(["NEW", "ESCALATED", "UPDATED"]),
  level: Level,
  title: z.string(),
  reason: z.string(),
  recommendation: z.string(),
  timestamp: z.string(),
  hit_id: z.string(),
  frame_id: z.string(),
});
export type Notification = z.infer<typeof Notification>;

export const Review = z.object({
  incident_id: z.string(),
  status: ReviewStatus,
  assignee: z.string().nullable(),
  version: z.number().int(),
  updated_at: z.string().nullable(),
  notes: z.array(z.object({ author: z.string(), text: z.string(), created_at: z.string() })),
  audit: z.array(
    z.object({
      audit_id: z.string(),
      action: z.enum(["STATUS_CHANGED", "ASSIGNED", "NOTE_ADDED"]),
      actor: z.string(),
      detail: z.string(),
      from_status: ReviewStatus.nullable(),
      to_status: ReviewStatus.nullable(),
      created_at: z.string(),
    }),
  ),
});
export type Review = z.infer<typeof Review>;

export const IncidentDossier = z.object({
  incident: Incident,
  mission: Mission,
  analysis: AnalysisHeader,
  provenance: Provenance,
  hits: z.array(RuleHit),
  basis: z.array(HitBasis),
  frames: z.array(FrameRecord),
  notifications: z.array(Notification),
  review: Review,
  allowed_ids: z.array(z.string()),
  fingerprint: z.string(),
  truncated: z.boolean(),
  limitations: z.array(z.string()),
});
export type IncidentDossier = z.infer<typeof IncidentDossier>;

/** A mission's stored analysis header (`MissionAnalysisResponse`); 404 when never analysed. */
export const MissionAnalysis = z.object({
  mission_id: z.string(),
  simulated: z.boolean(),
  analysis: AnalysisHeader,
  provenance: Provenance,
  limitations: z.array(z.string()),
});
export type MissionAnalysis = z.infer<typeof MissionAnalysis>;

/** GET /missions/{id}: the mission with its telemetry count and correlation summary. */
export const MissionDetail = Mission.extend({
  telemetry_count: z.number().int(),
  correlation: z.object({
    exact: z.number().int(),
    approximate: z.number().int(),
    missing: z.number().int(),
    correlated_frames: z.number().int(),
    up_to_date: z.boolean(),
  }),
});
export type MissionDetail = z.infer<typeof MissionDetail>;

/** A frame's stored telemetry match as served with frame lists (`CorrelationResponse`). */
export const FrameCorrelation = TelemetryLink.extend({
  correlated_at: z.string().nullable(),
  telemetry: Telemetry.nullable(),
});
export type FrameCorrelation = z.infer<typeof FrameCorrelation>;

/** A listed frame with its stored correlation (null when never correlated). */
export const CorrelatedFrame = Frame.extend({ correlation: FrameCorrelation.nullable() });
export type CorrelatedFrame = z.infer<typeof CorrelatedFrame>;

export const CorrelatedFramePage = z.object({ items: z.array(CorrelatedFrame), pagination: Pagination });

/** GET /frames/{id}/evidence: everything stored about one frame. */
export const FrameEvidence = z.object({
  frame: FrameRecord,
  hits: z.array(RuleHit),
  basis: z.array(HitBasis),
  incident_of_hit: z.record(z.string(), z.string()),
  notifications: z.array(Notification),
  provenance: Provenance,
  refs: z.array(z.string()),
});
export type FrameEvidence = z.infer<typeof FrameEvidence>;

// ------------------------------------------------------------------ evidence laboratory

export const EvidenceKind = z.enum(EVIDENCE_KINDS);
export const FingerprintScope = z.enum(FINGERPRINT_SCOPES);

/** One row of GET /evidence (`EvidenceEntryResponse`): a stored record, summarised by the API. */
export const EvidenceEntry = z.object({
  evidence_id: z.string(),
  kind: EvidenceKind,
  scope: z.literal("PERSISTED"),
  mission_id: z.string().nullable(),
  frame_id: z.string().nullable(),
  incident_id: z.string().nullable(),
  /** Site-local event time; null only for review actions. */
  occurred_at: z.string().nullable(),
  /** System time (UTC) when AEGIS stored the record. */
  recorded_at: z.string().nullable(),
  location: z.string().nullable(),
  level: Level.nullable(),
  summary: z.string(),
  source: z.enum(["SIMULATED", "RECORDED"]).nullable(),
  analysis_version: z.number().int().nullable(),
  analysed_at: z.string().nullable(),
  fingerprint_scope: FingerprintScope,
});
export type EvidenceEntry = z.infer<typeof EvidenceEntry>;

export const EvidencePage = z.object({ items: z.array(EvidenceEntry), pagination: Pagination });
export type EvidencePage = z.infer<typeof EvidencePage>;

/** GET /evidence/{id} (`EvidenceItemResponse`): the stored record verbatim; its shape depends on `kind`. */
export const EvidenceItem = z.object({
  evidence_id: z.string(),
  kind: EvidenceKind,
  scope: z.string(),
  mission_id: z.string().nullable(),
  record: Json,
  refs: z.array(z.string()),
  /** Null for review actions: a person's action is not derived evidence. */
  provenance: Provenance.nullable(),
});
export type EvidenceItem = z.infer<typeof EvidenceItem>;

// ------------------------------------------------------------------ system operations

const Credential = z.enum(["set", "not_set", "optional"]);

/** GET /system/status (G3, 2026-12-16): configuration and component status, no secrets. */
export const SystemStatus = z.object({
  checked_at: z.string(),
  api: z.object({
    name: z.string(),
    api_version: z.string(),
    app_version: z.string(),
    environment: z.string(),
    log_level: z.string(),
  }),
  database: z.object({
    status: z.enum(["available", "unavailable"]),
    backend: z.enum(["sqlite", "turso"]),
    persistent: z.boolean(),
    schema_version: z.number().int().nullable(),
    expected_schema_version: z.number().int(),
  }),
  access: z.object({
    authentication: z.boolean(),
    read_key_configured: z.boolean(),
    caller_role: z.enum(["operator", "reader"]).nullable(),
    loopback_bound: z.boolean(),
    cors_origins: z.number().int(),
    rate_limit_per_minute: z.number().int(),
    analyst_rate_limit_per_minute: z.number().int(),
    failed_auth_limit_per_minute: z.number().int(),
    rate_limit_scope: z.string(),
  }),
  analyst: z.object({
    provider: z.string(),
    model: z.string(),
    enabled: z.boolean(),
    routes_available: z.boolean(),
    credential: Credential,
    fallback: z.object({ provider: z.string(), model: z.string(), credential: Credential }).nullable(),
    timeout_seconds: z.number().int(),
    probed: z.literal(false),
    status_requires: z.string(),
  }),
  components: z.array(z.object({ name: z.string(), state: z.string(), detail: z.string(), probed: z.boolean() })),
  limitations: z.array(z.string()),
});
export type SystemStatus = z.infer<typeof SystemStatus>;

const ProviderProbe = z.object({
  provider: z.string(),
  model: z.string(),
  configured: z.boolean(),
  reachable: z.boolean(),
  model_available: z.boolean(),
  supports_tools: z.boolean().nullable(),
  ready: z.boolean(),
  detail: z.string(),
});

/** GET /analyst/status: a live probe of the language model (operator key; loopback without keys). */
export const AnalystStatus = ProviderProbe.extend({
  endpoint: z.string(),
  tools: z.array(z.string()),
  max_rounds: z.number().int(),
  max_tool_calls: z.number().int(),
  fallback: ProviderProbe.nullable(),
  notice: z.string().nullable().optional(),
});
export type AnalystStatus = z.infer<typeof AnalystStatus>;

// ------------------------------------------------------------------ AI analyst (operator key)

const AnalystSeverity = z.enum(["CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO"]);

/** A stored fact behind a cited ID, as a tool retrieved it (never written by the model). */
export const AnalystEvidence = z.object({
  evidence_id: z.string(),
  kind: z.string(),
  occurred_at: z.string().nullable(),
  summary: z.string(),
  origin: z.enum(["STORED_RECORD", "AUTOMATED_ANALYSIS"]),
  details: z.record(z.string(), z.unknown()),
});
export type AnalystEvidence = z.infer<typeof AnalystEvidence>;

const Verification = z.enum(["SUPPORTED", "PARTIALLY_SUPPORTED", "CONTRADICTED", "INCONCLUSIVE"]);
const Claim = z.object({
  deterministic_status: Verification.nullable().optional(),
  review_required: z.boolean().optional(),
  review_decision: z.string().nullable().optional(),
  components: z.array(z.object({
    statement: z.string(),
    status: Verification,
    explanation: z.string(),
    evidence_ids: z.array(z.string()),
  })).optional(),
  claim_id: z.string(),
  mission_id: z.string(),
  statement: z.string(),
  claimed_time: z.string().nullable(),
  claimed_severity: AnalystSeverity,
  sources: z.array(AnalystEvidence),
  incident_ids: z.array(z.string()),
  supporting_ids: z.array(z.string()),
  contradicting_ids: z.array(z.string()),
  conflict_fields: z.array(z.string()).optional(),
  status: Verification,
  explanation: z.string(),
});

export const AnalystFinding = z.object({
  claim_id: z.string().optional(),
  verification: Verification.optional(),
  title: z.string(),
  explanation: z.string(),
  severity: AnalystSeverity,
  occurred_at: z.string().nullable(),
  evidence_ids: z.array(z.string()),
  evidence: z.array(AnalystEvidence),
  severity_basis: z.enum(["INCIDENT_LEVEL", "RULE_HIT_LEVEL", "MODEL_ASSESSMENT"]),
  model_severity: AnalystSeverity.nullable(),
  incident_ids: z.array(z.string()),
});
export type AnalystFinding = z.infer<typeof AnalystFinding>;

export const ToolExecution = z.object({
  round: z.number().int(),
  tool: z.string(),
  arguments: z.record(z.string(), z.unknown()),
  ok: z.boolean(),
  error: z.string().nullable(),
  evidence_count: z.number().int(),
  duration_ms: z.number().int(),
  requested_by: z.enum(["model", "agent"]),
});
export type ToolExecution = z.infer<typeof ToolExecution>;

export const ModelCall = z.object({
  stage: z.string(),
  provider: z.string().nullable(),
  model: z.string(),
  duration_ms: z.number().int(),
});
export type ModelCall = z.infer<typeof ModelCall>;

export const AgentResponse = z.object({
  claims: z.array(Claim).optional(),
  budget: z.object({
    stop_reasons: z.array(z.string()).optional(),
    warnings: z.array(z.string()).optional(),
    used: z.record(z.string(), z.number()).optional(),
    limits: z.record(z.string(), z.number()).optional(),
    unknown_calls: z.record(z.string(), z.number()).optional(),
    elapsed_ms: z.number().optional(),
  }).optional(),
  mission_id: z.string(),
  question: z.string(),
  answer: z.string(),
  summary: z.string(),
  findings: z.array(AnalystFinding),
  incidents: z.array(z.record(z.string(), z.unknown())),
  evidence_ids: z.array(z.string()),
  recommendations: z.array(z.string()),
  tools_used: z.array(z.string()),
  tool_trace: z.array(ToolExecution),
  limitations: z.array(z.string()),
  confidence: z.number().min(0).max(1),
  model: z.string(),
  rounds: z.number().int(),
  removed_citations: z.array(z.string()),
  notices: z.array(z.string()),
  generated_by: z.string(),
  investigation_id: z.string(),
  conversation_id: z.string().nullable(),
  status: z.enum(["COMPLETE", "NO_VALID_ANSWER", "INTERRUPTED"]),
  resumable: z.boolean(),
  simulated: z.boolean().nullable(),
  recommendations_scope: z.enum(["SIMULATED_EXERCISE", "FOR_HUMAN_REVIEW", "NONE"]),
  model_confidence: z.number().nullable(),
  confidence_label: z.enum(["NONE", "LOW", "MODERATE", "HIGH"]),
  confidence_basis: z.array(z.string()),
  retrieved_evidence: z.array(AnalystEvidence),
  model_calls: z.array(ModelCall),
  final_answer_provider: z.string().nullable(),
  duration_ms: z.number().int(),
});
export type AgentResponse = z.infer<typeof AgentResponse>;

/** Follow-up context, held by the browser and sent back; the API re-verifies every cited ID. */
export const Conversation = z
  .object({
    mission_id: z.string().regex(/^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/),
    conversation_id: z.string().regex(/^[A-Za-z0-9_-]{1,64}$/),
    turns: z
      .array(
        z
          .object({
            question: z.string().max(1000),
            summary: z.string().max(600),
            findings: z.array(z.record(z.string(), z.unknown())).max(6),
            evidence_ids: z.array(z.string().max(120)).max(200),
          })
          .strict(),
      )
      .max(20),
  })
  .strict();
export type Conversation = z.infer<typeof Conversation>;

export const AnalystAnswer = z.object({
  response: AgentResponse, conversation: Conversation, stored: z.boolean().optional(), session_only: z.boolean().optional(),
});
export type AnalystAnswer = z.infer<typeof AnalystAnswer>;
