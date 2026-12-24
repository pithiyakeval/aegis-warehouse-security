import { z } from "zod";

const count = z.number().int().nonnegative();
const rate = z.object({ count, total: count }).refine(r => r.count <= r.total);
const split = z.object({ false_accept: rate, false_reject: rate });
export const claimReport = z.object({
  benchmark: z.literal("claims-v1"),
  prompt: z.literal("analyst-v1"),
  verifier: z.string().regex(/^m3\+m4-[a-f0-9]{64}$/),
  gate: z.enum(["BLOCKED", "SPECIALIST_REQUIRED", "FAILED", "INSUFFICIENT_SAMPLE"]),
  improvement_allowed: z.literal(false),
  reviewers: count.max(2),
  paired: count.max(24),
  counts: z.object({ "held-out": z.literal(16), adversarial: z.literal(8) }),
  metrics: z.object({ "held-out": split, adversarial: split }).nullable(),
}).refine(r => r.metrics === null
  ? r.gate === "BLOCKED" || r.gate === "SPECIALIST_REQUIRED"
  : r.reviewers === 2 && r.paired === 24 && ["FAILED", "INSUFFICIENT_SAMPLE"].includes(r.gate));
