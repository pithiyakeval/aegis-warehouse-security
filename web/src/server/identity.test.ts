import { createHash, randomBytes } from "node:crypto";
import { NextRequest } from "next/server";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { authenticate } from "./identity";
import { proxy } from "@/proxy";
import { askAnalyst, resumeInvestigation, openInvestigation, savedInvestigations } from "@/app/analyst/actions";
import { evaluate, registerCase } from "@/app/evaluations/actions";
import { investigationJob, outstandingJobs } from "@/app/analyst/jobs";
import { simulate } from "@/app/simulation/actions";

const state = vi.hoisted(() => ({ headers: new Headers(), send: vi.fn(), read: vi.fn(), save: vi.fn() }));
vi.mock("next/headers", () => ({ headers: async () => state.headers }));
vi.mock("@/server/api/long-fetch", () => ({ longFetch: state.send }));
vi.mock("@/app/evaluations/store", () => ({ read: state.read, save: state.save }));

const users = ["alice", "bob", "reader"].map(subject => ({ subject, secret: randomBytes(32).toString("base64url") }));
const records = users.map(({ subject, secret }) => ({
  subject, sha256: createHash("sha256").update(secret).digest("hex"),
  role: subject === "reader" ? "reader" : "operator",
  owns: subject === "alice" ? ["A"] : subject === "bob" ? ["B"] : [],
  reads: subject === "reader" ? ["A"] : [], operates: [],
}));

function login(name: string) {
  const secret = users.find(u => u.subject === name)?.secret;
  state.headers.set("authorization", "Basic " + Buffer.from(name + ":" + secret).toString("base64"));
}

function page(path: string, method = "GET") {
  return proxy(new NextRequest("https://example.test" + path, { headers: state.headers, method }));
}

const question = { missionId: "A", question: "What happened?", conversation: null };
beforeEach(() => {
  state.headers = new Headers({ host: "example.test" });
  vi.stubEnv("AEGIS_IDENTITIES", JSON.stringify(records));
  vi.stubEnv("AEGIS_API_BASE_URL", "https://api.example.test");
  vi.stubEnv("AEGIS_API_OPERATOR_KEY", "operator-fixture-only");
  vi.stubEnv("AEGIS_API_READ_KEY", "read-fixture-only");
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.clearAllMocks();
});

it("requires a valid individual credential and fails closed on directory errors", async () => {
  const http = new NextRequest("http://example.test/missions", { headers: state.headers });
  expect(proxy(http).status).toBe(403);
  expect(page("/command").status).toBe(401);
  expect(await askAnalyst(question)).toMatchObject({ ok: false, failure: { status: 401 } });
  state.headers.set("authorization", "Basic malformed");
  expect(page("/missions").status).toBe(401);
  login("alice");
  expect(page("/missions/A").status).toBe(200);
  expect(page("/missions/B").status).toBe(403);
  expect(page("/analyst?mission=B").status).toBe(403);
  vi.stubEnv("AEGIS_IDENTITIES", JSON.stringify([...records, records[0]]));
  expect(authenticate(state.headers.get("authorization"))).toBeNull();
  vi.stubEnv("AEGIS_IDENTITIES", "");
  expect(page("/command").status).toBe(401);
  expect(state.send).not.toHaveBeenCalled();
});

it("authorizes server actions even when called directly", async () => {
  for (const name of ["reader", "bob"]) {
    login(name);
    expect(await askAnalyst(question)).toMatchObject({ ok: false, failure: { status: 403 } });
    expect(await savedInvestigations("A")).toBeNull();
    expect(await outstandingJobs("A")).toBeNull();
    for (const action of ["status", "cancel"]) {
      expect(await investigationJob({ action, missionId: "A", investigationId: "a".repeat(32) }))
        .toMatchObject({ ok: false, status: 403 });
    }
    expect(await investigationJob({ action: "submit", missionId: "A", question: "Q",
      conversation: null, requestKey: "3401320a-2424-4337-aa05-e84297da2392" }))
      .toMatchObject({ ok: false, status: 403 });
    expect(await openInvestigation({ missionId: "A", investigationId: "a".repeat(32) })).toBeNull();
    expect(await resumeInvestigation({ missionId: "A", investigationId: "a".repeat(32) }))
      .toMatchObject({ ok: false, failure: { status: 403 } });
    await expect(registerCase({ missionId: "A", dataset: "test", question: "Q", expected: "E", ids: "", tools: "" }))
      .rejects.toThrow("Access denied");
  }
  login("reader");
  for (const path of ["/analyst", "/evaluations", "/simulation"]) expect(page(path).status).toBe(403);
  expect(page("/missions/A").status).toBe(200);
  await expect(evaluate("3401320a-2424-4337-aa05-e84297da2392")).rejects.toThrow("Access denied");
  await expect(simulate({})).rejects.toThrow("Access denied");
  expect(state.read).not.toHaveBeenCalled();
  expect(state.save).not.toHaveBeenCalled();
  expect(state.send).not.toHaveBeenCalled();
});

it("rejects cross-origin actions and forwards authenticated identity only to the server", async () => {
  login("alice");
  state.headers.set("origin", "https://other.test");
  expect(page("/analyst", "POST").status).toBe(403);
  state.headers.set("origin", "https://example.test");
  expect(page("/analyst", "POST").status).toBe(200);
  state.headers.set("x-aegis-identity", "forged");
  state.send.mockResolvedValue(new Response("", { status: 403 }));
  const result = await askAnalyst(question);
  expect(state.send.mock.calls[0]?.[1].headers["X-Aegis-Identity"]).toBe(state.headers.get("authorization"));
  expect(JSON.stringify(result)).not.toContain(state.headers.get("authorization"));
  expect(JSON.stringify(result)).not.toContain("operator-fixture-only");
});
