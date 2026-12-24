import { createHash, randomBytes, randomUUID } from "node:crypto";
import { mkdtemp, rmdir, unlink } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { expect, it, vi } from "vitest";

import { read, registry, save } from "./store";

const request = vi.hoisted(() => new Headers());
vi.mock("next/headers", () => ({ headers: async () => request }));

it("isolates evaluation files even for two operators on the same mission and honors revocation", async () => {
  const digest = (value: string) => createHash("sha256").update(value).digest("hex");
  const token = () => randomBytes(32).toString("base64url");
  const owner = token(), peer = token();
  const entries = [
    { subject: "owner", sha256: digest(owner), role: "operator", owns: ["A"], operates: [], reads: [] },
    { subject: "peer", sha256: digest(peer), role: "operator", owns: ["B"], operates: ["A"], reads: [] },
  ];
  const login = (name: string, secret: string) =>
    request.set("authorization", "Basic " + Buffer.from(name + ":" + secret).toString("base64"));
  const root = await mkdtemp(path.join(tmpdir(), "aegis-eval-"));
  const cwd = vi.spyOn(process, "cwd").mockReturnValue(root);
  const record = { id: randomUUID(), missionId: "A", dataset: "test", question: "Q", expected: "E", tools: "", ids: "" };
  try {
    vi.stubEnv("AEGIS_IDENTITIES", JSON.stringify(entries));
    login("peer", peer);
    await save(record);
    expect(await read(record.id)).toEqual(record);
    login("owner", owner);
    expect((await registry()).cases).toEqual([]);
    await expect(read(record.id)).rejects.toThrow("Record unavailable");
    login("peer", peer);
    vi.stubEnv("AEGIS_IDENTITIES", JSON.stringify(entries.map(u => ({ ...u, operates: [] }))));
    expect((await registry()).cases).toEqual([]);
    await expect(read(record.id)).rejects.toThrow("Access denied");
  } finally {
    cwd.mockRestore();
    vi.unstubAllEnvs();
    const base = path.join(root, ".evaluations");
    const users = path.join(base, "users");
    const dir = path.join(users, digest("peer"));
    await unlink(path.join(dir, record.id + ".json"));
    for (const folder of [dir, users, base, root]) await rmdir(folder);
  }
});
