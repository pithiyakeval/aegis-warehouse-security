/**
 * The Digital Evidence Laboratory, as pure functions: the registry search held in the URL, kind
 * vocabulary, links between records, and how the API's fingerprint coverage is presented.
 *
 * Nothing here decides what evidence exists or whether it is intact: the API lists, filters and
 * resolves records, and reports `fingerprint_scope`. This module only says it in words, and never
 * says "checked" or "verified": no read-only integrity check exists (gap G15, proposed).
 */

/** The persisted evidence kinds the API lists and resolves, in causal order. */
export const EVIDENCE_KINDS = [
  "MISSION",
  "FRAME",
  "TELEMETRY",
  "DETECTION",
  "RULE_HIT",
  "INCIDENT",
  "NOTIFICATION",
  "AUDIT",
] as const;
export type EvidenceKindName = (typeof EVIDENCE_KINDS)[number];

export const FINGERPRINT_SCOPES = ["ANALYSIS_INPUT", "ANALYSIS_OUTPUT", "NOT_COVERED"] as const;
export type FingerprintScopeName = (typeof FINGERPRINT_SCOPES)[number];

export const KIND_LABEL: Record<EvidenceKindName, string> = {
  MISSION: "Mission",
  FRAME: "Frame",
  TELEMETRY: "Telemetry",
  DETECTION: "Detection",
  RULE_HIT: "Rule hit",
  INCIDENT: "Incident",
  NOTIFICATION: "Notification",
  AUDIT: "Review action",
};

export const KIND_PLURAL: Record<EvidenceKindName, string> = {
  MISSION: "Missions",
  FRAME: "Frames",
  TELEMETRY: "Telemetry",
  DETECTION: "Detections",
  RULE_HIT: "Rule hits",
  INCIDENT: "Incidents",
  NOTIFICATION: "Notifications",
  AUDIT: "Review actions",
};

/** What a record of each kind is, in one line, and who wrote it. */
export const KIND_NOTE: Record<EvidenceKindName, string> = {
  MISSION: "A drone mission as imported: identity, lifecycle and stored metadata.",
  FRAME: "A frame as imported: the stored text description of what the camera saw, not an image.",
  TELEMETRY: "A telemetry record as logged by the drone; fields it did not report are left empty.",
  DETECTION: "An object the keyword reader found in a frame's description text. Not computer vision.",
  RULE_HIT: "A deterministic rule that fired on a frame, its detections or its telemetry.",
  INCIDENT: "Rule hits merged into one incident by the mission analysis.",
  NOTIFICATION: "A notification the analysis raised when an incident opened, escalated or closed.",
  AUDIT: "A review action a named person recorded on an incident.",
};

// ------------------------------------------------------------------ IDs and links

/** The API's evidence-ID form (path pattern of GET /evidence/{id}); anything else is never sent. */
const EVIDENCE_ID = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,119}$/;
const MISSION_ID = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/;

export function isEvidenceIdForm(value: string): boolean {
  return EVIDENCE_ID.test(value);
}

const enc = encodeURIComponent;

export const evidenceHref = (id: string) => `/evidence/${enc(id)}`;
export const missionHref = (missionId: string) => `/missions/${enc(missionId)}`;
/** The frame inspector of the mission record (Mission Control), on its Frames tab. */
export const frameHref = (missionId: string, frameId: string) => `/missions/${enc(missionId)}?frame=${enc(frameId)}#frames`;
export const incidentHref = (incidentId: string) => `/incidents/${enc(incidentId)}`;

/**
 * What an ID names, read from its documented form (`<mission>-F000123`, `-T…`, `-D01`, `-H01`,
 * `-I001`, `-N01`, `AUD-n`). A label for a link only: the link resolves the ID with the API, which
 * decides what it is.
 */
export function kindFromIdForm(id: string): EvidenceKindName | null {
  if (/^AUD-\d+$/.test(id)) return "AUDIT";
  if (/-F\d+-D\d+$/.test(id)) return "DETECTION";
  if (/-F\d+-H\d+$/.test(id)) return "RULE_HIT";
  if (/-I\d+-N\d+$/.test(id)) return "NOTIFICATION";
  if (/-I\d+$/.test(id)) return "INCIDENT";
  if (/-F\d+$/.test(id)) return "FRAME";
  if (/-T\d+$/.test(id)) return "TELEMETRY";
  return null;
}

// ------------------------------------------------------------------ integrity

export type IntegrityTone = "recorded" | "unavailable";

export interface IntegrityView {
  /** The short label for a registry row. Never "verified" or "checked". */
  label: string;
  tone: IntegrityTone;
  /** What the stored fingerprints cover for this record, in one sentence. */
  detail: string;
}

