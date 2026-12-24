/**
 * System Operations, as pure functions over what the checks observed. Nothing here is a measured
 * value of its own: every state is read from a check this frontend ran (status, time, body) or from
 * the API's system status, and a state that was not checked is said to be "not checked".
 */

export type CheckOutcome = "ok" | "http_error" | "timeout" | "unreachable" | "unconfigured" | "skipped";

/** The parts of a check that these functions read (a subset of the server's probe). */
export interface CheckView {
  key: string;
  label: string;
  path: string;
  credential: "none" | "read key" | "operator key";
  outcome: CheckOutcome;
  status: number | null;
  durationMs: number | null;
  requestId: string | null;
  code: string | null;
  message: string | null;
  retryAfterSeconds: number | null;
  headers: Record<string, string>;
  contractProblem: string | null;
  checkedAt: string;
  skippedBecause?: string;
}

export interface StatusFacts {
  api: { api_version: string; app_version: string; environment: string; log_level: string };
  database: {
    status: "available" | "unavailable";
    backend: "sqlite" | "turso";
    persistent: boolean;
    schema_version: number | null;
    expected_schema_version: number;
  };
  access: {
    authentication: boolean;
    read_key_configured: boolean;
    caller_role: "operator" | "reader" | null;
    loopback_bound: boolean;
    cors_origins: number;
    rate_limit_per_minute: number;
    analyst_rate_limit_per_minute: number;
    failed_auth_limit_per_minute: number;
    rate_limit_scope: string;
  };
  analyst: {
    provider: string;
    model: string;
    enabled: boolean;
    routes_available: boolean;
    credential: "set" | "not_set" | "optional";
    fallback: { provider: string; model: string; credential: "set" | "not_set" | "optional" } | null;
    timeout_seconds: number;
    status_requires: string;
  };
}

export interface ProbeFacts {
  configured: boolean;
  reachable: boolean;
  model_available: boolean;
  supports_tools: boolean | null;
  ready: boolean;
  detail: string;
  fallback: { provider: string; configured: boolean; reachable: boolean; ready: boolean; detail: string } | null;
}

export interface FrontendFacts {
  configured: boolean;
  transport: "https" | "http" | null;
  loopback: boolean | null;
  timeoutMs: number | null;
}

// ------------------------------------------------------------------ checks

export const OUTCOME_LABEL: Record<CheckOutcome, string> = {
  ok: "Answered",
  http_error: "Error answer",
  timeout: "Timed out",
  unreachable: "Unreachable",
  unconfigured: "Not sent",
  skipped: "Not sent",
};

export type Tone = "ok" | "attention" | "danger" | "offline" | "neutral";

/** How a check's outcome is drawn. Emerald only for a check that answered as expected. */
export function checkTone(c: CheckView): Tone {
  if (c.outcome === "ok") return c.contractProblem ? "attention" : "ok";
  if (c.outcome === "skipped") return "neutral";
  if (c.outcome === "unconfigured") return "offline";
  if (c.outcome === "http_error") return c.status === 503 || c.status === 429 || c.status === 404 ? "attention" : "danger";
  return "danger";
}

export function formatDuration(ms: number | null): string {
  if (ms === null) return "—";
  if (ms < 1000) return `${ms} ms`;
  return `${(ms / 1000).toFixed(ms < 10_000 ? 2 : 1)} s`;
}

// ------------------------------------------------------------------ platform verdict

export type Verdict = "ready" | "degraded" | "down" | "unconfigured";

export interface PlatformVerdict {
  verdict: Verdict;
  title: string;
  reason: string;
}

