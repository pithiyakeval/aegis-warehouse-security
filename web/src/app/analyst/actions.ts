"use server";

import { z } from "zod";

import { analystCall, type ApiFailure, apiPath } from "@/server/api/client";
import { AgentResponse, type AnalystAnswer, AnalystAnswer as AnswerSchema, Conversation } from "@/server/api/schemas";
import { INVESTIGATION_ID, isMissionId, MAX_QUESTION_CHARS } from "@/lib/analyst";

/**
 * The AI analyst's two actions. Each runs on the server, validates what the browser sent, and calls
 * the API via analystCall. That server-only boundary reauthenticates the current user, checks
 * the mission grant and restricts the operator credential to Analyst routes. Next.js checks
 * that a Server Action comes from this site's own pages. The browser receives the API's answer or
 * its failure, never a key, an address or a configuration detail.
 */

export interface AnalystFailureView {
  kind: ApiFailure["kind"];
  status: number | null;
  code: string | null;
  message: string;
  requestId: string | null;
  retryAfterSeconds: number | null;
  /** Interrupted after tools ran: the investigation's ID and whether the API kept it for resumption. */
  investigationId: string | null;
  resumable: boolean;
  /** The work so far (stored evidence and trace, no interpretation), when the API returned it. */
  partial: AgentResponse | null;
}

export type AnalystResult =
  | { ok: true; answer: AnalystAnswer; requestId: string | null }
  | { ok: false; failure: AnalystFailureView };

const Ask = z
  .object({
    missionId: z.string().refine(isMissionId),
    question: z.string().trim().min(1).max(MAX_QUESTION_CHARS),
    conversation: Conversation.nullable(),
  })
  .strict();

const Resume = z
  .object({ missionId: z.string().refine(isMissionId), investigationId: z.string().regex(INVESTIGATION_ID) })
  .strict();

const Interrupted = z.object({
  stored: z.boolean().optional(),
  session_only: z.boolean().optional(),
  investigation_id: z.string().regex(INVESTIGATION_ID).optional(),
  resumable: z.boolean().optional(),
  partial_response: AgentResponse.nullable().optional(),
});

function invalid(message: string): AnalystResult {
  return {
    ok: false,
    failure: {
      kind: "invalid_request",
      status: null,
      code: null,
      message,
      requestId: null,
      retryAfterSeconds: null,
      investigationId: null,
      resumable: false,
      partial: null,
    },
  };
}

function view(failure: ApiFailure): AnalystResult {
  const kept = Interrupted.safeParse(failure.details ?? {});
  const details = kept.success ? kept.data : {};
  return {
    ok: false,
    failure: {
      kind: failure.kind,
      status: failure.status,
      code: failure.code,
      // A configuration problem is named in general terms only: its detail names server settings.
      message:
        failure.kind === "unconfigured"
          ? "This frontend's server is not configured for the AI analyst."
          : details.stored === false && !details.session_only
            ? "The investigation could not be saved. Start a new question."
            : failure.message,
      requestId: failure.requestId,
      retryAfterSeconds: failure.retryAfterSeconds,
      investigationId: details.investigation_id ?? null,
      resumable: details.resumable ?? false,
      partial: details.partial_response ?? null,
    },
  };
}

export async function askAnalyst(input: unknown): Promise<AnalystResult> {
  const parsed = Ask.safeParse(input);
  if (!parsed.success) return invalid("The question could not be sent: it is empty, too long or malformed.");
  const { missionId, question, conversation } = parsed.data;
  if (conversation && conversation.mission_id !== missionId) {
    return invalid("A follow-up must stay on the mission its conversation started on.");
  }
  const result = await analystCall("POST", apiPath`/missions/${missionId}/analyst/questions`, AnswerSchema, {
    question,
    ...(conversation ? { conversation } : {}),
  });
  return result.ok ? { ok: true, answer: result.data, requestId: result.requestId } : view(result);
}

export async function resumeInvestigation(input: unknown): Promise<AnalystResult> {
  const parsed = Resume.safeParse(input);
  if (!parsed.success) return invalid("That investigation cannot be resumed: its ID is malformed.");
  const { missionId, investigationId } = parsed.data;
  const result = await analystCall(
    "POST",
    apiPath`/missions/${missionId}/analyst/investigations/${investigationId}/resume`,
    AnswerSchema,
  );
  return result.ok ? { ok: true, answer: result.data, requestId: result.requestId } : view(result);
}

const SavedSummary = z.object({
  investigation_id: z.string().regex(INVESTIGATION_ID),
  question: z.string(), status: z.enum(["COMPLETE", "INTERRUPTED", "NO_VALID_ANSWER"]),
  saved_at: z.number(), expires_at: z.number(),
});
export type SavedSummary = z.infer<typeof SavedSummary>;

export async function savedInvestigations(missionId: string): Promise<SavedSummary[] | null> {
  if (!z.string().refine(isMissionId).safeParse(missionId).success) return null;
  const result = await analystCall("GET", apiPath`/missions/${missionId}/analyst/investigations`, z.array(SavedSummary));
  return result.ok ? result.data : null;
}

export async function openInvestigation(input: unknown): Promise<AnalystAnswer | null> {
  const parsed = Resume.safeParse(input);
  if (!parsed.success) return null;
  const { missionId, investigationId } = parsed.data;
  const result = await analystCall("GET",
    apiPath`/missions/${missionId}/analyst/investigations/${investigationId}`, AnswerSchema);
  if (!result.ok || (!result.data.stored && !result.data.session_only) || result.data.response.investigation_id !== investigationId ||
      result.data.response.mission_id !== missionId || result.data.conversation.mission_id !== missionId) return null;
  return result.data;
}
