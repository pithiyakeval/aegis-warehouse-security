import { describe, expect, it } from "vitest";

import {
  composeQuestion,
  evidenceIndex,
  type EvidenceFact,
  followUpTemplates,
  formatElapsed,
  formatMs,
  parseFocus,
  questionProblem,
  recordHref,
  reportText,
  type ReportSource,
  splitCitations,
  toolWords,
  traceRounds,
  modelLine,
} from "@/lib/analyst";

const fact = (id: string, kind = "FRAME"): EvidenceFact => ({
  evidence_id: id,
  kind,
  occurred_at: "2026-07-01T23:09:00",
  summary: `summary of ${id}`,
  origin: kind === "INCIDENT" ? "AUTOMATED_ANALYSIS" : "STORED_RECORD",
  details: {},
});

describe("focus", () => {
  const incidents = ["AEGIS-SYN-007-I001"];

  it("reads an incident or evidence ID and ignores anything malformed", () => {
    expect(parseFocus("AEGIS-SYN-007-I001", incidents)).toEqual({ kind: "incident", id: "AEGIS-SYN-007-I001" });
    expect(parseFocus("AEGIS-SYN-007-F000123", incidents)).toEqual({ kind: "evidence", id: "AEGIS-SYN-007-F000123" });
    expect(parseFocus("<script>", incidents)).toBeNull();
    expect(parseFocus("", incidents)).toBeNull();
    expect(parseFocus(undefined, incidents)).toBeNull();
  });

  it("is sent as a sentence before the question, never as a scope the API does not have", () => {
    expect(composeQuestion("  What happened?  ", null)).toBe("What happened?");
    expect(composeQuestion("What happened?", { kind: "incident", id: "X-I001" })).toBe("Focus on incident X-I001. What happened?");
    expect(composeQuestion("Why?", { kind: "evidence", id: "X-F000001" })).toBe("Focus on the evidence record X-F000001. Why?");
  });

  it("counts the focus against the API's 1000-character limit", () => {
    expect(questionProblem("   ", null)).toBe("Type a question first.");
    expect(questionProblem("a".repeat(1000), null)).toBeNull();
    expect(questionProblem("a".repeat(990), { kind: "incident", id: "X-I001" })).toMatch(/limit is 1000/);
  });
});

describe("trace", () => {
  it("groups the returned trace by round, AEGIS's opening read first and the final answer last", () => {
    const tool = (round: number, name: string) => ({
      round,
      tool: name,
      arguments: {},
      ok: true,
      error: null,
      evidence_count: 1,
      duration_ms: 5,
      requested_by: round === 0 ? ("agent" as const) : ("model" as const),
    });
    const call = (stage: string) => ({ stage, provider: "ollama", model: "m", duration_ms: 1000 });
    const rounds = traceRounds(
      [call("round 1"), call("round 2"), call("final answer")],
      [tool(0, "get_mission_summary"), tool(1, "search_frames"), tool(1, "search_frames"), tool(2, "get_incident_details")],
    );
    expect(rounds.map((r) => [r.label, r.calls.length, r.tools.length])).toEqual([
      ["Opening read by AEGIS", 0, 1],
      ["Round 1", 1, 2],
      ["Round 2", 1, 1],
      ["Final answer", 1, 0],
    ]);
  });

  it("names the API's tools in words and keeps an unknown name as is", () => {
    expect(toolWords("get_mission_timeline")).toBe("Mission timeline");
    expect(toolWords("new_tool")).toBe("new_tool");
  });

  it("formats measured times", () => {
    expect(formatElapsed(0)).toBe("0:00");
    expect(formatElapsed(283_400)).toBe("4:43");
    expect(formatElapsed(3_725_000)).toBe("1:02:05");
    expect(formatMs(87)).toBe("87 ms");
    expect(formatMs(31_929)).toBe("31.9 s");
    expect(formatMs(109_265)).toBe("1:49");
  });
});

