"use server";

import { requireOperator } from "@/server/identity";
import { randomUUID } from "node:crypto";
import { z } from "zod";
import { askAnalyst } from "../analyst/actions";
import { isMissionId } from "@/lib/analyst";
import { read, save } from "./store";
import { score, type Run } from "./rubric";

export async function registerCase(input: unknown) {
  const required = z.string().trim().min(1);
  const fields = z.object({
    dataset: required.max(80), missionId: required.refine(isMissionId),
    question: required.max(1000), expected: required.max(1000),
    ids: z.string().trim().max(2000), tools: z.string().trim().max(500)
  }).strict().parse(input);
  await requireOperator(fields.missionId);
  const item = { ...fields, id: randomUUID() };
  await save(item);
  return item;
}

export async function evaluate(caseId: string) {
  await requireOperator();
  const test = await read(z.uuid().parse(caseId));
  if ("test" in test) throw Error("Expected a case");
  await requireOperator(test.missionId);
  const run: Run = { test, id: randomUUID(), started: new Date().toISOString(),
    version: 2, elapsed: null, requestId: null, response: null, error: null, result: null };
  await save(run);
  const start = performance.now();
  try {
    const answer = await askAnalyst({ missionId: test.missionId, question: test.question, conversation: null });
    run.requestId = answer.ok ? answer.requestId : answer.failure.requestId;
    const r = answer.ok ? answer.answer.response : answer.failure.partial;
    if (r && r.mission_id !== test.missionId) run.error = "Mission mismatch";
    else {
      run.response = r;
      if (!answer.ok) run.error = [answer.failure.kind, answer.failure.status, answer.failure.code].filter(Boolean).join(" · ");
      else if (r?.status === "COMPLETE") run.result = score(test, r);
      else run.error = r?.status ?? "Empty response";
    }
  } catch {
    run.error = "Evaluation interrupted";
  }
  run.elapsed = Math.round(performance.now()-start);
  await save(run);
  return run;
}
