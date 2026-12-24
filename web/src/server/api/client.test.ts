import { authorization } from "@/test/identity";
vi.mock("next/headers", () => ({ headers: async () => new Headers({ authorization }) }));
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { z } from "zod";

const KEY = "read-key-0123456789abcdef0123456789abcdef";

async function loadClient() {
  vi.resetModules(); // serverEnv() caches per module instance
  return import("@/server/api/client");
}

function respond(status: number, body: unknown, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", "x-request-id": "req-1", ...headers },
  });
}

describe("API client", () => {
  beforeEach(() => {
    vi.stubEnv("AEGIS_API_BASE_URL", "http://127.0.0.1:8765/");
    vi.stubEnv("AEGIS_API_READ_KEY", KEY);
  });
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  it("calls the API from the server with the read key and validates the response", async () => {
    const fetchMock = vi.fn().mockResolvedValue(respond(200, { status: "ok", extra: true }));
    vi.stubGlobal("fetch", fetchMock);
    const { apiGet, apiPath } = await loadClient();

    const result = await apiGet(apiPath`/incidents/${"A/B?c"}`, z.object({ status: z.string() }), { query: { page: 2, empty: "" } });

    // fields the contract does not name are dropped rather than passed through
    expect(result).toEqual({ ok: true, data: { status: "ok" }, requestId: "req-1" });
    const [url, init] = fetchMock.mock.calls[0] as [URL, RequestInit];
    expect(url.toString()).toBe("http://127.0.0.1:8765/api/v1/incidents/A%2FB%3Fc?page=2");
    expect((init.headers as Record<string, string>).Authorization).toBe(`Bearer ${KEY}`);
    expect(init.method).toBe("GET");
  });

  it("sends no credentials to public endpoints", async () => {
    const fetchMock = vi.fn().mockResolvedValue(respond(200, { status: "ok" }));
    vi.stubGlobal("fetch", fetchMock);
    const { apiGet } = await loadClient();
    await apiGet("/health", z.object({ status: z.string() }), { authenticated: false });
    const [, init] = fetchMock.mock.calls[0] as [URL, RequestInit];
    expect((init.headers as Record<string, string>).Authorization).toBeUndefined();
  });

  it.each([
    [401, "unauthorized", "UNAUTHORIZED"],
    [403, "forbidden", "FORBIDDEN"],
    [404, "not_found", "INCIDENT_NOT_FOUND"],
    [422, "invalid_request", "VALIDATION_ERROR"],
    [503, "unavailable", "DATABASE_UNAVAILABLE"],
    [500, "server_error", "INTERNAL_ERROR"],
  ])("maps HTTP %i to %s with the API's code and request ID", async (status, kind, code) => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(respond(status, { error: { code, message: "no" } })));
    const { apiGet } = await loadClient();
    const result = await apiGet("/x", z.unknown());
    expect(result).toMatchObject({ ok: false, kind, status, code, message: "no", requestId: "req-1" });
  });

  it("reports Retry-After on rate limiting", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(respond(429, { error: { code: "RATE_LIMITED", message: "slow" } }, { "retry-after": "7" })),
    );
    const { apiGet } = await loadClient();
    expect(await apiGet("/x", z.unknown())).toMatchObject({ kind: "rate_limited", retryAfterSeconds: 7 });
  });

  it("rejects a response that breaks the contract instead of guessing", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(respond(200, { status: 42 })));
    const { apiGet } = await loadClient();
    const result = await apiGet("/x", z.object({ status: z.string() }));
    expect(result).toMatchObject({ ok: false, kind: "contract" });
    if (!result.ok) expect(result.message).toContain("status");
  });

  it("reports an unreachable API without exposing the address or the key", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("fetch failed: connect ECONNREFUSED 127.0.0.1:8765")));
    const { apiGet } = await loadClient();
    const result = await apiGet("/x", z.unknown());
    expect(result).toMatchObject({ ok: false, kind: "unreachable" });
    expect(JSON.stringify(result)).not.toContain(KEY);
    expect(JSON.stringify(result)).not.toContain("127.0.0.1");
  });

  it("returns 'unconfigured', naming the variable but never a value", async () => {
    vi.stubEnv("AEGIS_API_READ_KEY", "short");
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    const { apiGet } = await loadClient();
    const result = await apiGet("/x", z.unknown());
    expect(result).toMatchObject({ ok: false, kind: "unconfigured" });
    if (!result.ok) {
      expect(result.message).toContain("AEGIS_API_READ_KEY");
      expect(result.message).not.toContain("short");
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe("server environment", () => {
  it("accepts http(s) URLs only and strips trailing slashes", async () => {
    const { parseServerEnv } = await import("@/server/env");
    expect(parseServerEnv({ AEGIS_API_BASE_URL: "https://api.example.test///", AEGIS_API_READ_KEY: KEY }).AEGIS_API_BASE_URL).toBe(
      "https://api.example.test",
    );
    expect(() => parseServerEnv({ AEGIS_API_BASE_URL: "file:///etc/passwd", AEGIS_API_READ_KEY: KEY })).toThrow(/AEGIS_API_BASE_URL/);
    expect(() => parseServerEnv({ AEGIS_API_BASE_URL: "http://x.test" })).toThrow(/AEGIS_API_READ_KEY/);
  });
});
