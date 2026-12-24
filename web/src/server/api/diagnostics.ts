import "server-only";

import { headers as requestHeaders } from "next/headers";
import { authenticate, currentUser } from "@/server/identity";
import { io } from "next/cache";
import { cache } from "react";
import { z } from "zod";

import { analystCall } from "@/server/api/client";
import { ConfigurationError, type ServerEnv, serverEnv } from "@/server/env";
import { AnalystStatus, ErrorResponse, Health, SystemStatus } from "@/server/api/schemas";

/**
 * System Operations: checks this frontend server runs against the AEGIS API on each visit, with
 * what each one actually observed (HTTP status, measured time, request ID, security headers). No
 * check is simulated and nothing is remembered beyond this process: the last successful readiness
 * check is kept in memory and is lost when the frontend server restarts.
 *
 * Never returned: the API base URL or host, the key, or any header carrying a credential.
 */

export type ProbeOutcome = "ok" | "http_error" | "timeout" | "unreachable" | "unconfigured" | "skipped";

export interface Probe<T = unknown> {
  /** A stable name for the check. */
  key: "live" | "health" | "system" | "analyst";
  label: string;
  method: "GET";
  path: string;
  /** Which credential the check sent: none (public), this frontend's read key, or its operator key (analyst only). */
  credential: "none" | "read key" | "operator key";
  outcome: ProbeOutcome;
  status: number | null;
  durationMs: number | null;
  requestId: string | null;
  /** The API's error code and message, when it answered with an error. */
  code: string | null;
  message: string | null;
  retryAfterSeconds: number | null;
  /** Security and cache headers seen on the response (names lower-cased; values are policies, not secrets). */
  headers: Record<string, string>;
  /** The parsed body, when it matched the contract; null otherwise. */
  data: T | null;
  /** Set when the body did not match the contract this frontend expects. */
  contractProblem: string | null;
  checkedAt: string;
  /** Why a check was not run (outcome `skipped`). */
  skippedBecause?: string;
}

const OBSERVED_HEADERS = [
  "x-content-type-options",
  "x-frame-options",
  "referrer-policy",
  "cross-origin-resource-policy",
  "permissions-policy",
  "content-security-policy",
  "strict-transport-security",
  "cache-control",
] as const;

export { OBSERVED_HEADERS };

async function probe<S extends z.ZodType>(
  env: ServerEnv,
  spec: Pick<Probe, "key" | "label" | "path" | "credential">,
  schema: S,
): Promise<Probe<z.infer<S>>> {
  const base = {
    ...spec,
    method: "GET" as const,
    status: null,
    durationMs: null,
    requestId: null,
    code: null,
    message: null,
    retryAfterSeconds: null,
    headers: {},
    data: null,
    contractProblem: null,
  };
  const identity = spec.credential === "read key" ? (await requestHeaders()).get("authorization") : null;
  if (spec.credential === "read key" && !authenticate(identity)) return skipped(spec, "Authentication required.");
  const url = new URL(`/api/v1${spec.path}`, `${env.AEGIS_API_BASE_URL}/`);
  const started = performance.now();
  let response: Response;
  try {
    response = await fetch(url, {
      method: "GET",
      headers: {
        Accept: "application/json",
        ...(identity ? { "X-Aegis-Identity": identity } : {}),
        ...(spec.credential === "read key" ? { Authorization: `Bearer ${env.AEGIS_API_READ_KEY}` } : {}),
      },
      signal: AbortSignal.timeout(env.AEGIS_API_TIMEOUT_MS),
      cache: "no-store",
      redirect: "error",
    });
  } catch (error) {
    const timedOut = error instanceof DOMException && error.name === "TimeoutError";
    return {
      ...base,
      outcome: timedOut ? "timeout" : "unreachable",
      durationMs: Math.round(performance.now() - started),
      message: timedOut
        ? `No answer within ${Math.round(env.AEGIS_API_TIMEOUT_MS / 1000)} s (this frontend's timeout).`
        : "The connection failed before the API answered.",
      checkedAt: new Date().toISOString(),
    };
  }
  let body: unknown;
  try {
    body = await response.json();
  } catch {
    body = undefined;
  }
  const durationMs = Math.round(performance.now() - started);
  const headers: Record<string, string> = {};
  for (const name of OBSERVED_HEADERS) {
    const value = response.headers.get(name);
    if (value) headers[name] = value;
  }
  const retryAfter = Number(response.headers.get("retry-after"));
  const common = {
    ...base,
    status: response.status,
    durationMs,
    requestId: response.headers.get("x-request-id"),
    retryAfterSeconds: Number.isFinite(retryAfter) && retryAfter > 0 ? retryAfter : null,
    headers,
    checkedAt: new Date().toISOString(),
  };
  // A 503 readiness answer still carries the health body: parse it whatever the status.
  const parsed = schema.safeParse(body);
  const data = parsed.success ? (parsed.data as z.infer<S>) : null;
  if (!response.ok) {
    const error = ErrorResponse.safeParse(body);
    return {
      ...common,
      outcome: "http_error",
      data,
      code: error.success ? error.data.error.code : null,
      message: error.success ? error.data.error.message : `HTTP ${response.status}`,
    };
  }
  if (!parsed.success) {
    const fields = parsed.error.issues
      .slice(0, 3)
      .map((issue) => issue.path.join(".") || "(root)")
      .join(", ");
    return { ...common, outcome: "http_error", contractProblem: `The response did not match the expected contract (${fields}).` };
  }
  return { ...common, outcome: "ok", data };
}

