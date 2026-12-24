// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import type { AnalystResult } from "@/app/analyst/actions";
import { AnalystDesk, type DeskCapability, type DeskMission } from "@/components/analyst/analyst-desk";
import type { AgentResponse } from "@/server/api/schemas";

const saved = vi.fn();
const reopen = vi.fn();
const askAnalyst = vi.fn<(input: unknown) => Promise<AnalystResult>>();
const resumeInvestigation = vi.fn<(input: unknown) => Promise<AnalystResult>>();
vi.mock("@/app/analyst/actions", () => ({
  savedInvestigations: (id: string) => saved(id),
  openInvestigation: (input: unknown) => reopen(input),
  askAnalyst: (input: unknown) => askAnalyst(input),
  resumeInvestigation: (input: unknown) => resumeInvestigation(input),
}));

beforeAll(() => {
  window.matchMedia ??= ((query: string) => ({ matches: false, media: query, addEventListener() {}, removeEventListener() {} })) as never;
});
afterEach(() => {
  cleanup();
  askAnalyst.mockReset();
  resumeInvestigation.mockReset();
});

const MISSION: DeskMission = {
  id: "AEGIS-SYN-007",
  name: "Night patrol",
  simulated: true,
  status: "COMPLETED",
  frames: 17,
  incidents: [{ id: "AEGIS-SYN-007-I001", level: "CRITICAL", title: "Person at Gate A", location: "Gate A" }],
};

const READY: DeskCapability = {
  canAsk: true,
  reason: null,
  probed: true,
  provider: "ollama",
  model: "ministral-3:3b",
  detail: "ready",
  notice: null,
  fallback: null,
  tools: ["search_frames", "get_incident_details"],
  maxRounds: 4,
  maxToolCalls: 8,
  modelTimeoutSeconds: 300,
  waitLimitMs: 900_000,
  rateLimitPerMinute: 6,
  statusRequestId: "s".repeat(32),
};

const ID = "c".repeat(32);
function response(over: Partial<AgentResponse> = {}): AgentResponse {
  const incident = {
    evidence_id: "AEGIS-SYN-007-I001",
    kind: "INCIDENT",
    occurred_at: "2026-07-01T23:09:00",
    summary: "CRITICAL · Person at Gate A",
    origin: "AUTOMATED_ANALYSIS" as const,
    details: { level: "CRITICAL" },
  };
  return {
    mission_id: "AEGIS-SYN-007",
    question: "What happened?",
    answer: "A person stood at Gate A (AEGIS-SYN-007-I001).",
    summary: "A person at Gate A at night.",
    findings: [
      {
        title: "Person at Gate A",
        explanation: "Seen at night.",
        severity: "CRITICAL",
        occurred_at: "2026-07-01T23:09:00",
        evidence_ids: ["AEGIS-SYN-007-I001"],
        evidence: [incident],
        severity_basis: "INCIDENT_LEVEL",
        model_severity: "HIGH",
        incident_ids: ["AEGIS-SYN-007-I001"],
      },
    ],
    incidents: [{ incident_id: "AEGIS-SYN-007-I001", level: "CRITICAL", title: "Person at Gate A" }],
    evidence_ids: ["AEGIS-SYN-007-I001"],
    recommendations: ["Review the gate."],
    tools_used: ["search_incidents"],
    tool_trace: [
      { round: 1, tool: "search_incidents", arguments: { query: "gate" }, ok: true, error: null, evidence_count: 1, duration_ms: 4, requested_by: "model" },
    ],
    limitations: ["Text perception only."],
    confidence: 0.62,
    model: "ministral-3:3b",
    rounds: 1,
    removed_citations: ["AEGIS-SYN-007-F999999"],
    notices: [],
    generated_by: "language model (interpretation) over stored AEGIS evidence (facts)",
    investigation_id: ID,
    conversation_id: "conv1",
    status: "COMPLETE",
    resumable: false,
    simulated: true,
    recommendations_scope: "SIMULATED_EXERCISE",
    model_confidence: 0.9,
    confidence_label: "MODERATE",
    confidence_basis: ["Capped at 0.70."],
    retrieved_evidence: [incident],
    model_calls: [
      { stage: "round 1", provider: "ollama", model: "ministral-3:3b", duration_ms: 1000 },
      { stage: "final answer", provider: "ollama", model: "ministral-3:3b", duration_ms: 2000 },
    ],
    final_answer_provider: "ollama",
    duration_ms: 3100,
    ...over,
  };
}

const CONVERSATION = {
  mission_id: "AEGIS-SYN-007",
  conversation_id: "conv1",
  turns: [{ question: "What happened?", summary: "A person at Gate A at night.", findings: [], evidence_ids: ["AEGIS-SYN-007-I001"] }],
};

