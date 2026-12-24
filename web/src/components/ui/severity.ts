import type { Level } from "@/lib/vocabulary";

/** Severity colours as utility classes and raw values (for SVG and inline glows). Never used alone: pair with the level's glyph or word. */
export const LEVEL_TEXT: Record<Level, string> = {
  CRITICAL: "text-sev-critical",
  HIGH: "text-sev-high",
  MEDIUM: "text-sev-medium",
  LOW: "text-sev-low",
};

export const LEVEL_FILL: Record<Level, string> = {
  CRITICAL: "bg-sev-critical",
  HIGH: "bg-sev-high",
  MEDIUM: "bg-sev-medium",
  LOW: "bg-sev-low",
};

/**
 * Mark colours (dots, arcs, bars, glows), stepped for the dark surface #141518 and checked with the
 * dataviz palette validator: adjacent levels clear CVD ΔE 13 and normal-vision ΔE 18, HIGH↔CRITICAL
 * ΔE 17 / 19.8. Not every pair separates by colour alone (no four warm hues do), so plotted marks
 * also differ by shape (LevelMark) and text always carries the level's word. Text uses LEVEL_TEXT.
 */
export const LEVEL_HEX: Record<Level, string> = {
  CRITICAL: "#cf2f4c",
  HIGH: "#f0873a",
  MEDIUM: "#e6d460",
  LOW: "#8c9aab",
};

/** Frames without a rule hit: recessive on purpose (below 3:1), always with a label or tooltip. */
export const NORMAL_HEX = "#5b626c";

export const LEVEL_NOUN: Record<Level, string> = {
  CRITICAL: "critical",
  HIGH: "high",
  MEDIUM: "medium",
  LOW: "low",
};