function skipped(spec: Pick<Probe, "key" | "label" | "path" | "credential">, because: string): Probe<never> {
  return {
    ...spec,
    method: "GET",
    outcome: "skipped",
    status: null,
    durationMs: null,
    requestId: null,
    code: null,
    message: null,
    retryAfterSeconds: null,
    headers: {},
    data: null,
    contractProblem: null,
    checkedAt: new Date().toISOString(),
    skippedBecause: because,
  };
}

/** This frontend's own configuration, safe to show: never the host, the key or a URL. */
export interface FrontendConfiguration {
  configured: boolean;
  /** Names of the server variables that are missing or invalid, with the rule broken (never values). */
  problems: string[];
  transport: "https" | "http" | null;
  /** The API base URL points at this machine. */
  loopback: boolean | null;
  readKeySet: boolean;
  timeoutMs: number | null;
  /** This frontend holds an operator key, used only for the AI analyst's routes (never shown). */
  operatorKeyHeld: boolean;
}

function describe(env: ServerEnv | null, problems: string[]): FrontendConfiguration {
  if (!env) {
    return { configured: false, problems, transport: null, loopback: null, readKeySet: false, timeoutMs: null, operatorKeyHeld: false };
  }
  const url = new URL(env.AEGIS_API_BASE_URL);
  const host = url.hostname.replace(/^\[|\]$/g, "");
  return {
    configured: true,
    problems: [],
    transport: url.protocol === "https:" ? "https" : "http",
    loopback: host === "localhost" || host === "::1" || /^127\./.test(host),
    readKeySet: Boolean(env.AEGIS_API_READ_KEY),
    timeoutMs: env.AEGIS_API_TIMEOUT_MS,
    operatorKeyHeld: Boolean(env.AEGIS_API_OPERATOR_KEY),
  };
}

/** The last readiness check that answered 200, seen by this frontend server process. */
let lastReady: { at: string; requestId: string | null } | null = null;

export interface SystemDiagnostics {
  frontend: FrontendConfiguration;
  live: Probe<z.infer<typeof Liveness>>;
  health: Probe<Health>;
  system: Probe<SystemStatus>;
  analyst: Probe<AnalystStatus>;
  lastReady: { at: string; requestId: string | null } | null;
  /** When this frontend server process started (bounds how far back `lastReady` can know). */
  processStartedAt: string;
  ranAt: string;
}

const Liveness = z.object({ status: z.literal("alive") });
const processStartedAt = new Date(Date.now() - Math.round(process.uptime() * 1000)).toISOString();