function desk(capability = READY, focus: { kind: "incident"; id: string } | null = null) {
  return render(<AnalystDesk missions={[MISSION]} initialMission={MISSION.id} initialFocus={focus} capability={capability} incidentsReadable />);
}

const question = () => screen.getByLabelText("Question", { exact: true }) as HTMLTextAreaElement;

describe("the investigation desk", () => {
  it("sends the question with its focus, waits honestly, then shows the answer and inspector", async () => {
    let finish: (r: AnalystResult) => void = () => {};
    askAnalyst.mockReturnValue(new Promise((resolve) => (finish = resolve)));
    desk(READY, { kind: "incident", id: "AEGIS-SYN-007-I001" });
    fireEvent.change(question(), { target: { value: "What happened?" } });
    fireEvent.click(screen.getByRole("button", { name: /Investigate/ }));

    expect(askAnalyst).toHaveBeenCalledWith({
      missionId: "AEGIS-SYN-007",
      question: "Focus on incident AEGIS-SYN-007-I001. What happened?",
      conversation: null,
    });
    const waiting = screen.getByRole("status", { name: "Investigation in progress" });
    expect(waiting.textContent).toMatch(/returns its trace with the answer/);
    expect(waiting.textContent).toMatch(/up to 4 rounds · 8 tool executions · 300 s per model call/);
    expect(screen.getByRole("button", { name: /Investigating/ })).toHaveProperty("disabled", true);

    await act(async () => finish({ ok: true, answer: { response: response(), conversation: CONVERSATION }, requestId: "r".repeat(32) }));
    const answer = screen.getByRole("article", { name: "Answer" });
    expect(within(answer).getByText("Moderate confidence")).toBeTruthy();
    expect(within(answer).getByText(/For a simulated exercise/)).toBeTruthy();
    expect(within(answer).getByText(/AEGIS-SYN-007-F999999/)).toBeTruthy(); // removed citations are shown
    expect(within(answer).getByText(`request ${"r".repeat(32)}`)).toBeTruthy();
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    expect(within(inspector).getByText("Inspector · question 1")).toBeTruthy();
    expect(within(inspector).getByText(/model said HIGH/)).toBeTruthy();
  });

  it("keeps disputed claims visible without treating them as verified findings", async () => {
    const data = response();
    const incident = data.findings[0]?.evidence[0];
    if (!incident) throw new Error("Missing incident fixture");
    const disputed = response({
      findings: [],
      claims: [{
        review_required: true,
          components: [{ statement: data.summary, status: "CONTRADICTED", explanation: "Stored level differs.", evidence_ids: [incident.evidence_id] }],
          claim_id: "first", mission_id: data.mission_id, statement: data.summary, claimed_time: null,
        claimed_severity: "HIGH", sources: [incident], incident_ids: [incident.evidence_id],
        supporting_ids: [], contradicting_ids: [incident.evidence_id], status: "CONTRADICTED",
        explanation: "Proposed severity conflicts with a stored level.",
      }],
    });
    askAnalyst.mockResolvedValue({ ok: true, answer: { response: disputed, conversation: CONVERSATION }, requestId: null });
    desk();
    fireEvent.change(question(), { target: { value: data.question } });
    fireEvent.click(screen.getByRole("button", { name: /Investigate/ }));
    const section = await screen.findByRole("region", { name: "Claim verification" });
    expect(within(section).getByText("Contradicted")).toBeTruthy();
      expect(section.textContent).toContain("Human review required");
      expect(section.textContent).toContain("Stored level differs.");
    expect(section.textContent).toContain(incident.evidence_id);
    expect(screen.queryByRole("region", { name: "Findings" })).toBeNull();
  });

  it("sends a follow-up with the conversation the API returned", async () => {
    askAnalyst.mockResolvedValue({ ok: true, answer: { response: response(), conversation: CONVERSATION }, requestId: null });
    desk();
    fireEvent.change(question(), { target: { value: "What happened?" } });
    fireEvent.click(screen.getByRole("button", { name: /Investigate/ }));
    await screen.findByRole("article", { name: "Answer" });
    fireEvent.change(screen.getByLabelText("Follow-up question", { exact: true }), { target: { value: "And then?" } });
    fireEvent.click(screen.getByRole("button", { name: /Ask follow-up/ }));
    expect(askAnalyst).toHaveBeenLastCalledWith({ missionId: "AEGIS-SYN-007", question: "And then?", conversation: CONVERSATION });
  });

  it("opens a cited record's stored fact, linking to it in a new tab", async () => {
    askAnalyst.mockResolvedValue({ ok: true, answer: { response: response(), conversation: CONVERSATION }, requestId: null });
    desk();
    fireEvent.change(question(), { target: { value: "What happened?" } });
    fireEvent.click(screen.getByRole("button", { name: /Investigate/ }));
    const answer = await screen.findByRole("article", { name: "Answer" });
    fireEvent.click(within(answer).getByRole("button", { name: "Open cited evidence AEGIS-SYN-007-I001" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText("CRITICAL · Person at Gate A")).toBeTruthy();
    const link = within(dialog).getByRole("link", { name: /Open the stored record/ });
    expect(link.getAttribute("href")).toBe("/incidents/AEGIS-SYN-007-I001");
    expect(link.getAttribute("target")).toBe("_blank");
  });

  it("shows the trace exactly as returned", async () => {
    askAnalyst.mockResolvedValue({ ok: true, answer: { response: response(), conversation: CONVERSATION }, requestId: null });
    desk();
    fireEvent.change(question(), { target: { value: "What happened?" } });
    fireEvent.click(screen.getByRole("button", { name: /Investigate/ }));
    await screen.findByRole("article", { name: "Answer" });
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    fireEvent.mouseDown(within(inspector).getByRole("tab", { name: /Trace/ }));
    fireEvent.click(within(inspector).getByRole("tab", { name: /Trace/ }));
    await waitFor(() => expect(within(inspector).getByText("Search incidents")).toBeTruthy());
    expect(within(inspector).getByText("query=gate")).toBeTruthy();
    expect(within(inspector).getByText("Final answer")).toBeTruthy();
  });

  it("offers to write an interrupted investigation's answer from the evidence kept", async () => {
    askAnalyst.mockResolvedValue({
      ok: false,
      failure: {
        kind: "unavailable",
        status: 503,
        code: "LLM_UNAVAILABLE",
        message: "No model answered.",
        requestId: "q".repeat(32),
        retryAfterSeconds: 30,
        investigationId: ID,
        resumable: true,
        partial: response({ status: "INTERRUPTED", answer: "", summary: "", findings: [], resumable: true }),
      },
    });
    resumeInvestigation.mockResolvedValue({ ok: true, answer: { response: response(), conversation: CONVERSATION }, requestId: null });
    desk();
    fireEvent.change(question(), { target: { value: "What happened?" } });
    fireEvent.click(screen.getByRole("button", { name: /Investigate/ }));
    const failure = await screen.findByRole("alert", { name: "Investigation failed" });
    expect(within(failure).getByText(/retry after 30 s/)).toBeTruthy();
    expect(within(failure).getByText(/1 tool execution\(s\), 1/)).toBeTruthy();
    fireEvent.click(within(failure).getByRole("button", { name: /Write the answer from the evidence kept/ }));
    expect(resumeInvestigation).toHaveBeenCalledWith({ missionId: "AEGIS-SYN-007", investigationId: ID });
    expect(await screen.findByRole("article", { name: "Answer" })).toBeTruthy();
  });

  it("never labels AEGIS's own text as model output when no valid answer was written", async () => {
    askAnalyst.mockResolvedValue({
      ok: true,
      answer: {
        response: response({
          status: "NO_VALID_ANSWER",
          summary: "No valid answer from the model.",
          answer: "The language model did not return a valid structured answer, so no interpretation is shown.",
          findings: [],
          evidence_ids: [],
          confidence: 0,
          confidence_label: "NONE",
        }),
        conversation: CONVERSATION,
      },
      requestId: null,
    });
    desk();
    fireEvent.change(question(), { target: { value: "What happened?" } });
    fireEvent.click(screen.getByRole("button", { name: /Investigate/ }));
    const answer = await screen.findByRole("article", { name: "Answer" });
    expect(within(answer).getByText("AEGIS notice")).toBeTruthy();
    expect(within(answer).queryByText("Model output")).toBeNull();
    expect(within(answer).getByText("No interpretation was written")).toBeTruthy();
    expect(within(answer).getByText(/1 tool execution\(s\) over 1 round\(s\), 1 stored record/)).toBeTruthy();
  });

  it("shows the answer being written while a kept investigation resumes, and keeps its evidence if that fails", async () => {
    askAnalyst.mockResolvedValue({
      ok: true,
      answer: {
        response: response({
          status: "NO_VALID_ANSWER",
          summary: "No valid answer from the model.",
          answer: "No interpretation is shown.",
          findings: [],
          evidence_ids: [],
          confidence: 0,
          confidence_label: "NONE",
          resumable: true,
        }),
        conversation: CONVERSATION,
      },
      requestId: null,
    });
    let finish: (r: AnalystResult) => void = () => {};
    resumeInvestigation.mockReturnValue(new Promise((resolve) => (finish = resolve)));
    desk();
    fireEvent.change(question(), { target: { value: "What happened?" } });
    fireEvent.click(screen.getByRole("button", { name: /Investigate/ }));
    const answer = await screen.findByRole("article", { name: "Answer" });
    fireEvent.click(within(answer).getByRole("button", { name: /Write the answer from this evidence/ }));
    const writing = screen.getByRole("status", { name: "Answer being written" });
    expect(within(writing).getByText(/No tool runs again/)).toBeTruthy();
    await act(async () =>
      finish({
        ok: false,
        failure: {
          kind: "not_found",
          status: 404,
          code: "NOT_FOUND",
          message: "No interrupted investigation is kept.",
          requestId: null,
          retryAfterSeconds: null,
          investigationId: null,
          resumable: false,
          partial: null,
        },
      }),
    );
    expect(screen.queryByRole("status", { name: "Answer being written" })).toBeNull();
    expect(screen.getByRole("article", { name: "Answer" })).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toMatch(/The answer was not written: No interrupted investigation is kept\. The evidence above is unchanged\./);
  });

  it("stops waiting without showing a late answer", async () => {
    using info = vi.spyOn(console, "info").mockImplementation(() => {});
    let finish: (r: AnalystResult) => void = () => {};
    askAnalyst.mockReturnValue(new Promise((resolve) => (finish = resolve)));
    desk();
    fireEvent.change(question(), { target: { value: "What happened?" } });
    fireEvent.click(screen.getByRole("button", { name: /Investigate/ }));
    fireEvent.click(screen.getByRole("button", { name: "Stop waiting" }));
    expect(screen.getByText(/You stopped waiting/)).toBeTruthy();
    const requestId = "a".repeat(32);
    await act(async () => finish({ ok: true, answer: { response: response(), conversation: CONVERSATION }, requestId }));
    const turnId = info.mock.calls.find(([, data]) => data?.event === "client_wait_cancelled")?.[1].turnId;
    expect(turnId).toMatch(/^turn-/);
    expect(info).toHaveBeenCalledWith("analyst lifecycle", { event: "late_response_ignored", turnId, requestId });
    expect(screen.queryByRole("article", { name: "Answer" })).toBeNull();
  });

  it("cannot ask without an operator key, and says why", () => {
    desk({ ...READY, canAsk: false, probed: false, reason: "This frontend holds no operator key." });
    expect(screen.getByText("Questions cannot be sent from this desk")).toBeTruthy();
    expect(question().disabled).toBe(true);
    expect(screen.getByRole("button", { name: /Investigate/ })).toHaveProperty("disabled", true);
    expect(askAnalyst).not.toHaveBeenCalled();
  });

  it("opens a saved result and uses its trusted turns for a follow-up", async () => {
    saved.mockResolvedValue([{ investigation_id: ID, question: "Saved question", status: "COMPLETE",
      saved_at: 1000, expires_at: 2800 }]);
    reopen.mockResolvedValue({ stored: true, response: response(), conversation: CONVERSATION });
    desk();
    fireEvent.click(screen.getByRole("button", { name: /History/ }));
    fireEvent.click(screen.getByRole("button", { name: "Load saved investigations" }));
    fireEvent.click(await screen.findByRole("button", { name: /Saved question/ }));
    expect(await screen.findByRole("article", { name: "Answer" })).toBeTruthy();
    expect(reopen).toHaveBeenCalledWith({ missionId: MISSION.id, investigationId: ID });
    askAnalyst.mockResolvedValue({ ok: true, answer: { response: response(), conversation: CONVERSATION,
      stored: false }, requestId: null });
    fireEvent.change(screen.getByLabelText("Follow-up question"), { target: { value: "Follow up" } });
    fireEvent.click(screen.getByRole("button", { name: /Ask follow-up/ }));
    expect(await screen.findByText(/This answer was not saved/)).toBeTruthy();
    expect(askAnalyst).toHaveBeenCalledWith(expect.objectContaining({ conversation: CONVERSATION }));
  });

  it("keeps this tab's investigations in history", async () => {
    askAnalyst.mockResolvedValue({ ok: true, answer: { response: response(), conversation: CONVERSATION }, requestId: null });
    desk();
    fireEvent.change(question(), { target: { value: "What happened?" } });
    fireEvent.click(screen.getByRole("button", { name: /Investigate/ }));
    await screen.findByRole("article", { name: "Answer" });
    fireEvent.click(screen.getByRole("button", { name: "New investigation" }));
    expect(screen.getByText("Ready to investigate")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /History/ }));
    const dialog = screen.getByRole("dialog", { name: "Investigation history" });
    fireEvent.click(within(dialog).getByRole("button", { name: /What happened\?/ }));
    expect(await screen.findByRole("article", { name: "Answer" })).toBeTruthy();
  });
});
