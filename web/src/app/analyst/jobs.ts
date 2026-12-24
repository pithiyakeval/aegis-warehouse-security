"use server";

import { z } from "zod";
import { INVESTIGATION_ID, isMissionId, MAX_QUESTION_CHARS } from "@/lib/analyst";
import { analystCall, apiPath } from "@/server/api/client";
import { Conversation } from "@/server/api/schemas";

const mission = z.string().refine(isMissionId);
const id = z.string().regex(INVESTIGATION_ID);
const inputSchema = z.discriminatedUnion("action", [
  z.strictObject({
    action: z.literal("submit"), missionId: mission, requestKey: z.uuid(),
    question: z.string().trim().min(1).max(MAX_QUESTION_CHARS), conversation: Conversation.nullable(),
  }),
  z.strictObject({ action: z.enum(["status", "cancel"]), missionId: mission, investigationId: id }),
]);
const summary = z.object({
  investigation_id: id, created: z.number(), attempts: z.number(),
  status: z.enum(["queued", "running", "recovering", "completed", "failed", "cancelled", "expired"]),
});
const job = summary.extend({
  deadline: z.number(), expires_at: z.number(), lease_until: z.number().nullable(),
  progress: z.object({
    retry_at: z.number().optional(), question: z.string(), models: z.number(), evidence: z.number(),
    tools: z.array(z.object({ name: z.string(), ok: z.boolean(), count: z.number() })),
    preview: z.array(z.object({ id: z.string(), summary: z.string() })).max(3),
  }).optional(),
});

export type Job = z.infer<typeof job>;
export type JobSummary = z.infer<typeof summary>;
export type JobResult = { ok: true; job: Job } | { ok: false; status: number | null; retry: number | null };

export async function investigationJob(input: unknown): Promise<JobResult> {
  const parsed = inputSchema.safeParse(input);
  const invalid = { ok: false, status: 400, retry: null } as const;
  if (!parsed.success) return invalid;
  const data = parsed.data;
  if (data.action === "submit" && data.conversation && data.conversation.mission_id !== data.missionId) return invalid;
  const result = data.action === "submit"
    ? await analystCall("POST", apiPath`/missions/${data.missionId}/analyst/jobs`, job,
        { question: data.question, conversation: data.conversation }, data.requestKey)
    : data.action === "cancel"
    ? await analystCall("POST", apiPath`/missions/${data.missionId}/analyst/jobs/${data.investigationId}/cancel`, job)
    : await analystCall("GET", apiPath`/missions/${data.missionId}/analyst/jobs/${data.investigationId}`, job);
  if (!result.ok) return { ok: false, status: result.status, retry: result.retryAfterSeconds };
  if (data.action !== "submit" && result.data.investigation_id !== data.investigationId) return invalid;
  return { ok: true, job: result.data };
}

export async function outstandingJobs(missionId: string): Promise<JobSummary[] | null> {
  if (!mission.safeParse(missionId).success) return null;
  const result = await analystCall("GET", apiPath`/missions/${missionId}/analyst/jobs`, z.array(summary));
  return result.ok ? result.data : null;
}
