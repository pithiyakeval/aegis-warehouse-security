import "server-only";
import { claimReport } from "./claim-report";
import { mkdir, readFile, readdir, rename, writeFile } from "node:fs/promises";
import path from "node:path";
import { requireOperator } from "@/server/identity";
import { createHash, randomUUID } from "node:crypto";
import type { Case, Run } from "./rubric";

async function directory() {
  const user = await requireOperator();
  // Hash for case-insensitive filesystems and reserved Windows filenames.
  return path.join(process.cwd(), ".evaluations", "users", createHash("sha256").update(user.subject).digest("hex"));
}
function mission(record: Case | Run) {
  return "test" in record ? record.test.missionId : record.missionId;
}
export async function save(record: Case | Run) {
  await requireOperator(mission(record));
  const root = await directory();
  await mkdir(root, { recursive: true, mode: 0o700 });
  const temp = path.join(root, randomUUID()+".tmp");
  await writeFile(temp, JSON.stringify(record), { mode: 0o600 });
  await rename(temp, path.join(root, record.id+".json"));
}

export async function read(id: string): Promise<Case | Run> {
  if (!/^[a-f0-9-]{36}$/.test(id)) throw Error("Invalid record");
  const record: Case | Run = JSON.parse(await readFile(path.join(await directory(), id+".json"), "utf8")
    .catch(() => { throw Error("Record unavailable."); }));
  await requireOperator(mission(record));
  return record;
}

export async function registry() {
  const root = await directory();
  const user = await requireOperator();
  const files = await readdir(root).catch((e: NodeJS.ErrnoException) => {
    if (e.code === "ENOENT") return [];
    throw e;
  });
  const cases: Case[] = [], runs: Run[] = [];
  for (const file of files.filter(f => f.endsWith(".json"))) {
    const item: Case | Run = JSON.parse(await readFile(path.join(root, file), "utf8"));
    if (!user.operate.has(mission(item))) continue;
    if ("test" in item) runs.push(item);
    else cases.push(item);
  }
  return { cases, runs: runs.sort((a,b) => b.started.localeCompare(a.started)) };
}

// Read only a coordinator-exported aggregate. Never enumerate private packets.
export async function claimSummary() {
  try {
    const data = await readFile(path.join(await directory(), "claims", "summary.json"), "utf8");
    return claimReport.parse(JSON.parse(data));
  } catch (error) {
    return (error as NodeJS.ErrnoException)?.code === "ENOENT" ? null : "invalid";
  }
}
