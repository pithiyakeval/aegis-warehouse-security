import "server-only";

import { headers as requestHeaders } from "next/headers";
import { authenticate } from "@/server/identity";
import { io } from "next/cache";
import type { z } from "zod";

import { longFetch } from "@/server/api/long-fetch";
import { ErrorResponse } from "@/server/api/schemas";
import { ConfigurationError, type ServerEnv, serverEnv } from "@/server/env";

/**
 * The only path from this frontend to the AEGIS API. Server-side only: the browser never sees the
 * API address or key. Every response is validated against its contract.
 *
 * Expected failures (unreachable, 404, 401/403, 429, 503, contract mismatch) are returned as values,
 * so pages render a designed state with the API's own code and request ID. Thrown errors are left
 * for genuine bugs (Next.js hides their messages in production).
 */

export type ApiFailureKind =
  | "unconfigured" // this frontend's server environment is missing or invalid
  | "unreachable" // network error or timeout
  | "unauthorized" // 401: key missing or wrong
  | "forbidden" // 403: key lacks the role
  | "not_found" // 404
  | "invalid_request" // 400/409/422
  | "rate_limited" // 429
  | "unavailable" // 503 (database or model unavailable, or a sleeping host)
  | "server_error" // other 5xx
  | "contract"; // the response did not match the expected schema

export interface ApiFailure {
  ok: false;
  kind: ApiFailureKind;
  status: number | null;
  code: string | null;
  message: string;
  requestId: string | null;
  retryAfterSeconds: number | null;
  path: string;
  /** The API's `error.details`, unparsed (e.g. the candidates of a 409 AMBIGUOUS_EVIDENCE_ID). */
  details?: unknown;
}

export type ApiResult<T> = { ok: true; data: T; requestId: string | null } | ApiFailure;

/** Query parameters; a list repeats its parameter (`kind=A&kind=B`). */
export type Query = Record<string, string | number | boolean | readonly string[] | null | undefined>;

/** Builds `/api/v1/...` with each dynamic segment percent-encoded. */
export function apiPath(strings: TemplateStringsArray, ...segments: (string | number)[]): string {
  return strings.reduce(
    (out, part, i) => out + part + (i < segments.length ? encodeURIComponent(String(segments[i])) : ""),
    "",
  );
}

function kindFor(status: number): ApiFailureKind {
  if (status === 401) return "unauthorized";
  if (status === 403) return "forbidden";
  if (status === 404) return "not_found";
  if (status === 429) return "rate_limited";
  if (status === 503) return "unavailable";
  if (status >= 500) return "server_error";
  return "invalid_request";
}

export interface GetOptions {
  query?: Query;
  /** Public endpoints (health) are called without credentials. */
  authenticated?: boolean;
}

/**
 * The only paths the operator key may be sent to: the AI analyst's status, history, question and resume
 * routes. Any other path with the operator credential is a programming error and throws, so a
 * future workspace cannot quietly widen what the key is used for.
 */
const OPERATOR_ROUTES: readonly RegExp[] = [
  /^\/missions\/[^/]+\/analyst\/jobs(?:\/[0-9a-f]{32}(?:\/cancel)?)?$/,
  /^\/analyst\/status$/,
  /^\/missions\/[^/]+\/analyst\/investigations(?:\/[0-9a-f]{32})?$/,
  /^\/missions\/[^/]+\/analyst\/questions$/,
  /^\/missions\/[^/]+\/analyst\/investigations\/[0-9a-f]{32}\/resume$/,
];

export function isOperatorRoute(path: string): boolean {
  return OPERATOR_ROUTES.some((route) => route.test(path));
}

interface Call {
  method: "GET" | "POST";
  path: string;
  query?: Query;
  credential: "none" | "read" | "operator";
  body?: unknown;
  requestKey?: string;
}

export async function apiGet<S extends z.ZodType>(
  path: string,
  schema: S,
  { query, authenticated = true }: GetOptions = {},
): Promise<ApiResult<z.infer<S>>> {
  return request({ method: "GET", path, query, credential: authenticated ? "read" : "none" }, schema);
}

/**
 * A call to one of the AI analyst's routes with the operator key (server-side only). Answers
 * "unconfigured" when no operator key is set. Analyst calls wait up to the analyst timeout.
 */
export async function analystCall<S extends z.ZodType>(
  method: "GET" | "POST",
  path: string,
  schema: S,
  body?: unknown,
  requestKey?: string,
): Promise<ApiResult<z.infer<S>>> {
  return request({ method, path, credential: "operator", body, requestKey }, schema);
}

