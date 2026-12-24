import { authorization } from "@/test/identity";
vi.mock("next/headers", () => ({ headers: async () => new Headers({ authorization }) }));
import http from "node:http";
import type { AddressInfo } from "node:net";

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { z } from "zod";

const READ = "read-key-0123456789abcdef0123456789abcdef";
const OPERATOR = "operator-key-0123456789abcdef0123456789";

const longFetch = vi.fn();
vi.mock("@/server/api/long-fetch", () => ({ longFetch: (...args: unknown[]) => longFetch(...args) }));

function respond(status: number, body: unknown, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", "x-request-id": "req-9", ...headers },
  });
}

async function load() {
  vi.resetModules();
  return import("@/server/api/client");
}

beforeEach(() => {
  vi.stubEnv("AEGIS_API_BASE_URL", "http://127.0.0.1:8765");
  vi.stubEnv("AEGIS_API_READ_KEY", READ);
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  longFetch.mockReset();
});

describe("the operator key", () => {
  it("is sent only to the analyst's three routes", async () => {
    vi.stubEnv("AEGIS_API_OPERATOR_KEY", OPERATOR);
    const { analystCall, isOperatorRoute } = await load();
    expect(isOperatorRoute("/analyst/status")).toBe(true);
    expect(isOperatorRoute("/missions/M-1/analyst/questions")).toBe(true);
    expect(isOperatorRoute(`/missions/M-1/analyst/investigations/${"a".repeat(32)}/resume`)).toBe(true);
    expect(isOperatorRoute("/missions/M-1/analysis")).toBe(false);
    expect(isOperatorRoute("/missions")).toBe(false);
    await expect(analystCall("POST", "/missions/M-1/analysis", z.unknown())).rejects.toThrow(/only for the AI analyst/);
    expect(longFetch).not.toHaveBeenCalled();
  });

  it("is absent by default: the analyst answers unconfigured and nothing is sent", async () => {
    const { analystCall, operatorKeyConfigured } = await load();
    expect(operatorKeyConfigured()).toBe(false);
    const result = await analystCall("GET", "/analyst/status", z.unknown());
    expect(result).toMatchObject({ ok: false, kind: "unconfigured" });
    if (!result.ok) expect(result.message).not.toMatch(/AEGIS_/);
    expect(longFetch).not.toHaveBeenCalled();
  });

  it("may not be the read key", async () => {
    vi.stubEnv("AEGIS_API_OPERATOR_KEY", READ);
    const { analystCall, operatorKeyConfigured } = await load();
    expect(operatorKeyConfigured()).toBe(false);
    expect(await analystCall("GET", "/analyst/status", z.unknown())).toMatchObject({ ok: false, kind: "unconfigured" });
  });

  it("posts the question with the operator key through the long-wait transport", async () => {
    vi.stubEnv("AEGIS_API_OPERATOR_KEY", OPERATOR);
    vi.stubEnv("AEGIS_ANALYST_TIMEOUT_MS", "600000");
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    longFetch.mockResolvedValue(respond(200, { answer: "yes" }));
    const { analystCall, analystWaitLimitMs } = await load();
    const result = await analystCall("POST", "/missions/M-1/analyst/questions", z.object({ answer: z.string() }), { question: "Q" });
    expect(result).toEqual({ ok: true, data: { answer: "yes" }, requestId: "req-9" });
    expect(fetchMock).not.toHaveBeenCalled();
    const [url, init] = longFetch.mock.calls[0] as [URL, { method: string; headers: Record<string, string>; body: string; timeoutMs: number }];
    expect(url.toString()).toBe("http://127.0.0.1:8765/api/v1/missions/M-1/analyst/questions");
    expect(init.method).toBe("POST");
    expect(init.headers.Authorization).toBe(`Bearer ${OPERATOR}`);
    expect(init.headers["Content-Type"]).toBe("application/json");
    expect(JSON.parse(init.body)).toEqual({ question: "Q" });
    expect(init.timeoutMs).toBe(600000);
    expect(analystWaitLimitMs()).toBe(600000);
  });

  it("reports a timed-out investigation with this frontend's own limit", async () => {
    vi.stubEnv("AEGIS_API_OPERATOR_KEY", OPERATOR);
    vi.stubEnv("AEGIS_ANALYST_TIMEOUT_MS", "60000");
    longFetch.mockRejectedValue(new DOMException("late", "TimeoutError"));
    const { analystCall } = await load();
    const result = await analystCall("POST", "/missions/M-1/analyst/questions", z.unknown(), {});
    expect(result).toMatchObject({ ok: false, kind: "unreachable", message: "The AEGIS API did not answer within 60 s." });
  });

  it("leaves every read on the read key", async () => {
    vi.stubEnv("AEGIS_API_OPERATOR_KEY", OPERATOR);
    const fetchMock = vi.fn().mockResolvedValue(respond(200, {}));
    vi.stubGlobal("fetch", fetchMock);
    const { apiGet } = await load();
    await apiGet("/missions", z.unknown());
    const [, init] = fetchMock.mock.calls[0] as [URL, RequestInit];
    expect((init.headers as Record<string, string>).Authorization).toBe(`Bearer ${READ}`);
  });
});