export const INTEGRITY: Record<FingerprintScopeName, IntegrityView> = {
  ANALYSIS_INPUT: {
    label: "Fingerprint recorded",
    tone: "recorded",
    detail:
      "Covered by the evidence fingerprint stored with the mission analysis (the mission, its frames with their correlation, and its telemetry). Recorded, not checked since.",
  },
  ANALYSIS_OUTPUT: {
    label: "Inputs fingerprinted",
    tone: "recorded",
    detail:
      "Produced by the stored mission analysis, whose inputs and settings are fingerprinted. This record has no fingerprint of its own.",
  },
  NOT_COVERED: {
    label: "Verification unavailable",
    tone: "unavailable",
    detail: "No stored fingerprint covers this record: the mission was never analysed, or the record is a person's review action.",
  },
};

export type IntegrityStepState = "yes" | "no" | "never";

export interface IntegrityStep {
  key: "recorded" | "checked" | "verified" | "unavailable";
  label: string;
  state: IntegrityStepState;
  /** Why the step has this state, stated from what is stored. */
  reason: string;
}

/**
 * The four integrity states the laboratory distinguishes, for one record. Only "recorded" and
 * "unavailable" can ever be true today: nothing re-computes a stored fingerprint on read, so a
 * fingerprint is never "checked" and a record is never "verified" here.
 */
export function integritySteps(scope: FingerprintScopeName): IntegrityStep[] {
  const covered = scope !== "NOT_COVERED";
  return [
    {
      key: "recorded",
      label: "Fingerprint recorded",
      state: covered ? "yes" : "no",
      reason: covered
        ? scope === "ANALYSIS_INPUT"
          ? "The analysis's stored evidence fingerprint covers records of this kind."
          : "The analysis's inputs and settings are fingerprinted; this record itself is not."
        : "No stored fingerprint covers this record.",
    },
    {
      key: "checked",
      label: "Fingerprint checked",
      state: "no",
      reason:
        "The AEGIS API has no read-only check that recomputes a fingerprint. Fingerprints are compared only when an operator re-runs the analysis.",
    },
    {
      key: "verified",
      label: "Integrity verified",
      state: "never",
      reason: "Not claimed. A recorded fingerprint is not a verification, and no verification exists to show.",
    },
    {
      key: "unavailable",
      label: "Verification unavailable",
      state: covered ? "no" : "yes",
      reason: covered
        ? "A fingerprint is recorded; it simply has not been checked."
        : "Nothing stored could support a verification of this record.",
    },
  ];
}

// ------------------------------------------------------------------ registry search (URL state)

/** Site-local time as `<input type="datetime-local">` writes it, and as the API reads it. */
const LOCAL_TIME = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?$/;
const MAX_TEXT = 200;
const MAX_LOCATION = 64;
const MAX_PAGE = 10_000;

export const EVIDENCE_PAGE_SIZE = 25;

export interface EvidenceSearch {
  kinds: EvidenceKindName[];
  mission: string;
  q: string;
  location: string;
  from: string;
  to: string;
  page: number;
}

export const EMPTY_EVIDENCE_SEARCH: EvidenceSearch = { kinds: [], mission: "", q: "", location: "", from: "", to: "", page: 1 };

export function isEvidenceSearchFiltered(s: EvidenceSearch): boolean {
  return Boolean(s.kinds.length || s.mission || s.q || s.location || s.from || s.to);
}

type Params = Record<string, string | string[] | undefined>;

/**
 * Reads the registry search from URL parameters. A value that is not well formed is dropped and
 * reported, never sent as typed. Whether a range or a mission makes sense is the API's call
 * (INVALID_TIME_RANGE, MISSION_NOT_FOUND), not this function's.
 */
export function evidenceSearchFromParams(params: Params): { search: EvidenceSearch; ignored: string[] } {
  const all = (name: string) => {
    const v = params[name];
    return (Array.isArray(v) ? v : v === undefined ? [] : [v]).map((x) => x.trim()).filter(Boolean);
  };
  const one = (name: string) => all(name)[0] ?? "";
  const ignored: string[] = [];
  const search: EvidenceSearch = { ...EMPTY_EVIDENCE_SEARCH, kinds: [] };

  const kinds = all("kind").flatMap((k) => k.split(","));
  for (const k of kinds) {
    const upper = k.trim().toUpperCase();
    if ((EVIDENCE_KINDS as readonly string[]).includes(upper)) {
      if (!search.kinds.includes(upper as EvidenceKindName)) search.kinds.push(upper as EvidenceKindName);
    } else if (upper) ignored.push(`“${k.slice(0, 40)}” is not a stored evidence kind`);
  }
  search.kinds.sort((a, b) => EVIDENCE_KINDS.indexOf(a) - EVIDENCE_KINDS.indexOf(b));

  const mission = one("mission");
  if (mission) {
    if (MISSION_ID.test(mission)) search.mission = mission;
    else ignored.push("the mission is not a mission ID");
  }
  const q = one("q");
  if (q) {
    if (q.length <= MAX_TEXT) search.q = q;
    else ignored.push("the search text is longer than 200 characters");
  }
  const location = one("place");
  if (location) {
    if (location.length <= MAX_LOCATION) search.location = location;
    else ignored.push("the place name is longer than 64 characters");
  }
  const from = one("from");
  if (from) {
    if (LOCAL_TIME.test(from)) search.from = from;
    else ignored.push("the start time is not a date and time");
  }
  const to = one("to");
  if (to) {
    if (LOCAL_TIME.test(to)) search.to = to;
    else ignored.push("the end time is not a date and time");
  }
  const pageText = one("page");
  if (pageText) {
    const page = Number(pageText);
    if (Number.isInteger(page) && page >= 1 && page <= MAX_PAGE) search.page = page;
    else ignored.push("the page number is not valid");
  }
  return { search, ignored };
}

