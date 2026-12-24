/**
 * The API's enumerations, as served (no zod, so client components can import them cheaply).
 * `server/api/schemas.ts` builds its validators from these lists.
 */
export const LEVELS = ["CRITICAL", "HIGH", "MEDIUM", "LOW"] as const;
export type Level = (typeof LEVELS)[number];

export const REVIEW_STATUSES = ["NEW", "ACKNOWLEDGED", "INVESTIGATING", "RESOLVED", "FALSE_ALARM"] as const;
export type ReviewStatus = (typeof REVIEW_STATUSES)[number];

export const REVIEW_LABEL: Record<ReviewStatus, string> = {
  NEW: "New",
  ACKNOWLEDGED: "Acknowledged",
  INVESTIGATING: "Investigating",
  RESOLVED: "Resolved",
  FALSE_ALARM: "False alarm",
};

/** Severity is never shown by colour alone: each level has a glyph too. */
export const LEVEL_GLYPH: Record<Level, string> = { CRITICAL: "◆", HIGH: "▲", MEDIUM: "●", LOW: "○" };
