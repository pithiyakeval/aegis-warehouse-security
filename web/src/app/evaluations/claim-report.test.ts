import { expect, it } from "vitest";
import { claimReport } from "./claim-report";

const empty = {
  benchmark: "claims-v1", prompt: "analyst-v1", verifier: "m3+m4-" + "a".repeat(64),
  gate: "BLOCKED", improvement_allowed: false, reviewers: 0, paired: 0,
  counts: { "held-out": 16, adversarial: 8 }, metrics: null,
};

it("reads only aggregate fields", () => {
  expect(claimReport.parse({ ...empty, rows: [], rationale: "private" })).toEqual(empty);
});
it("rejects unsupported quality claims", () => {
  for (const change of [{ gate: "PASSED" }, { improvement_allowed: true }, { metrics: {} }]) {
    expect(claimReport.safeParse({ ...empty, ...change }).success).toBe(false);
  }
});