export function evidenceSearchToParams(s: EvidenceSearch): URLSearchParams {
  const params = new URLSearchParams();
  for (const k of s.kinds) params.append("kind", k);
  if (s.mission) params.set("mission", s.mission);
  if (s.q) params.set("q", s.q);
  if (s.location) params.set("place", s.location);
  if (s.from) params.set("from", s.from);
  if (s.to) params.set("to", s.to);
  if (s.page > 1) params.set("page", String(s.page));
  return params;
}

/** The registry address for a search. */
export function registryHref(s: EvidenceSearch): string {
  const query = evidenceSearchToParams(s).toString();
  return query ? `/evidence?${query}` : "/evidence";
}

/** The API query of GET /evidence for a search (`kind` repeats); empty filters are left out. */
export function registryApiQuery(s: EvidenceSearch, pageSize = EVIDENCE_PAGE_SIZE) {
  return {
    page: s.page,
    page_size: pageSize,
    ...(s.kinds.length ? { kind: [...s.kinds] } : {}),
    ...(s.mission ? { mission_id: s.mission } : {}),
    ...(s.q ? { q: s.q } : {}),
    ...(s.location ? { location: s.location } : {}),
    ...(s.from ? { start_time: s.from } : {}),
    ...(s.to ? { end_time: s.to } : {}),
  };
}

// ------------------------------------------------------------------ stored record, verbatim

export type RecordValue =
  | { type: "null" }
  | { type: "text"; value: string }
  | { type: "number"; value: string }
  | { type: "boolean"; value: string }
  | { type: "object"; fields: RecordField[] }
  | { type: "list"; items: RecordValue[] };

export interface RecordField {
  key: string;
  value: RecordValue;
}

const MAX_DEPTH = 6;

/** A stored record as served (JSON), as a tree of fields in the API's own order. Values are never rewritten. */
export function recordTree(value: unknown, depth = 0): RecordValue {
  if (value === null || value === undefined) return { type: "null" };
  if (typeof value === "string") return { type: "text", value };
  if (typeof value === "number") return { type: "number", value: String(value) };
  if (typeof value === "boolean") return { type: "boolean", value: String(value) };
  if (depth >= MAX_DEPTH) return { type: "text", value: JSON.stringify(value) };
  if (Array.isArray(value)) return { type: "list", items: value.map((v) => recordTree(v, depth + 1)) };
  if (typeof value === "object") {
    return {
      type: "object",
      fields: Object.entries(value as Record<string, unknown>).map(([key, v]) => ({ key, value: recordTree(v, depth + 1) })),
    };
  }
  return { type: "text", value: String(value) };
}

/** `image_reference` of a resolved frame record: undefined when the record is not a frame. */
export function imageReferenceOf(kind: EvidenceKindName, record: Record<string, unknown>): string | null | undefined {
  if (kind !== "FRAME") return undefined;
  const frame = record.frame;
  if (!frame || typeof frame !== "object") return null;
  const ref = (frame as Record<string, unknown>).image_reference;
  return typeof ref === "string" && ref ? ref : null;
}

/** The candidates of a 409 AMBIGUOUS_EVIDENCE_ID, from the API's error details. */
export function ambiguousCandidates(details: unknown): { kind: string; mission_id: string | null }[] {
  if (!details || typeof details !== "object") return [];
  const list = (details as Record<string, unknown>).candidates;
  if (!Array.isArray(list)) return [];
  return list.flatMap((c) => {
    if (!c || typeof c !== "object") return [];
    const { kind, mission_id } = c as Record<string, unknown>;
    if (typeof kind !== "string") return [];
    return [{ kind, mission_id: typeof mission_id === "string" ? mission_id : null }];
  });
}