describe("the analyst actions", () => {
  async function actions() {
    vi.resetModules();
    return import("@/app/analyst/actions");
  }

  it("refuse malformed input without calling the API", async () => {
    vi.stubEnv("AEGIS_API_OPERATOR_KEY", OPERATOR);
    const { askAnalyst, resumeInvestigation } = await actions();
    for (const input of [
      null,
      { missionId: "../x", question: "Q", conversation: null },
      { missionId: "M-1", question: "   ", conversation: null },
      { missionId: "M-1", question: "a".repeat(1001), conversation: null },
      { missionId: "M-1", question: "Q", conversation: null, extra: 1 },
    ]) {
      expect(await askAnalyst(input)).toMatchObject({ ok: false, failure: { kind: "invalid_request" } });
    }
    expect(await resumeInvestigation({ missionId: "M-1", investigationId: "not-hex" })).toMatchObject({ ok: false });
    expect(longFetch).not.toHaveBeenCalled();
  });

  it("keep a follow-up on its conversation's mission", async () => {
    vi.stubEnv("AEGIS_API_OPERATOR_KEY", OPERATOR);
    const { askAnalyst } = await actions();
    const result = await askAnalyst({
      missionId: "M-1",
      question: "Q",
      conversation: { mission_id: "M-2", conversation_id: "c1", turns: [] },
    });
    expect(result).toMatchObject({ ok: false, failure: { message: /stay on the mission/ } });
    expect(longFetch).not.toHaveBeenCalled();
  });

  it("pass on an interrupted investigation's kept work and resumability", async () => {
    vi.stubEnv("AEGIS_API_OPERATOR_KEY", OPERATOR);
    const id = "b".repeat(32);
    longFetch.mockResolvedValue(
      respond(
        503,
        {
          error: {
            code: "LLM_UNAVAILABLE",
            message: "No model answered.",
            details: { investigation_id: id, resumable: true, partial_response: null },
          },
        },
        { "retry-after": "30" },
      ),
    );
    const { askAnalyst } = await actions();
    const result = await askAnalyst({ missionId: "M-1", question: "Q", conversation: null });
    expect(result).toEqual({
      ok: false,
      failure: {
        kind: "unavailable",
        status: 503,
        code: "LLM_UNAVAILABLE",
        message: "No model answered.",
        requestId: "req-9",
        retryAfterSeconds: 30,
        investigationId: id,
        resumable: true,
        partial: null,
      },
    });
  });

  it("name a missing configuration in general terms only", async () => {
    const { askAnalyst } = await actions();
    const result = await askAnalyst({ missionId: "M-1", question: "Q", conversation: null });
    expect(result).toMatchObject({ ok: false, failure: { kind: "unconfigured", message: "This frontend's server is not configured for the AI analyst." } });
  });
});

describe("the long-wait transport", () => {
  it("waits for a slow answer and enforces its own timeout", async () => {
    const { longFetch: real } = await vi.importActual<typeof import("@/server/api/long-fetch")>("@/server/api/long-fetch");
    const server = http.createServer((req, res) => {
      let body = "";
      req.on("data", (c) => (body += c));
      req.on("end", () => {
        const delay = req.url === "/slow" ? 400 : 10;
        setTimeout(() => {
          res.writeHead(201, { "content-type": "application/json", "x-request-id": "r1" });
          res.end(JSON.stringify({ method: req.method, body, auth: req.headers.authorization }));
        }, delay);
      });
    });
    await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
    const port = (server.address() as AddressInfo).port;
    try {
      const ok = await real(new URL(`http://127.0.0.1:${port}/fast`), {
        method: "POST",
        headers: { Authorization: "Bearer k" },
        body: '{"a":1}',
        timeoutMs: 2000,
      });
      expect(ok.status).toBe(201);
      expect(ok.headers.get("x-request-id")).toBe("r1");
      expect(await ok.json()).toEqual({ method: "POST", body: '{"a":1}', auth: "Bearer k" });
      await expect(real(new URL(`http://127.0.0.1:${port}/slow`), { method: "GET", headers: {}, timeoutMs: 100 })).rejects.toMatchObject({
        name: "TimeoutError",
      });
    } finally {
      server.closeAllConnections();
      await new Promise((resolve) => server.close(resolve));
    }
  });
});
