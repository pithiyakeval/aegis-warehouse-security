/**
 * AI Analyst, as pure functions over what the API returned. Nothing here writes, scores or infers:
 * labels translate the API's own enums, grouping orders the API's own trace, and a question's focus
 * is plain text added to the question (the API scopes investigations to a mission, nothing finer).
 */

export const MAX_QUESTION_CHARS = 1000; // the API's limit (MAX_QUESTION_CHARS)
const MISSION_ID = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/;
const EVIDENCE_ID = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,119}$/;
export const INVESTIGATION_ID = /^[0-9a-f]{32}$/;

export function isMissionId(value: string): boolean {
  return MISSION_ID.test(value);
}

// ------------------------------------------------------------------ shapes (subset of the API's)

export type Severity = "CRITICAL" | "HIGH" | "MEDIUM" | "LOW" | "INFO";
export type ConfidenceLabel = "NONE" | "LOW" | "MODERATE" | "HIGH";
export type SeverityBasis = "INCIDENT_LEVEL" | "RULE_HIT_LEVEL" | "MODEL_ASSESSMENT";
export type InvestigationStatus = "COMPLETE" | "NO_VALID_ANSWER" | "INTERRUPTED";
export type EvidenceOrigin = "STORED_RECORD" | "AUTOMATED_ANALYSIS";

export interface EvidenceFact {
  evidence_id: string;
  kind: string;
  occurred_at: string | null;
  summary: string;
  origin: EvidenceOrigin;
  details: Record<string, unknown>;
}

export interface TraceTool {
  round: number;
  tool: string;
  arguments: Record<string, unknown>;
  ok: boolean;
  error: string | null;
  evidence_count: number;
  duration_ms: number;
  requested_by: "model" | "agent";
}

export interface TraceModelCall {
  stage: string;
  provider: string | null;
  model: string;
  duration_ms: number;
}

// ------------------------------------------------------------------ labels for the API's enums

export const CONFIDENCE_LABEL: Record<ConfidenceLabel, string> = {
  NONE: "No confidence",
  LOW: "Low confidence",
  MODERATE: "Moderate confidence",
  HIGH: "High confidence",
};

export const SEVERITY_BASIS: Record<SeverityBasis, { label: string; title: string }> = {
  INCIDENT_LEVEL: { label: "Stored incident level", title: "Taken from the level of the stored incident this finding cites" },
  RULE_HIT_LEVEL: { label: "Stored rule level", title: "Taken from the level of the stored rule hit this finding cites" },
  MODEL_ASSESSMENT: {
    label: "Model assessment",
    title: "No stored incident or rule hit is cited: the model's own assessment, capped by AEGIS",
  },
};

export const ORIGIN_LABEL: Record<EvidenceOrigin, { label: string; title: string }> = {
  STORED_RECORD: { label: "Stored record", title: "Recorded mission data, read from the database by a tool" },
  AUTOMATED_ANALYSIS: {
    label: "Automated analysis",
    title: "Produced by AEGIS's deterministic pipeline (detections, rule hits, incidents), read by a tool",
  },
};

export const STATUS_LABEL: Record<InvestigationStatus, string> = {
  COMPLETE: "Complete",
  NO_VALID_ANSWER: "No valid answer",
  INTERRUPTED: "Interrupted",
};

export const RECOMMENDATIONS_SCOPE: Record<"SIMULATED_EXERCISE" | "FOR_HUMAN_REVIEW" | "NONE", string> = {
  SIMULATED_EXERCISE: "For a simulated exercise: not actions for a real site",
  FOR_HUMAN_REVIEW: "Suggestions for human review: nothing is done automatically",
  NONE: "",
};

/** Tool names as words (the API's nine read-only tools; an unknown name is shown as is). */
const TOOL_WORDS: Record<string, string> = {
  search_frames: "Search frames",
  get_frame_details: "Frame details",
  get_mission_details: "Mission details",
  search_telemetry: "Search telemetry",
  get_mission_timeline: "Mission timeline",
  get_correlated_evidence: "Correlated evidence",
  search_incidents: "Search incidents",
  get_incident_details: "Incident details",
  get_mission_summary: "Mission summary",
};

export function toolWords(name: string): string {
  return TOOL_WORDS[name] ?? name;
}

/** Which model wrote the final answer, and which investigated, without repeating one name. */
export function modelLine(r: { model: string; final_answer_provider: string | null }): string {
  if (!r.final_answer_provider) return `investigated by ${r.model}; no model wrote the answer`;
  if (r.final_answer_provider === r.model) return r.model;
  return `written by ${r.final_answer_provider}, investigated by ${r.model}`;
}

