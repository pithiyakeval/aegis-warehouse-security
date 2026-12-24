import type { AgentResponse } from "@/server/api/schemas";

export type Case = {
  id: string; dataset: string; missionId: string; question: string;
  expected: string; tools: string; ids: string;
};
export type Run = {
  id: string; test: Case; version: 1 | 2; started: string;
  elapsed: number | null; requestId: string | null;
  response: AgentResponse | null; error: string | null;
  result: ReturnType<typeof score> | null;
};

const unique = (items: string[]) => [...new Set(items)];
const list = (value: string) => unique(value.split(",").map(s => s.trim()).filter(Boolean));
const ratio = (n: number, total: number) => total ? n / total : null;

export function score(test: Case, r: AgentResponse) {
  const facts = new Set(r.retrieved_evidence.map(e => e.evidence_id));
  const removed = new Set(r.removed_citations);
  const validated = new Set(r.evidence_ids);
  const structured = new Set(r.findings.flatMap(f => f.evidence_ids));
  const supported = (id: string) =>
    facts.has(id) && validated.has(id) && structured.has(id) && !removed.has(id);
  const cited = unique([...r.evidence_ids, ...r.findings.flatMap(f => f.evidence_ids)]);
  const asserted = unique([...cited, ...removed]);
  const valid = cited.filter(supported);
  const grounded = r.findings.filter(f => f.evidence_ids.length && f.evidence_ids.every(supported));
  const expected = list(test.tools);
  const actual = unique(r.tool_trace.filter(t => t.ok).map(t => t.tool));
  const union = unique([...expected, ...actual]);
  const match = Number(r.answer.toLowerCase().includes(test.expected.toLowerCase()));
  const reasons = [
    ...(!facts.size ? ["No evidence retrieved"] : []),
    ...(!match ? ["Expected text missing"] : []),
    ...list(test.ids).filter(id => !valid.includes(id)).map(id => "Missing citation · "+id),
    ...asserted.filter(id => !supported(id)).map(id => "Unsupported citation · "+id),
    ...r.findings.flatMap((f,i) => grounded.includes(f) ? [] : ["Ungrounded finding · "+(i+1)]),
    ...r.tool_trace.filter(t => !t.ok).map(t => "Tool failure · "+t.tool),
    ...expected.filter(t => !actual.includes(t)).map(t => "Missing tool · "+t),
    ...actual.filter(t => expected.length && !expected.includes(t)).map(t => "Unexpected tool · "+t),
  ];
  const p = r.model_confidence;
  return { reasons, match, citations: ratio(valid.length, asserted.length),
    grounding: ratio(grounded.length, r.findings.length),
    tools: expected.length ? ratio(expected.filter(t => actual.includes(t)).length, union.length) : null,
    brier: p !== null && p >= 0 && p <= 1 ? (p-match)**2 : null };
}

export function state(run: Run) {
  if (run.elapsed === null) return "Unfinished";
  if (!run.result) return "Error";
  return run.result.reasons.length ? "Failed" : "Passed";
}

export function regression(previous: Run, current: Run) {
  return previous.test.id === current.test.id && previous.version === current.version &&
    previous.started < current.started && state(previous) === "Passed" &&
    ["Failed","Error"].includes(state(current));
}
