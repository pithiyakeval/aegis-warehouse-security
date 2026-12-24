import { compareSiteTime } from "@/lib/time";
import { LEVELS, type Level, REVIEW_STATUSES, type ReviewStatus } from "@/lib/vocabulary";
import type { IncidentDossier, IncidentListItem } from "@/server/api/schemas";

/**
 * Presentation helpers for Incident Intelligence: ordering, filtering and counting what the API
 * served. No rule, level or review decision is made here; those stay in the Python backend.
 */

export const LEVEL_RANK: Record<Level, number> = { CRITICAL: 4, HIGH: 3, MEDIUM: 2, LOW: 1 };

/** Queue order (as in the Streamlit queue): review NEW first, then severity, then most recently opened. */
export function compareQueue(a: IncidentListItem, b: IncidentListItem): number {
  const fresh = Number(b.review_status === "NEW") - Number(a.review_status === "NEW");
  if (fresh) return fresh;
  const level = LEVEL_RANK[b.level] - LEVEL_RANK[a.level];
  if (level) return level;
  const opened = compareSiteTime(b.opened_at, a.opened_at);
  if (opened) return opened;
  return a.incident_id.localeCompare(b.incident_id);
}

export interface QueueFilter {
  text: string;
  levels: Level[];
  review: ReviewStatus | null;
  mission: string | null;
  auto: "OPEN" | "CLOSED" | null;
}

export const EMPTY_FILTER: QueueFilter = { text: "", levels: [], review: null, mission: null, auto: null };

export function isFiltered(f: QueueFilter): boolean {
  return Boolean(f.text.trim() || f.levels.length || f.review || f.mission || f.auto);
}

export function matchesFilter(row: IncidentListItem, f: QueueFilter): boolean {
  if (f.levels.length && !f.levels.includes(row.level)) return false;
  if (f.review && row.review_status !== f.review) return false;
  if (f.mission && row.mission_id !== f.mission) return false;
  if (f.auto && row.auto_status !== f.auto) return false;
  const text = f.text.trim().toLowerCase();
  if (text) {
    const haystack = [row.incident_id, row.title, row.reason, row.location, row.mission_id].join(" ").toLowerCase();
    if (!text.split(/\s+/).every((word) => haystack.includes(word))) return false;
  }
  return true;
}

/** Reads a filter from URL search parameters, ignoring anything that is not a known value. */
export function filterFromParams(params: URLSearchParams): QueueFilter {
  const levels = (params.get("level") ?? "")
    .split(",")
    .filter((v): v is Level => (LEVELS as readonly string[]).includes(v));
  const review = params.get("review");
  const auto = params.get("auto");
  return {
    text: (params.get("q") ?? "").slice(0, 200),
    levels,
    review: (REVIEW_STATUSES as readonly string[]).includes(review ?? "") ? (review as ReviewStatus) : null,
    mission: params.get("mission")?.slice(0, 120) || null,
    auto: auto === "OPEN" || auto === "CLOSED" ? auto : null,
  };
}

export function filterToParams(f: QueueFilter): URLSearchParams {
  const params = new URLSearchParams();
  if (f.text.trim()) params.set("q", f.text.trim());
  if (f.levels.length) params.set("level", f.levels.join(","));
  if (f.review) params.set("review", f.review);
  if (f.mission) params.set("mission", f.mission);
  if (f.auto) params.set("auto", f.auto);
  return params;
}

export interface QueueSummary {
  total: number;
  missions: number;
  awaitingReview: number;
  open: number;
  byLevel: Record<Level, number>;
}

export function summarise(rows: IncidentListItem[]): QueueSummary {
  const byLevel: Record<Level, number> = { CRITICAL: 0, HIGH: 0, MEDIUM: 0, LOW: 0 };
  for (const row of rows) byLevel[row.level] += 1;
  return {
    total: rows.length,
    missions: new Set(rows.map((r) => r.mission_id)).size,
    awaitingReview: rows.filter((r) => r.review_status === "NEW").length,
    open: rows.filter((r) => r.auto_status === "OPEN").length,
    byLevel,
  };
}

// ---------------------------------------------------------------- dossier timeline

export type TimelineKind = "OPENED" | "RULE_HIT" | "NOTIFICATION" | "LAST_SEEN" | "CLOSED";

export interface TimelineEntry {
  at: string; // site-local
  kind: TimelineKind;
  subjectId: string;
  level: Level | null;
  title: string;
  detail: string;
  frameId: string | null;
}

const KIND_ORDER: Record<TimelineKind, number> = { OPENED: 0, RULE_HIT: 1, NOTIFICATION: 2, LAST_SEEN: 3, CLOSED: 4 };

/** The incident's own stored events in site time. Review actions (UTC) are listed under Review. */
export function dossierTimeline(d: IncidentDossier): TimelineEntry[] {
  const i = d.incident;
  const entries: TimelineEntry[] = [
    {
      at: i.opened_at,
      kind: "OPENED",
      subjectId: i.incident_id,
      level: i.level,
      title: "Incident opened",
      detail: `${i.title} · ${i.location}`,
      frameId: null,
    },
    ...d.hits.map((h) => ({
      at: h.timestamp,
      kind: "RULE_HIT" as const,
      subjectId: h.hit_id,
      level: h.level,
      title: `Rule ${h.rule_id} · ${h.rule_name}`,
      detail: h.reason,
      frameId: h.frame_id,
    })),
    ...d.notifications.map((n) => ({
      at: n.timestamp,
      kind: "NOTIFICATION" as const,
      subjectId: n.notification_id,
      level: n.level,
      title: `Notification · ${n.kind}`,
      detail: n.title,
      frameId: n.frame_id,
    })),
    {
      at: i.last_seen,
      kind: "LAST_SEEN",
      subjectId: i.incident_id,
      level: null,
      title: "Last supporting evidence",
      detail: "The latest rule hit linked to this incident.",
      frameId: null,
    },
  ];
  if (i.closed_at) {
    entries.push({
      at: i.closed_at,
      kind: "CLOSED",
      subjectId: i.incident_id,
      level: null,
      title: "Closed by the analysis",
      detail: "Automatic status, not a human review decision.",
      frameId: null,
    });
  }
  return entries.sort((a, b) => compareSiteTime(a.at, b.at) || KIND_ORDER[a.kind] - KIND_ORDER[b.kind]);
}
