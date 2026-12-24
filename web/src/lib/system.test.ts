import { describe, expect, it } from "vitest";

import {
  type CheckView,
  checkTone,
  formatDuration,
  type FrontendFacts,
  operationalWarnings,
  PERMISSIONS,
  platformVerdict,
  type ProbeFacts,
  providerLadder,
  type StatusFacts,
} from "@/lib/system";

const NOW = "2026-12-16T10:00:00+00:00";

function check(over: Partial<CheckView> = {}): CheckView {
  return {
    key: "health",
    label: "Readiness",
    path: "/health",
    credential: "none",
    outcome: "ok",
    status: 200,
    durationMs: 42,
    requestId: "a".repeat(32),
    code: null,
    message: null,
    retryAfterSeconds: null,
    headers: { "x-content-type-options": "nosniff", "x-frame-options": "DENY", "content-security-policy": "default-src 'none'" },
    contractProblem: null,
    checkedAt: NOW,
    ...over,
  };
}

const FRONTEND: FrontendFacts = { configured: true, transport: "http", loopback: true, timeoutMs: 15000 };

function facts(over: { [K in keyof StatusFacts]?: Partial<StatusFacts[K]> } = {}): StatusFacts {
  return {
    api: { api_version: "1", app_version: "5.0.0", environment: "development", log_level: "INFO", ...over.api },
    database: { status: "available", backend: "sqlite", persistent: true, schema_version: 7, expected_schema_version: 7, ...over.database },
    access: {
      authentication: true,
      read_key_configured: true,
      caller_role: "reader",
      loopback_bound: true,
      cors_origins: 1,
      rate_limit_per_minute: 120,
      analyst_rate_limit_per_minute: 6,
      failed_auth_limit_per_minute: 20,
      rate_limit_scope: "per process",
      ...over.access,
    },
    analyst: {
      provider: "groq",
      model: "llama",
      enabled: true,
      routes_available: true,
      credential: "set",
      fallback: null,
      timeout_seconds: 60,
      status_requires: "the operator key",
      ...over.analyst,
    },
  };
}

describe("checks", () => {
  it("uses emerald only for a clean answer", () => {
    expect(checkTone(check())).toBe("ok");
    expect(checkTone(check({ contractProblem: "unexpected body" }))).toBe("attention");
    expect(checkTone(check({ outcome: "http_error", status: 503 }))).toBe("attention");
    expect(checkTone(check({ outcome: "http_error", status: 500 }))).toBe("danger");
    expect(checkTone(check({ outcome: "timeout", status: null }))).toBe("danger");
    expect(checkTone(check({ outcome: "skipped", status: null }))).toBe("neutral");
    expect(checkTone(check({ outcome: "unconfigured", status: null }))).toBe("offline");
  });

  it("formats measured times and says when there is none", () => {
    expect(formatDuration(null)).toBe("—");
    expect(formatDuration(87)).toBe("87 ms");
    expect(formatDuration(1234)).toBe("1.23 s");
    expect(formatDuration(15_000)).toBe("15.0 s");
  });
});

describe("platform verdict", () => {
  const live = check({ key: "live", path: "/health/live" });

  it("is ready only when readiness says ok", () => {
    expect(platformVerdict(FRONTEND, live, check(), true).verdict).toBe("ready");
    expect(platformVerdict(FRONTEND, live, check(), null).verdict).toBe("degraded");
  });

  it("reports a database outage as degraded, not down", () => {
    const v = platformVerdict(FRONTEND, live, check({ outcome: "http_error", status: 503 }), false);
    expect(v).toMatchObject({ verdict: "degraded", title: "Database unavailable" });
  });

  it("is down when nothing answered, naming a timeout", () => {
    const silent = { outcome: "timeout" as const, status: null, message: "No answer within 15 s." };
    const v = platformVerdict(FRONTEND, check({ ...silent, key: "live" }), check(silent), null);
    expect(v).toMatchObject({ verdict: "down", title: "The API did not answer in time", reason: "No answer within 15 s." });
  });

  it("does not check anything when the frontend is unconfigured", () => {
    const off = { ...FRONTEND, configured: false };
    expect(platformVerdict(off, live, check({ outcome: "unconfigured", status: null }), null).verdict).toBe("unconfigured");
  });
});