/** The platform's state from the liveness and readiness checks of this visit, and nothing else. */
export function platformVerdict(frontend: FrontendFacts, live: CheckView, health: CheckView, healthOk: boolean | null): PlatformVerdict {
  if (!frontend.configured) {
    return { verdict: "unconfigured", title: "This frontend is not configured", reason: "No check could be sent to the API." };
  }
  const liveOk = live.outcome === "ok";
  if (!liveOk && health.outcome !== "ok" && health.status === null) {
    return {
      verdict: "down",
      title: health.outcome === "timeout" || live.outcome === "timeout" ? "The API did not answer in time" : "The API cannot be reached",
      reason: live.message ?? health.message ?? "Neither the liveness nor the readiness check got an answer.",
    };
  }
  if (healthOk) {
    return { verdict: "ready", title: "Operational", reason: "The API is serving and its database answered the readiness check." };
  }
  if (health.status === 503) {
    return { verdict: "degraded", title: "Database unavailable", reason: "The API is serving, but its database did not answer the readiness check (503)." };
  }
  return {
    verdict: "degraded",
    title: "Readiness not confirmed",
    reason: health.message ?? health.contractProblem ?? "The readiness check did not answer as expected.",
  };
}

// ------------------------------------------------------------------ provider ladder

export type StepState = "yes" | "no" | "unchecked";

export interface LadderStep {
  key: "configured" | "reachable" | "operational";
  label: string;
  state: StepState;
  reason: string;
}

export const CREDENTIAL_LABEL: Record<"set" | "not_set" | "optional", string> = {
  set: "Key set (hidden)",
  not_set: "Key not set",
  optional: "No key required",
};

/**
 * Configured → reachable → operational, for the active provider. Configured is read from the API's
 * settings; reachable and operational only from a probe this frontend was allowed to run.
 */
export function providerLadder(analyst: StatusFacts["analyst"], probe: ProbeFacts | null, probeNote: string): LadderStep[] {
  const configured = analyst.enabled && analyst.credential !== "not_set";
  const configuredReason = !analyst.enabled
    ? "The analyst is disabled (provider none)."
    : analyst.credential === "not_set"
      ? `The ${analyst.provider} API key is not set on the API.`
      : `The API is set to use ${analyst.provider} · ${analyst.model}.`;
  if (!probe) {
    return [
      { key: "configured", label: "Configured", state: configured ? "yes" : "no", reason: configuredReason },
      { key: "reachable", label: "Reachable", state: "unchecked", reason: probeNote },
      { key: "operational", label: "Operational", state: "unchecked", reason: "Not claimed without a probe." },
    ];
  }
  return [
    { key: "configured", label: "Configured", state: probe.configured ? "yes" : "no", reason: probe.configured ? configuredReason : probe.detail },
    {
      key: "reachable",
      label: "Reachable",
      state: probe.reachable ? "yes" : "no",
      reason: probe.reachable ? "The provider answered the probe just now." : probe.detail,
    },
    {
      key: "operational",
      label: "Operational",
      state: probe.ready ? "yes" : "no",
      reason: probe.ready
        ? `Model available${probe.supports_tools === null ? "; tool calling not reported" : probe.supports_tools ? " with tool calling" : ""}.`
        : probe.detail,
    },
  ];
}

// ------------------------------------------------------------------ warnings

export interface Warning {
  level: "danger" | "attention";
  title: string;
  detail: string;
}

const EXPECTED_HEADERS = ["x-content-type-options", "x-frame-options", "content-security-policy"] as const;