describe("citations", () => {
  it("indexes every retrieved fact once, findings' evidence first", () => {
    const index = evidenceIndex([{ evidence: [fact("A-F000001")] }], [fact("A-F000001", "OTHER"), fact("A-I001", "INCIDENT")]);
    expect([...index.keys()]).toEqual(["A-F000001", "A-I001"]);
    expect(index.get("A-F000001")?.kind).toBe("FRAME");
  });

  it("links only verified IDs, whole words only", () => {
    const known = new Set(["AEGIS-SYN-007-I001", "AEGIS-SYN-007-I0011"]);
    const parts = splitCitations("See AEGIS-SYN-007-I001, not AEGIS-SYN-007-I002 or XAEGIS-SYN-007-I001.", known);
    expect(parts).toEqual([
      { text: "See " },
      { id: "AEGIS-SYN-007-I001" },
      { text: ", not AEGIS-SYN-007-I002 or XAEGIS-SYN-007-I001." },
    ]);
    expect(splitCitations("plain", new Set())).toEqual([{ text: "plain" }]);
  });

  it("opens incidents in their dossier and every other record in the laboratory", () => {
    expect(recordHref("AEGIS-SYN-007-I001", "INCIDENT")).toBe("/incidents/AEGIS-SYN-007-I001");
    expect(recordHref("AEGIS-SYN-007-F000123", "FRAME")).toBe("/evidence/AEGIS-SYN-007-F000123");
  });
});

describe("report and follow-ups", () => {
  const source: ReportSource = {
    mission_id: "AEGIS-SYN-007",
    question: "What happened?",
    status: "COMPLETE",
    summary: "A person at Gate A.",
    answer: "A person stood at Gate A.",
    findings: [
      {
        title: "Person at Gate A",
        severity: "CRITICAL",
        severity_basis: "INCIDENT_LEVEL",
        occurred_at: "2026-07-01T23:09:00",
        explanation: "Seen at night.",
        evidence_ids: ["AEGIS-SYN-007-I001"],
      },
    ],
    recommendations: ["Review the gate footage."],
    recommendations_scope: "SIMULATED_EXERCISE",
    limitations: ["Text perception only."],
    confidence: 0.5,
    confidence_label: "MODERATE",
    confidence_basis: ["Capped at 0.50."],
    removed_citations: [],
    model: "ministral-3:3b",
    final_answer_provider: "ollama",
    investigation_id: "a".repeat(32),
    generated_by: "language model (interpretation) over stored AEGIS evidence (facts)",
    simulated: true,
  };

  it("labels interpretation and facts, and says the report is not stored", () => {
    const text = reportText(source, "Night patrol");
    expect(text).toContain("Night patrol (AEGIS-SYN-007), simulated mission");
    expect(text).toContain("Summary (model interpretation):");
    expect(text).toContain("[CRITICAL, stored incident level] Person at Gate A");
    expect(text).toContain("Evidence: AEGIS-SYN-007-I001");
    expect(text).toContain("For a simulated exercise");
    expect(text).toContain("Not stored by AEGIS.");
  });

  it("does not call AEGIS's own notice an interpretation", () => {
    const text = reportText({ ...source, status: "NO_VALID_ANSWER", summary: "No valid answer from the model.", answer: "No interpretation." }, "N");
    expect(text).toContain("No interpretation was written. AEGIS notice:");
    expect(text).not.toContain("(model interpretation)");
  });

  it("offers templates built from the answer's own findings", () => {
    expect(followUpTemplates(source.findings)).toEqual([
      "Which stored evidence supports “Person at Gate A”, and what would contradict it?",
      "What is missing or uncertain in this answer?",
    ]);
    expect(followUpTemplates([])).toEqual(["What is missing or uncertain in this answer?"]);
  });
});

describe("modelLine", () => {
  it("names one model once, a finalizer apart, and no writer when none wrote the answer", () => {
    expect(modelLine({ model: "m", final_answer_provider: "m" })).toBe("m");
    expect(modelLine({ model: "m", final_answer_provider: "f" })).toBe("written by f, investigated by m");
    expect(modelLine({ model: "m", final_answer_provider: null })).toBe("investigated by m; no model wrote the answer");
  });
});