const LIVE = { key: "live", label: "Liveness", path: "/health/live", credential: "none" } as const;
const HEALTH = { key: "health", label: "Readiness", path: "/health", credential: "none" } as const;
const SYSTEM = { key: "system", label: "System status", path: "/system/status", credential: "read key" } as const;
const ANALYST = { key: "analyst", label: "Language model probe", path: "/analyst/status", credential: "read key" } as const;

/**
 * The language-model probe with the operator key, through the analyst's own client (the only code
 * that reads that key). Its response headers are not recorded there, so none are reported.
 */
async function operatorProbe(): Promise<Probe<AnalystStatus>> {
  const spec = { ...ANALYST, credential: "operator key" as const };
  const started = performance.now();
  const result = await analystCall("GET", "/analyst/status", AnalystStatus);
  const common = {
    ...spec,
    method: "GET" as const,
    durationMs: Math.round(performance.now() - started),
    requestId: result.requestId,
    headers: {},
    contractProblem: null,
    checkedAt: new Date().toISOString(),
  };
  if (result.ok) {
    return { ...common, outcome: "ok", status: 200, code: null, message: null, retryAfterSeconds: null, data: result.data };
  }
  return {
    ...common,
    outcome: result.kind === "unreachable" ? (/did not answer within/.test(result.message) ? "timeout" : "unreachable") : "http_error",
    status: result.status,
    code: result.code,
    message: result.message,
    retryAfterSeconds: result.retryAfterSeconds,
    data: null,
    ...(result.kind === "contract" ? { contractProblem: result.message } : {}),
  };
}

/**
 * Runs the checks of one visit. Liveness, readiness and the system status run side by side. The
 * language-model probe is attempted only where the API would let this frontend run it: with
 * authentication it needs the operator key, which this frontend may hold for the AI analyst; without
 * one it is not sent (it would only be refused).
 */
export const runSystemDiagnostics = cache(async (): Promise<SystemDiagnostics> => {
  await io();
  let env: ServerEnv | null = null;
  let problems: string[] = [];
  try {
    env = serverEnv();
  } catch (error) {
    if (!(error instanceof ConfigurationError)) throw error;
    problems = error.problems;
  }
  const frontend = describe(env, problems);
  const ranAt = new Date().toISOString();
  if (!env) {
    const why = "This frontend is not configured, so no check was sent.";
    return {
      frontend,
      live: { ...skipped(LIVE, why), outcome: "unconfigured" },
      health: { ...skipped(HEALTH, why), outcome: "unconfigured" },
      system: { ...skipped(SYSTEM, why), outcome: "unconfigured" },
      analyst: { ...skipped(ANALYST, why), outcome: "unconfigured" },
      lastReady,
      processStartedAt,
      ranAt,
    };
  }

  const [live, health, system] = await Promise.all([
    probe(env, LIVE, Liveness),
    probe(env, HEALTH, Health),
    probe(env, SYSTEM, SystemStatus),
  ]);
  if (health.status === 200 && health.data?.status === "ok") lastReady = { at: health.checkedAt, requestId: health.requestId };

  let analyst: Probe<AnalystStatus>;
  const access = system.data?.access;
  if (!(await currentUser())?.operator) {
    analyst = skipped(ANALYST, "Operator permission required.");
  } else if (!access) {
    analyst = skipped(ANALYST, "The system status was not available, so this frontend cannot tell whether it may probe the language model.");
  } else if (!system.data?.analyst.routes_available) {
    analyst = skipped(ANALYST, "The API does not offer the analyst routes in its current configuration.");
  } else if (access.authentication && frontend.operatorKeyHeld) {
    analyst = await operatorProbe();
  } else if (access.authentication && access.caller_role !== "operator") {
    analyst = skipped(
      ANALYST,
      `The API requires the operator key for this probe and this frontend holds only the ${access.caller_role ?? "read"} key. It was not sent.`,
    );
  } else {
    analyst = await probe(env, ANALYST, AnalystStatus);
  }

  return { frontend, live, health, system, analyst, lastReady, processStartedAt, ranAt };
});
