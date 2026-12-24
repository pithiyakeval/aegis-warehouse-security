import { dirname } from "node:path";
import { fileURLToPath } from "node:url";

import type { NextConfig } from "next";

// Old Streamlit workspace paths, for operators following a saved link (Phase 0, §8).
const STREAMLIT_PATHS: [string, string][] = [
  ["/overview", "/command"],
  ["/video-intelligence", "/missions"],
  ["/incident-intelligence", "/incidents"],
  ["/ai-analyst", "/analyst"],
  ["/system-settings", "/system"],
  ["/ai-agents", "/system"],
  ["/command-center", "/simulation"],
  ["/live-operations", "/simulation"],
  ["/warehouse-map", "/simulation"],
  ["/incident-center", "/simulation"],
  ["/event-explorer", "/simulation"],
  ["/ai-copilot", "/simulation"],
  ["/analytics", "/simulation"],
];

const SECURITY_HEADERS = [
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "Referrer-Policy", value: "no-referrer" },
  { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
  { key: "Cross-Origin-Opener-Policy", value: "same-origin" },
];

const nextConfig: NextConfig = {
  cacheComponents: true,
  partialPrefetching: true,
  poweredByHeader: false,
  turbopack: {
    // This app is self-contained: never resolve from a lockfile further up the disk.
    root: dirname(fileURLToPath(import.meta.url)),
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  async redirects() {
    return STREAMLIT_PATHS.map(([source, destination]) => ({ source, destination, permanent: false }));
  },
  async headers() {
    return [{ source: "/:path*", headers: SECURITY_HEADERS }];
  },
};

export default nextConfig;
