import { createHash, randomBytes } from "node:crypto";
import { beforeEach, vi } from "vitest";

const secret = randomBytes(32).toString("base64url");
export const authorization = "Basic " + Buffer.from("fixture:" + secret).toString("base64");
beforeEach(() => {
  vi.stubEnv("AEGIS_IDENTITIES", JSON.stringify([{
    subject: "fixture", sha256: createHash("sha256").update(secret).digest("hex"),
    role: "operator", owns: ["M-1", "mission", "LAB-" + "a".repeat(24)], operates: [], reads: [],
  }]));
});
