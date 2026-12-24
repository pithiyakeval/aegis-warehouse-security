import "server-only";

import { createHash, timingSafeEqual } from "node:crypto";
import { headers } from "next/headers";
import { z } from "zod";

const id = z.string().regex(/^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/);
const directory = z.array(z.strictObject({
  subject: id, sha256: z.string().regex(/^[a-f0-9]{64}$/), role: z.enum(["reader", "operator"]),
  owns: z.array(id), operates: z.array(id), reads: z.array(id),
})).min(1);

export function authenticate(header: string | null) {
  if (!header || header.length > 256 || !/^Basic [A-Za-z0-9+/]+=*$/.test(header)) return null;
  const bytes = Buffer.from(header.slice(6), "base64");
  if (bytes.toString("base64") !== header.slice(6)) return null;
  const credentials = /^([A-Za-z0-9_.-]+):([A-Za-z0-9_-]{43})$/.exec(bytes.toString("utf8"));
  if (!credentials?.[2]) return null;
  try {
    const users = directory.parse(JSON.parse(process.env.AEGIS_IDENTITIES ?? ""));
    const owners = users.flatMap(u => u.owns);
    const owned = new Set(owners);
    if (owned.size !== owners.length || new Set(users.map(u => u.subject)).size !== users.length ||
        new Set(users.map(u => u.sha256)).size !== users.length) return null;
    for (const u of users) {
      const grants = new Set([...u.owns, ...u.operates, ...u.reads]);
      if (grants.size > 100 || [...grants].some(m => !owned.has(m)) ||
          (u.role === "reader" && (u.operates.length || u.owns.length))) return null;
    }
    const user = users.find(u => u.subject === credentials[1]);
    const digest = createHash("sha256").update(credentials[2]).digest();
    if (!timingSafeEqual(digest, user ? Buffer.from(user.sha256, "hex") : Buffer.alloc(32)) || !user) return null;
    const operate = new Set([...user.owns, ...user.operates]);
    return {
      subject: user.subject,
      read: new Set([...operate, ...user.reads]),
      operate, own: new Set(user.owns),
      operator: user.role === "operator" && operate.size > 0,
    };
  } catch {
    return null;
  }
}

export async function currentUser() {
  return authenticate((await headers()).get("authorization"));
}

export async function requireOperator(mission?: string) {
  const user = await currentUser();
  if (!user?.operator || (mission !== undefined && !user.operate.has(mission))) throw Error("Access denied.");
  return user;
}