export function percent(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  return `${Math.round(value * 100)}%`;
}

/** Elapsed time as m:ss (or h:mm:ss), for a measured wait. */
export function formatElapsed(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = String(total % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${s}` : `${m}:${s}`;
}

export function formatMs(ms: number): string {
  if (ms < 1000) return `${ms} ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)} s`;
  return formatElapsed(ms);
}

// ------------------------------------------------------------------ focus (sent as question text)

export type Focus = { kind: "incident" | "evidence"; id: string } | null;

/** Reads `?focus=` (an evidence or incident ID); anything malformed is ignored, never sent. */
export function parseFocus(value: string | undefined, incidentIds: readonly string[]): Focus {
  if (!value || !EVIDENCE_ID.test(value)) return null;
  return { kind: incidentIds.includes(value) ? "incident" : "evidence", id: value };
}

/**
 * The question as sent. A focus is a sentence before the question: the API has no finer scope than
 * the mission, so the model is asked, not forced, to concentrate on it.
 */
export function composeQuestion(question: string, focus: Focus): string {
  const text = question.trim();
  if (!focus) return text;
  const lead =
    focus.kind === "incident" ? `Focus on incident ${focus.id}.` : `Focus on the evidence record ${focus.id}.`;
  return `${lead} ${text}`;
}

export function questionProblem(question: string, focus: Focus): string | null {
  if (!question.trim()) return "Type a question first.";
  const length = composeQuestion(question, focus).length;
  if (length > MAX_QUESTION_CHARS) return `The question is ${length} characters with its focus; the limit is ${MAX_QUESTION_CHARS}.`;
  return null;
}

// ------------------------------------------------------------------ the trace, in the API's order

export interface TraceRound {
  key: string;
  label: string;
  calls: TraceModelCall[];
  tools: TraceTool[];
}

/**
 * Groups the returned trace for reading: each tool round with the model call that chose its tools,
 * then the final-answer calls. Order and timings are the API's; nothing is added.
 */
export function traceRounds(modelCalls: readonly TraceModelCall[], tools: readonly TraceTool[]): TraceRound[] {
  const rounds = new Map<number, TraceRound>();
  const roundOf = (n: number) => {
    let r = rounds.get(n);
    if (!r) {
      // Round 0 is AEGIS's own opening read, before the model is asked anything.
      r = { key: `round-${n}`, label: n === 0 ? "Opening read by AEGIS" : `Round ${n}`, calls: [], tools: [] };
      rounds.set(n, r);
    }
    return r;
  };
  const closing: TraceModelCall[] = [];
  for (const call of modelCalls) {
    const m = /^round (\d+)$/i.exec(call.stage);
    if (m) roundOf(Number(m[1])).calls.push(call);
    else closing.push(call);
  }
  for (const tool of tools) roundOf(tool.round).tools.push(tool);
  const out = [...rounds.entries()].sort(([a], [b]) => a - b).map(([, r]) => r);
  if (closing.length) out.push({ key: "final", label: "Final answer", calls: closing, tools: [] });
  return out;
}

// ------------------------------------------------------------------ citations

/** Every stored fact the investigation retrieved, by ID (findings' evidence first, then the rest). */
export function evidenceIndex(
  findings: readonly { evidence: readonly EvidenceFact[] }[],
  retrieved: readonly EvidenceFact[],
): Map<string, EvidenceFact> {
  const index = new Map<string, EvidenceFact>();
  for (const f of findings) for (const e of f.evidence) if (!index.has(e.evidence_id)) index.set(e.evidence_id, e);
  for (const e of retrieved) if (!index.has(e.evidence_id)) index.set(e.evidence_id, e);
  return index;
}

/** Where a cited record opens in this workstation: incidents in their dossier, all else in the laboratory. */
export function recordHref(evidenceId: string, kind: string | undefined): string {
  const id = encodeURIComponent(evidenceId);
  return kind === "INCIDENT" ? `/incidents/${id}` : `/evidence/${id}`;
}

/** Splits text around cited IDs so each can be rendered as a link; only IDs in `known` are linked. */
export function splitCitations(text: string, known: ReadonlySet<string>): ({ text: string } | { id: string })[] {
  if (!known.size) return [{ text }];
  const ids = [...known].sort((a, b) => b.length - a.length).map((id) => id.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  const pattern = new RegExp(`(?<![A-Za-z0-9_.-])(${ids.join("|")})(?![A-Za-z0-9_-])`, "g");
  const parts: ({ text: string } | { id: string })[] = [];
  let last = 0;
  for (const m of text.matchAll(pattern)) {
    const at = m.index ?? 0;
    if (at > last) parts.push({ text: text.slice(last, at) });
    parts.push({ id: m[1] ?? m[0] });
    last = at + m[0].length;
  }
  if (last < text.length) parts.push({ text: text.slice(last) });
  return parts;
}

// ------------------------------------------------------------------ follow-ups and the report

/**
 * Question templates for the next turn, filled from this answer's own findings. They are the
 * interface's suggestions, not model output, and are labelled as such where they are shown.
 */
export function followUpTemplates(findings: readonly { title: string; evidence_ids: readonly string[] }[]): string[] {
  const out: string[] = [];
  const first = findings.find((f) => f.evidence_ids.length);
  if (first) out.push(`Which stored evidence supports “${first.title}”, and what would contradict it?`);
  if (findings.length > 1) out.push("Order these findings in time and explain how they relate.");
  out.push("What is missing or uncertain in this answer?");
  return out;
}

export interface ReportSource {
  mission_id: string;
  question: string;
  status: InvestigationStatus;
  summary: string;
  answer: string;
  claims?: readonly { status: string; statement: string; explanation: string; contradicting_ids: readonly string[] }[];
  findings: readonly {
    verification?: string;
    title: string;
    severity: Severity;
    severity_basis: SeverityBasis;
    occurred_at: string | null;
    explanation: string;
    evidence_ids: readonly string[];
  }[];
  recommendations: readonly string[];
  recommendations_scope: keyof typeof RECOMMENDATIONS_SCOPE;
  limitations: readonly string[];
  confidence: number;
  confidence_label: ConfidenceLabel;
  confidence_basis: readonly string[];
  removed_citations: readonly string[];
  model: string;
  final_answer_provider: string | null;
  investigation_id: string;
  generated_by: string;
  simulated: boolean | null;
}

/** The answer as plain text for copying: every part labelled as fact or interpretation, as on screen. */
export function reportText(r: ReportSource, missionName: string): string {
  const lines = [
    `AEGIS AI analyst report: ${missionName} (${r.mission_id})${r.simulated ? ", simulated mission" : ""}`,
    `Question: ${r.question}`,
    `Status: ${STATUS_LABEL[r.status]} · ${CONFIDENCE_LABEL[r.confidence_label]} (${percent(r.confidence)})`,
    "",
    ...(r.status === "COMPLETE"
      ? ["Summary (model interpretation):", r.summary || "(none)", "", "Answer (model interpretation):", r.answer || "(none)"]
      : ["No interpretation was written. AEGIS notice:", r.answer]),
  ];
  for (const claim of r.claims ?? []) {
    lines.push("", claim.status, claim.statement, claim.explanation);
    if (claim.contradicting_ids.length) lines.push("Conflicts: " + claim.contradicting_ids.join(", "));
  }
  if (r.findings.length) {
    lines.push("", "Findings (interpretation, each tied to stored evidence):");
    r.findings.forEach((f, i) => {
      if (f.verification) lines.push(f.verification);
      lines.push(
        `${i + 1}. [${f.severity}, ${SEVERITY_BASIS[f.severity_basis].label.toLowerCase()}] ${f.title}${f.occurred_at ? ` (${f.occurred_at}, site time)` : ""}`,
        `   ${f.explanation}`,
        `   Evidence: ${f.evidence_ids.length ? f.evidence_ids.join(", ") : "none cited"}`,
      );
    });
  }
  if (r.recommendations.length) {
    lines.push("", `Recommendations${RECOMMENDATIONS_SCOPE[r.recommendations_scope] ? ` (${RECOMMENDATIONS_SCOPE[r.recommendations_scope]})` : ""}:`);
    for (const item of r.recommendations) lines.push(`- ${item}`);
  }
  if (r.limitations.length) {
    lines.push("", "Limitations:");
    for (const item of r.limitations) lines.push(`- ${item}`);
  }
  if (r.confidence_basis.length) {
    lines.push("", "Confidence basis:");
    for (const item of r.confidence_basis) lines.push(`- ${item}`);
  }
  if (r.removed_citations.length) lines.push("", `Removed citations (not in the retrieved evidence): ${r.removed_citations.join(", ")}`);
  lines.push(
    "",
    `Produced by: ${r.generated_by}; ${modelLine(r)}.`,
    `Investigation ${r.investigation_id || "(none)"}. Not stored by AEGIS.`,
  );
  return lines.join("\n");
}