/** Operational warnings, each derived from one observed fact. None is raised from a guess. */
export function operationalWarnings(input: {
  frontend: FrontendFacts;
  live: CheckView;
  health: CheckView;
  system: CheckView;
  facts: StatusFacts | null;
}): Warning[] {
  const { frontend, live, health, system, facts } = input;
  const out: Warning[] = [];
  if (!frontend.configured) {
    out.push({ level: "danger", title: "Frontend not configured", detail: "Its server variables are missing or invalid; no check was sent." });
    return out;
  }
  if (live.outcome === "timeout" || live.outcome === "unreachable") {
    out.push({ level: "danger", title: "API not answering", detail: live.message ?? "The liveness check got no answer." });
  }
  if (health.status === 503) {
    out.push({ level: "danger", title: "Database unavailable", detail: "The readiness check answered 503." });
  }
  if (frontend.transport === "http" && frontend.loopback === false) {
    out.push({
      level: "danger",
      title: "Unencrypted connection to a remote API",
      detail: "This frontend reaches a non-local API over http, so its read key travels in clear text.",
    });
  }
  const missing = health.outcome === "ok" ? EXPECTED_HEADERS.filter((h) => !health.headers[h]) : [];
  if (missing.length) {
    out.push({ level: "attention", title: "Security headers missing", detail: `Not seen on the readiness answer: ${missing.join(", ")}.` });
  }
  if (system.outcome === "http_error" && system.status === 404) {
    out.push({
      level: "attention",
      title: "System status not offered",
      detail: "The API answered 404 for /system/status (an older API). Configuration, access and provider facts are unknown.",
    });
  }
  if (!facts) return out;
  const { database, access, analyst, api } = facts;
  if (database.status === "available" && database.schema_version !== null && database.schema_version !== database.expected_schema_version) {
    out.push({
      level: "danger",
      title: "Database schema differs from this build",
      detail: `The database is at schema ${database.schema_version}; the API expects ${database.expected_schema_version}.`,
    });
  }
  if (!database.persistent) {
    out.push({ level: "attention", title: "In-memory database", detail: "Everything the API stores is lost when it restarts." });
  }
  if (access.caller_role === "operator") {
    out.push({
      level: "danger",
      title: "This frontend's read key is an operator key",
      detail: "The API identified this frontend's key as the operator key. It should hold only the read key.",
    });
  }
  if (!access.authentication) {
    out.push({
      level: access.loopback_bound ? "attention" : "danger",
      title: "API without authentication",
      detail: access.loopback_bound
        ? "Acceptable only for development: the API listens on this machine only."
        : "The API is unauthenticated on a non-loopback address: anyone who can reach it can read every mission.",
    });
  }
  if (api.environment === "production" && frontend.transport === "https" && !health.headers["strict-transport-security"]) {
    out.push({ level: "attention", title: "HSTS not seen", detail: "A production API normally sends Strict-Transport-Security." });
  }
  if (!analyst.enabled) {
    out.push({ level: "attention", title: "AI analyst disabled", detail: "The API's language-model provider is set to none." });
  } else if (analyst.credential === "not_set") {
    out.push({ level: "attention", title: "Provider key not set", detail: `The ${analyst.provider} API key is not set; the analyst cannot run.` });
  }
  if (analyst.fallback && analyst.fallback.credential === "not_set") {
    out.push({
      level: "attention",
      title: "Fallback provider without a key",
      detail: `Automatic fallback to ${analyst.fallback.provider} is configured, but its key is not set.`,
    });
  }
  return out;
}

// ------------------------------------------------------------------ permissions (the API's documented rules)

export interface PermissionRow {
  operation: string;
  reader: boolean;
  operator: boolean;
  note?: string;
}

/** What each API key may do, as the API documents and enforces it (docs/API.md, security.py). */
export const PERMISSIONS: PermissionRow[] = [
  { operation: "Health and liveness", reader: true, operator: true, note: "Public: no key needed" },
  { operation: "Read stored missions, frames, telemetry, incidents and evidence", reader: true, operator: true },
  { operation: "System status (configuration, no secrets)", reader: true, operator: true },
  { operation: "Probe the language-model provider", reader: false, operator: true },
  { operation: "Ask the AI analyst", reader: false, operator: true, note: "Also a stricter per-key limit" },
  { operation: "Create, start, complete or fail a mission; re-run correlation", reader: false, operator: true },
  { operation: "Run the security analysis", reader: false, operator: true },
  { operation: "Change an incident review", reader: false, operator: false, note: "No API exists; Streamlit only" },
];