describe("provider ladder", () => {
  it("claims only configuration without a probe", () => {
    const steps = providerLadder(facts().analyst, null, "Needs the operator key.");
    expect(steps.map((s) => [s.key, s.state])).toEqual([
      ["configured", "yes"],
      ["reachable", "unchecked"],
      ["operational", "unchecked"],
    ]);
    expect(steps[1]?.reason).toBe("Needs the operator key.");
  });

  it("is not configured when the key is missing or the analyst is off", () => {
    expect(providerLadder(facts({ analyst: { credential: "not_set" } }).analyst, null, "")[0]).toMatchObject({
      state: "no",
      reason: "The groq API key is not set on the API.",
    });
    expect(providerLadder(facts({ analyst: { enabled: false, provider: "none" } }).analyst, null, "")[0]?.state).toBe("no");
  });

  it("reads reachable and operational from a probe", () => {
    const probe: ProbeFacts = {
      configured: true,
      reachable: true,
      model_available: false,
      supports_tools: null,
      ready: false,
      detail: "Model not found.",
      fallback: null,
    };
    const steps = providerLadder(facts().analyst, probe, "");
    expect(steps.map((s) => s.state)).toEqual(["yes", "yes", "no"]);
    expect(steps[2]?.reason).toBe("Model not found.");
  });
});

describe("operational warnings", () => {
  const base = { frontend: FRONTEND, live: check({ key: "live" }), health: check(), system: check({ key: "system" }) };

  it("raises nothing for a healthy, authenticated development API", () => {
    expect(operationalWarnings({ ...base, facts: facts() })).toEqual([]);
  });

  it("stops at an unconfigured frontend", () => {
    const w = operationalWarnings({ ...base, frontend: { ...FRONTEND, configured: false }, facts: null });
    expect(w.map((x) => x.title)).toEqual(["Frontend not configured"]);
  });

  it("derives each warning from an observed fact", () => {
    const w = operationalWarnings({
      frontend: { ...FRONTEND, loopback: false },
      live: check({ key: "live" }),
      health: check({ headers: {} }),
      system: check({ key: "system" }),
      facts: facts({
        database: { persistent: false, schema_version: 6 },
        access: { caller_role: "operator", authentication: false, loopback_bound: false },
        analyst: { fallback: { provider: "gemini", model: "g", credential: "not_set" } },
      }),
    }).map((x) => `${x.level}:${x.title}`);
    expect(w).toEqual([
      "danger:Unencrypted connection to a remote API",
      "attention:Security headers missing",
      "danger:Database schema differs from this build",
      "attention:In-memory database",
      "danger:This frontend's read key is an operator key",
      "danger:API without authentication",
      "attention:Fallback provider without a key",
    ]);
  });

  it("names an older API that has no system status", () => {
    const w = operationalWarnings({ ...base, system: check({ key: "system", outcome: "http_error", status: 404 }), facts: null });
    expect(w.map((x) => x.title)).toEqual(["System status not offered"]);
  });

  it("expects HSTS only from a production API over https", () => {
    const prod = facts({ api: { environment: "production" } });
    expect(operationalWarnings({ ...base, facts: prod })).toEqual([]);
    const titles = operationalWarnings({ ...base, frontend: { ...FRONTEND, transport: "https" }, facts: prod }).map((x) => x.title);
    expect(titles).toEqual(["HSTS not seen"]);
  });
});

describe("permissions", () => {
  it("never grants the read key a write or a probe", () => {
    for (const row of PERMISSIONS.filter((r) => /probe|ask|create|run|change/i.test(r.operation))) {
      expect(row.reader, row.operation).toBe(false);
    }
    expect(PERMISSIONS.find((r) => r.operation.startsWith("Change an incident review"))?.operator).toBe(false);
  });
});
