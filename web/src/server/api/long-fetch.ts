import "server-only";

import http from "node:http";
import https from "node:https";

/**
 * A request that may wait as long as its own timeout, for the AI analyst only. Node's built-in
 * `fetch` stops waiting for response headers after 300 s, and an investigation on a CPU-only model
 * can take longer, so analyst calls go through `node:http(s)` instead, bounded by `timeoutMs`.
 * The result is a standard `Response`, so it is parsed exactly like every other API answer. A
 * timeout rejects with a `TimeoutError` DOMException, as `AbortSignal.timeout` does for `fetch`.
 */
export function longFetch(
  url: URL,
  init: { method: string; headers: Record<string, string>; body?: string; timeoutMs: number },
): Promise<Response> {
  const client = url.protocol === "https:" ? https : http;
  return new Promise((resolve, reject) => {
    const request = client.request(url, { method: init.method, headers: init.headers }, (incoming) => {
      const chunks: Buffer[] = [];
      incoming.on("data", (chunk: Buffer) => chunks.push(chunk));
      incoming.on("error", reject);
      incoming.on("end", () => {
        clearTimeout(timer);
        const headers = new Headers();
        for (const [name, value] of Object.entries(incoming.headers)) {
          if (Array.isArray(value)) for (const v of value) headers.append(name, v);
          else if (value !== undefined) headers.set(name, value);
        }
        const status = incoming.statusCode ?? 502;
        const body = status === 204 || status === 304 ? null : Buffer.concat(chunks);
        resolve(new Response(body, { status, headers }));
      });
    });
    const timer = setTimeout(() => {
      request.destroy(new DOMException("The analyst call timed out.", "TimeoutError"));
    }, init.timeoutMs);
    request.on("error", (error) => {
      clearTimeout(timer);
      reject(error);
    });
    if (init.body !== undefined) request.write(init.body);
    request.end();
  });
}