async function request<S extends z.ZodType>(
  { method, path, query, credential, requestKey, body: payload }: Call,
  schema: S,
): Promise<ApiResult<z.infer<S>>> {
  if (credential === "operator" && !isOperatorRoute(path)) {
    throw new Error("The operator key is used only for the AI analyst's routes.");
  }
  // Every API read happens at request time. It is never captured into a prerendered shell, where
  // the build machine's configuration (or its absence) would be served to every visitor.
  await io();
  const failure = (
    kind: ApiFailureKind,
    message: string,
    extra: Partial<Omit<ApiFailure, "ok" | "kind" | "message" | "path">> = {},
  ): ApiFailure => ({
    ok: false,
    kind,
    message,
    status: null,
    code: null,
    requestId: null,
    retryAfterSeconds: null,
    path,
    ...extra,
  });

  const identity = credential === "none" ? null : (await requestHeaders()).get("authorization");
  if (credential !== "none") {
    const user = authenticate(identity);
    if (!user) return failure("unauthorized", "Authentication required.", { status: 401 });
    const mission = /^\/missions\/([^/]+)/.exec(path)?.[1] ?? query?.mission_id;
    const operator = credential === "operator";
    if ((operator && !user.operator) ||
        (typeof mission === "string" && !(operator ? user.operate : user.read).has(mission))) {
      return failure("forbidden", "Access denied.", { status: 403 });
    }
  }

  let env: ServerEnv;
  try {
    env = serverEnv();
  } catch (error) {
    if (!(error instanceof ConfigurationError)) throw error;
    return {
      ok: false,
      kind: "unconfigured",
      message: error.problems.join("; "),
      status: null,
      code: null,
      requestId: null,
      retryAfterSeconds: null,
      path,
    };
  }
  const key =
    credential === "operator" ? env.AEGIS_API_OPERATOR_KEY : credential === "read" ? env.AEGIS_API_READ_KEY : null;
  if (credential === "operator" && !key) {
    return {
      ok: false,
      kind: "unconfigured",
      message: "This frontend holds no operator key, which the AI analyst's routes require.",
      status: null,
      code: null,
      requestId: null,
      retryAfterSeconds: null,
      path,
    };
  }
  const timeoutMs = credential === "operator" && !path.includes("/analyst/jobs") ? env.AEGIS_ANALYST_TIMEOUT_MS : env.AEGIS_API_TIMEOUT_MS;
  const url = new URL(`/api/v1${path}`, `${env.AEGIS_API_BASE_URL}/`);
  for (const [name, value] of Object.entries(query ?? {})) {
    if (Array.isArray(value)) for (const item of value) url.searchParams.append(name, item);
    else if (value !== undefined && value !== null && value !== "") url.searchParams.set(name, String(value));
  }
  const headers: Record<string, string> = {
    ...(identity ? { "X-Aegis-Identity": identity } : {}),
    ...(requestKey ? { "Idempotency-Key": requestKey } : {}),
    Accept: "application/json",
    ...(key ? { Authorization: `Bearer ${key}` } : {}),
    ...(payload !== undefined ? { "Content-Type": "application/json" } : {}),
  };
  const body = payload !== undefined ? JSON.stringify(payload) : undefined;
  let response: Response;
  try {
    // Analyst calls may outlast fetch's fixed 300 s wait for headers (see long-fetch.ts).
    response =
      credential === "operator"
        ? await longFetch(url, { method, headers, ...(body !== undefined ? { body } : {}), timeoutMs })
        : await fetch(url, {
            method,
            headers,
            ...(body !== undefined ? { body } : {}),
            signal: AbortSignal.timeout(timeoutMs),
            cache: "no-store",
            redirect: "error",
          });
  } catch (error) {
    const timedOut = error instanceof DOMException && error.name === "TimeoutError";
    return failure(
      "unreachable",
      timedOut
        ? `The AEGIS API did not answer within ${Math.round(timeoutMs / 1000)} s.`
        : "The AEGIS API could not be reached.",
    );
  }

  const requestId = response.headers.get("x-request-id");
  let answer: unknown;
  try {
    answer = await response.json();
  } catch {
    answer = undefined;
  }

  if (!response.ok) {
    const parsed = ErrorResponse.safeParse(answer);
    const retryAfter = Number(response.headers.get("retry-after"));
    return failure(kindFor(response.status), parsed.success ? parsed.data.error.message : `HTTP ${response.status}`, {
      status: response.status,
      code: parsed.success ? parsed.data.error.code : null,
      details: parsed.success ? parsed.data.error.details : undefined,
      requestId,
      retryAfterSeconds: Number.isFinite(retryAfter) && retryAfter > 0 ? retryAfter : null,
    });
  }

  const parsed = schema.safeParse(answer);
  if (!parsed.success) {
    const fields = parsed.error.issues
      .slice(0, 3)
      .map((issue) => issue.path.join(".") || "(root)")
      .join(", ");
    return failure("contract", `The API response did not match the expected contract (${fields}).`, {
      status: response.status,
      requestId,
    });
  }
  return { ok: true, data: parsed.data, requestId };
}

/** Whether this frontend holds an operator key for the AI analyst (the key itself never leaves here). */
export function operatorKeyConfigured(): boolean {
  try {
    return Boolean(serverEnv().AEGIS_API_OPERATOR_KEY);
  } catch {
    return false;
  }
}

/** How long this frontend waits for one investigation, or null when it is not configured. */
export function analystWaitLimitMs(): number | null {
  try {
    return serverEnv().AEGIS_ANALYST_TIMEOUT_MS;
  } catch {
    return null;
  }
}
