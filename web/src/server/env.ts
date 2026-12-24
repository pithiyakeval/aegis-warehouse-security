import "server-only";

import { z } from "zod";

/**
 * Server-side configuration, validated once per process. Nothing here is ever sent to the browser:
 * the module is `server-only`, and none of these variables uses the NEXT_PUBLIC_ prefix.
 *
 * AEGIS_API_READ_KEY is the API's reader key (GET/HEAD only). Every read uses it, so the frontend runs
 * with least privilege.
 *
 * AEGIS_API_OPERATOR_KEY is optional and used for approved local simulation imports and Analyst routes
 * (status, ask, resume), through the restricted Analyst client. Without it the
 * AI Analyst workspace shows the analyst's configuration and says why it cannot ask. It must differ
 * from the read key. AEGIS_ANALYST_TIMEOUT_MS bounds one investigation (a CPU model takes minutes).
 */
const schema = z
  .object({
  AEGIS_API_BASE_URL: z
    .url({ protocol: /^https?$/, message: "AEGIS_API_BASE_URL must be an http(s) URL" })
    .refine(value => {
      const url = new URL(value);
      return !url.username && !url.password && !url.search && !url.hash &&
        (url.protocol === "https:" || ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname));
    }, "Use HTTPS outside loopback without URL credentials")
    .transform((value) => value.replace(/\/+$/, "")),
  AEGIS_API_READ_KEY: z.string().min(16, "AEGIS_API_READ_KEY must be set (the API's read-only key)"),
  AEGIS_API_TIMEOUT_MS: z.coerce.number().int().min(1000).max(60000).default(15000),
  AEGIS_API_OPERATOR_KEY: z
    .string()
    .min(16, "AEGIS_API_OPERATOR_KEY, when set, must be the API's operator key")
    .optional()
    .or(z.literal("").transform(() => undefined)),
  AEGIS_ANALYST_TIMEOUT_MS: z.coerce.number().int().min(10_000).max(1_800_000).default(900_000),
  })
  .refine((env) => env.AEGIS_API_OPERATOR_KEY !== env.AEGIS_API_READ_KEY, {
    message: "AEGIS_API_OPERATOR_KEY must not be the read key",
    path: ["AEGIS_API_OPERATOR_KEY"],
  });

export type ServerEnv = z.infer<typeof schema>;

export class ConfigurationError extends Error {
  constructor(public readonly problems: string[]) {
    super(`AEGIS frontend is not configured: ${problems.join("; ")}`);
    this.name = "ConfigurationError";
  }
}

/** Parses an environment object. Exported for tests; the app uses `serverEnv()`. */
export function parseServerEnv(source: Record<string, string | undefined>): ServerEnv {
  const result = schema.safeParse(source);
  if (!result.success) {
    // Names and rules only: never echo the values, which may be secrets.
    throw new ConfigurationError(result.error.issues.map((issue) => `${issue.path.join(".")}: ${issue.message}`));
  }
  return result.data;
}

let cached: ServerEnv | undefined;

export function serverEnv(): ServerEnv {
  cached ??= parseServerEnv(process.env);
  return cached;
}
