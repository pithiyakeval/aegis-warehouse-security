#!/usr/bin/env node
/**
 * After `next build`: proves no server credential reached browser code.
 *
 * Scans every file the browser can download (.next/static) and the
 * prerendered HTML/RSC payloads for:
 *   - the read and operator key values from .env.local (never printed: only "found" / "not found");
 *   - the API base URL value from .env.local;
 *   - the names of the server-only environment variables.
 * Exits 1 on any hit.
 */
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";

const root = new URL("..", import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, "$1");
const nextDir = join(root, ".next");

if (!existsSync(join(nextDir, "static"))) {
  console.error("No .next/static: run `npm run build` first.");
  process.exit(2);
}

function readEnvLocal() {
  const file = join(root, ".env.local");
  if (!existsSync(file)) return {};
  const values = {};
  for (const line of readFileSync(file, "utf8").split(/\r?\n/)) {
    const m = /^\s*([A-Z0-9_]+)\s*=\s*(.*?)\s*$/.exec(line);
    if (m) values[m[1]] = m[2].replace(/^["']|["']$/g, "");
  }
  return values;
}

const env = { ...readEnvLocal(), ...process.env };
const needles = [];
if (env.AEGIS_API_READ_KEY) needles.push({ label: "the API read key value", value: env.AEGIS_API_READ_KEY });
if (env.AEGIS_API_OPERATOR_KEY) needles.push({ label: "the API operator key value", value: env.AEGIS_API_OPERATOR_KEY });
if (env.AEGIS_API_BASE_URL) needles.push({ label: "the API base URL value", value: env.AEGIS_API_BASE_URL.replace(/\/+$/, "") });
if (env.AEGIS_IDENTITIES) {
  for (const user of JSON.parse(env.AEGIS_IDENTITIES)) {
    if (user.sha256) needles.push({label: "identity digest", value: user.sha256});
  }
}
for (const name of ["AEGIS_IDENTITIES", "AEGIS_API_READ_KEY", "AEGIS_API_OPERATOR_KEY", "AEGIS_API_BASE_URL", "AEGIS_API_TIMEOUT_MS", "AEGIS_ANALYST_TIMEOUT_MS"]) {
  needles.push({ label: `the variable name ${name}`, value: name });
}
if (!env.AEGIS_API_READ_KEY) console.warn("No AEGIS_API_READ_KEY in .env.local or the environment: only names are checked.");

function* walk(dir) {
  for (const entry of readdirSync(dir)) {
    const path = join(dir, entry);
    if (statSync(path).isDirectory()) yield* walk(path);
    else yield path;
  }
}

// Browser-reachable output: static chunks plus prerendered pages and their RSC payloads.
const browserFiles = [...walk(join(nextDir, "static"))];
const appOut = join(nextDir, "server", "app");
if (existsSync(appOut)) {
  for (const path of walk(appOut)) {
    if (/\.(html|rsc|body|meta)$/.test(path)) browserFiles.push(path);
  }
}

let hits = 0;
for (const path of browserFiles) {
  const text = readFileSync(path, "latin1");
  for (const needle of needles) {
    if (text.includes(needle.value)) {
      hits += 1;
      console.error(`FOUND ${needle.label} in ${relative(root, path)}`);
    }
  }
}

console.log(`Scanned ${browserFiles.length} browser-reachable files for ${needles.length} markers.`);
if (hits) {
  console.error(`${hits} leak(s). Server credentials must never reach browser code.`);
  process.exit(1);
}
console.log("No server credential or server-only variable name found in browser output.");
