import type { IncidentDossier, IncidentListItem, Mission } from "@/server/api/schemas";

/** Shapes taken from the API contracts (docs/NEXTJS_MIGRATION.md §3); values are test data. */

export function mission(overrides: Partial<Mission> = {}): Mission {
  return {
    mission_id: "AEGIS-SYN-010",
    mission_name: "Midday patrol - grain storage fire (simulated)",
    source_id: "syn-drone-01-cam-main",
    drone_id: "syn-drone-01",
    property_id: "warehouse-1",
    status: "COMPLETED",
    started_at: "2026-12-03T12:00:00",
    ended_at: "2026-12-03T12:40:00",
    duration_seconds: 2400,
    failure_reason: null,
    simulated: true,
    frame_count: 34,
    metadata: {},
    ...overrides,
  };
}

export function incident(overrides: Partial<IncidentListItem> = {}): IncidentListItem {
  return {
    incident_id: "AEGIS-SYN-010-I003",
    mission_id: "AEGIS-SYN-010",
    ordinal: 3,
    incident_key: "fire:Zone C",
    location: "Zone C",
    level: "CRITICAL",
    title: "Fire detected at Zone C, 12:22",
    reason: "The drone saw fire at Zone C at 12:22.",
    recommendation: "Notify warehouse management.",
    opened_at: "2026-12-03T12:22:00",
    last_seen: "2026-12-03T12:23:04",
    auto_status: "OPEN",
    closed_at: null,
    rule_ids: [1],
    evidence_hit_ids: ["AEGIS-SYN-010-F021601-H01"],
    review_status: "NEW",
    ...overrides,
  };
}

export function dossier(): IncidentDossier {
  const { review_status: _review, ...inc } = incident();
  void _review;
  return {
    incident: inc,
    mission: mission(),
    analysis: {
      analysis_version: 2,
      provenance_recorded: true,
      reader: "keyword",
      perception_modality: "TEXT_DESCRIPTION",
      analysed_at: "2026-12-14T11:26:11Z",
      config_fingerprint: "c".repeat(64),
      evidence_fingerprint: "e".repeat(64),
      frame_count: 34,
      detection_count: 15,
      hit_count: 10,
      incident_count: 5,
      notification_count: 5,
      basis_count: 12,
    },
    provenance: {
      source: "SIMULATED",
      perception_modality: "TEXT_DESCRIPTION",
      perception_method: "keyword",
      simulated_perception: true,
      producer: "mission-analysis",
      analysis_version: 2,
      config_fingerprint: "c".repeat(64),
      evidence_fingerprint: "e".repeat(64),
    },
    hits: [
      {
        hit_id: "AEGIS-SYN-010-F023521-H01",
        mission_id: "AEGIS-SYN-010",
        frame_id: "AEGIS-SYN-010-F023521",
        ordinal: 1,
        rule_id: 1,
        rule_name: "Smoke or fire",
        level: "CRITICAL",
        title: "Fire detected at Zone C, 12:23",
        reason: "Fire seen again.",
        recommendation: "Call the fire team.",
        timestamp: "2026-12-03T12:23:04",
        location: "Zone C",
        incident_key: "fire:Zone C",
      },
      {
        hit_id: "AEGIS-SYN-010-F021601-H01",
        mission_id: "AEGIS-SYN-010",
        frame_id: "AEGIS-SYN-010-F021601",
        ordinal: 1,
        rule_id: 1,
        rule_name: "Smoke or fire",
        level: "CRITICAL",
        title: "Fire detected at Zone C, 12:22",
        reason: "The drone saw fire at Zone C at 12:22.",
        recommendation: "Call the fire team.",
        timestamp: "2026-12-03T12:22:00",
        location: "Zone C",
        incident_key: "fire:Zone C",
      },
    ],
    basis: [],
    frames: [],
    notifications: [
      {
        notification_id: "AEGIS-SYN-010-I003-N01",
        incident_id: "AEGIS-SYN-010-I003",
        mission_id: "AEGIS-SYN-010",
        ordinal: 1,
        kind: "NEW",
        level: "CRITICAL",
        title: "NEW: Fire detected at Zone C",
        reason: "Fire.",
        recommendation: "Call the fire team.",
        timestamp: "2026-12-03T12:22:00",
        hit_id: "AEGIS-SYN-010-F021601-H01",
        frame_id: "AEGIS-SYN-010-F021601",
      },
    ],
    review: { incident_id: "AEGIS-SYN-010-I003", status: "NEW", assignee: null, version: 0, updated_at: null, notes: [], audit: [] },
    allowed_ids: ["AEGIS-SYN-010-I003"],
    fingerprint: "f".repeat(64),
    truncated: false,
    limitations: ["The mission's frames are simulated."],
  };
}
