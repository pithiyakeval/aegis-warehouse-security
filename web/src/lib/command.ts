import { LEVEL_RANK } from "@/lib/incidents";
import { compareSiteTime, siteSeconds } from "@/lib/time";
import { LEVELS, type Level } from "@/lib/vocabulary";
import type { Frame, IncidentListItem, MissionEvent, Notification, RuleHit, Telemetry } from "@/server/api/schemas";

/**
 * The Command Centre's view model: filters and summaries over one stored mission. Presentation only.
 * Severity, incidents, hits and notifications are what the analysis stored; nothing is re-decided
 * here.
 */

export const FOCUS_KINDS = ["frames", "detections", "hits", "incidents", "open", "notifications"] as const;
export type FocusKind = (typeof FOCUS_KINDS)[number];

export interface CommandFilter {
  focus: FocusKind;
  levels: Level[];
  zones: string[];
}

export const DEFAULT_FILTER: CommandFilter = { focus: "incidents", levels: [], zones: [] };

export function isNarrowed(f: CommandFilter): boolean {
  return f.levels.length > 0 || f.zones.length > 0;
}

/** The data a Command Centre renders: one mission's records, already read from the API. */
export interface CommandData {
  frames: Frame[];
  telemetry: Telemetry[];
  incidents: IncidentListItem[];
  events: MissionEvent[];
  hits: RuleHit[];
  notifications: Notification[];
}

const maxLevel = (levels: Level[]): Level | null =>
  levels.reduce<Level | null>((top, l) => (top === null || LEVEL_RANK[l] > LEVEL_RANK[top] ? l : top), null);

/** The highest level of the rule hits stored for each frame. Frames without a hit are absent. */
export function frameLevels(hits: RuleHit[]): Map<string, Level> {
  const byFrame = new Map<string, Level[]>();
  for (const hit of hits) {
    if (!isLevel(hit.level)) continue;
    byFrame.set(hit.frame_id, [...(byFrame.get(hit.frame_id) ?? []), hit.level]);
  }
  return new Map([...byFrame].map(([frame, levels]) => [frame, maxLevel(levels)!]));
}

function isLevel(value: string): value is Level {
  return (LEVELS as readonly string[]).includes(value);
}

/** Detections come from the event history: the frame among an event's references gives its place. */
export function detectionEvents(data: CommandData): { event: MissionEvent; frame: Frame | null }[] {
  const frames = new Map(data.frames.map((f) => [f.frame_id, f]));
  return data.events
    .filter((e) => e.kind === "DETECTION")
    .map((event) => ({ event, frame: event.refs.map((r) => frames.get(r)).find(Boolean) ?? null }));
}

/**
 * The telemetry record stored with each frame: the frame's own reference when it has one, otherwise
 * the record its FRAME event cites (the stored frame-to-telemetry correlation).
 */
export function frameTelemetry(data: CommandData): Map<string, Telemetry> {
  const byId = new Map(data.telemetry.map((t) => [t.telemetry_id, t]));
  const linked = new Map<string, Telemetry>();
  for (const e of data.events) {
    if (e.kind !== "FRAME") continue;
    const t = e.refs.map((r) => byId.get(r)).find(Boolean);
    if (t) linked.set(e.subject_id, t);
  }
  for (const f of data.frames) {
    const t = f.telemetry_reference ? byId.get(f.telemetry_reference) : undefined;
    if (t) linked.set(f.frame_id, t);
  }
  return linked;
}

export interface ZoneSummary {
  id: string;
  frames: number;
  incidents: number;
  maxLevel: Level | null;
  /** The zone of the mission's last logged position or frame: not a live position. */
  lastLogged: boolean;
}

/** Every zone named by a frame, an incident or telemetry, in name order. */
export function zoneSummaries(data: CommandData): ZoneSummary[] {
  const ids = new Set<string>();
  for (const f of data.frames) if (f.location_id) ids.add(f.location_id);
  for (const i of data.incidents) ids.add(i.location);
  for (const t of data.telemetry) if (t.location_id) ids.add(t.location_id);
  const last = lastLogged(data);
  return [...ids].sort().map((id) => {
    const incidents = data.incidents.filter((i) => i.location === id);
    return {
      id,
      frames: data.frames.filter((f) => f.location_id === id).length,
      incidents: incidents.length,
      maxLevel: maxLevel(incidents.map((i) => i.level)),
      lastLogged: last?.zone === id,
    };
  });
}

export interface LastLogged {
  zone: string | null;
  at: string;
  altitude: number | null;
  battery: number | null;
  frameAt: string | null;
}

/** The drone's last stored state: the latest telemetry record, and the latest frame time. */
export function lastLogged(data: CommandData): LastLogged | null {
  const t = [...data.telemetry].sort((a, b) => compareSiteTime(a.timestamp, b.timestamp) || a.sequence - b.sequence).at(-1);
  const f = [...data.frames].sort((a, b) => compareSiteTime(a.timestamp, b.timestamp)).at(-1);
  if (!t && !f) return null;
  return {
    zone: t?.location_id ?? f?.location_id ?? null,
    at: t?.timestamp ?? f!.timestamp,
    altitude: t?.altitude_m ?? null,
    battery: t?.battery_pct ?? null,
    frameAt: f?.timestamp ?? null,
  };
}

export function levelCounts(incidents: IncidentListItem[]): Record<Level, number> {
  const counts = { CRITICAL: 0, HIGH: 0, MEDIUM: 0, LOW: 0 } satisfies Record<Level, number>;
  for (const i of incidents) counts[i.level] += 1;
  return counts;
}

// ------------------------------------------------------------------ filtering

const zoneOk = (f: CommandFilter, zone: string | null) => f.zones.length === 0 || (zone !== null && f.zones.includes(zone));
const levelOk = (f: CommandFilter, level: string | null | undefined) =>
  f.levels.length === 0 || (level != null && isLevel(level) && f.levels.includes(level));

export function filterIncidents(data: CommandData, f: CommandFilter, onlyOpen = false): IncidentListItem[] {
  return data.incidents.filter(
    (i) => (!onlyOpen || i.auto_status === "OPEN") && levelOk(f, i.level) && zoneOk(f, i.location),
  );
}

export function filterFrames(data: CommandData, f: CommandFilter, levels = frameLevels(data.hits)): Frame[] {
  return data.frames.filter((fr) => levelOk(f, levels.get(fr.frame_id)) && zoneOk(f, fr.location_id));
}

export function filterHits(data: CommandData, f: CommandFilter): RuleHit[] {
  return data.hits.filter((h) => levelOk(f, h.level) && zoneOk(f, h.location));
}

export function filterNotifications(data: CommandData, f: CommandFilter): Notification[] {
  const zoneOf = new Map(data.incidents.map((i) => [i.incident_id, i.location]));
  return data.notifications.filter((n) => levelOk(f, n.level) && zoneOk(f, zoneOf.get(n.incident_id) ?? null));
}

export function filterDetections(data: CommandData, f: CommandFilter, levels = frameLevels(data.hits)) {
  return detectionEvents(data).filter(
    ({ frame }) => levelOk(f, frame ? levels.get(frame.frame_id) : null) && zoneOk(f, frame?.location_id ?? null),
  );
}

// ------------------------------------------------------------------ URL

export function filterFromParams(params: URLSearchParams): CommandFilter {
  const focus = params.get("focus");
  return {
    focus: (FOCUS_KINDS as readonly string[]).includes(focus ?? "") ? (focus as FocusKind) : DEFAULT_FILTER.focus,
    levels: (params.get("level") ?? "").split(",").filter(isLevel),
    zones: (params.get("zone") ?? "")
      .split(",")
      .map((z) => z.trim().slice(0, 80))
      .filter(Boolean)
      .slice(0, 20),
  };
}

/** Writes the filter into `params`, keeping anything else (such as the selected mission). */
export function filterIntoParams(f: CommandFilter, params: URLSearchParams): URLSearchParams {
  const next = new URLSearchParams(params);
  for (const key of ["focus", "level", "zone"]) next.delete(key);
  if (f.focus !== DEFAULT_FILTER.focus) next.set("focus", f.focus);
  if (f.levels.length) next.set("level", f.levels.join(","));
  if (f.zones.length) next.set("zone", f.zones.join(","));
  return next;
}

// ------------------------------------------------------------------ rules that fired

export interface RuleSummary {
  ruleId: number;
  name: string;
  hits: number;
  /** The highest level among this rule's hits (as stored). */
  level: Level;
  frames: number;
  zones: string[];
}

/** Rule hits grouped by the rule that produced them: most hits first, then highest level. */
export function ruleSummaries(hits: RuleHit[]): RuleSummary[] {
  const byRule = new Map<number, RuleHit[]>();
  for (const h of hits) byRule.set(h.rule_id, [...(byRule.get(h.rule_id) ?? []), h]);
  return [...byRule.entries()]
    .map(([ruleId, list]) => ({
      ruleId,
      name: list[0]!.rule_name,
      hits: list.length,
      level: maxLevel(list.map((h) => h.level))!,
      frames: new Set(list.map((h) => h.frame_id)).size,
      zones: [...new Set(list.map((h) => h.location))].sort(),
    }))
    .sort((a, b) => b.hits - a.hits || LEVEL_RANK[b.level] - LEVEL_RANK[a.level] || a.ruleId - b.ruleId);
}

// ------------------------------------------------------------------ telemetry series

export interface TelemetryPoint {
  id: string;
  /** Site-local seconds (arithmetic only, see siteSeconds). */
  t: number;
  at: string;
  battery: number | null;
  altitude: number | null;
  speed: number | null;
  heading: number | null;
  zone: string | null;
}

/** Stored telemetry in time order, with a readable time. Records without one are left out. */
export function telemetrySeries(telemetry: Telemetry[]): TelemetryPoint[] {
  return telemetry
    .map((r) => ({ r, t: siteSeconds(r.timestamp) }))
    .filter((x): x is { r: Telemetry; t: number } => x.t !== null)
    .sort((a, b) => a.t - b.t || a.r.sequence - b.r.sequence)
    .map(({ r, t }) => ({
      id: r.telemetry_id,
      t,
      at: r.timestamp,
      battery: r.battery_pct,
      altitude: r.altitude_m,
      speed: r.speed_mps,
      heading: r.heading_deg,
      zone: r.location_id,
    }));
}

/** The point nearest to `t` (the series must be in time order). */
export function nearestPoint(series: TelemetryPoint[], t: number): TelemetryPoint | null {
  let best: TelemetryPoint | null = null;
  for (const p of series) if (best === null || Math.abs(p.t - t) < Math.abs(best.t - t)) best = p;
  return best;
}

// ------------------------------------------------------------------ the mission log

export const EVENT_KINDS = [
  "MISSION_STARTED",
  "FRAME",
  "DETECTION",
  "RULE_HIT",
  "INCIDENT_OPENED",
  "NOTIFICATION",
  "INCIDENT_CLOSED",
  "REVIEW_ACTION",
  "MISSION_COMPLETED",
  "MISSION_FAILED",
] as const satisfies readonly MissionEvent["kind"][];

export const EVENT_LABEL: Record<MissionEvent["kind"], string> = {
  MISSION_STARTED: "Mission started",
  FRAME: "Frame",
  DETECTION: "Detection",
  RULE_HIT: "Rule hit",
  INCIDENT_OPENED: "Incident opened",
  NOTIFICATION: "Notification",
  INCIDENT_CLOSED: "Incident closed",
  REVIEW_ACTION: "Review action",
  MISSION_COMPLETED: "Mission completed",
  MISSION_FAILED: "Mission failed",
};

/** How many events of each kind; kinds with none are left out, in EVENT_KINDS order. */
export function eventKindCounts(events: MissionEvent[]): { kind: MissionEvent["kind"]; count: number }[] {
  return EVENT_KINDS.map((kind) => ({ kind, count: events.filter((e) => e.kind === kind).length })).filter((k) => k.count > 0);
}

/**
 * Events of the chosen kinds, in the order the API served them, which is causal order (site time,
 * then kind, then `sequence`, a tie-breaker only). Never re-sorted here.
 */
export function orderedEvents(events: MissionEvent[], kinds: readonly MissionEvent["kind"][] = []): MissionEvent[] {
  return events.filter((e) => kinds.length === 0 || kinds.includes(e.kind));
}

// ------------------------------------------------------------------ the fleet

export interface FleetMissionSummary {
  id: string;
  incidents: number;
  open: number;
  awaiting: number;
  levels: Record<Level, number>;
  top: Level | null;
}

/** Per mission: incident counts by level, open (automatic status) and awaiting a first review. */
export function fleetSummaries(missionIds: string[], incidents: IncidentListItem[]): FleetMissionSummary[] {
  return missionIds.map((id) => {
    const mine = incidents.filter((i) => i.mission_id === id);
    return {
      id,
      incidents: mine.length,
      open: mine.filter((i) => i.auto_status === "OPEN").length,
      awaiting: mine.filter((i) => i.review_status === "NEW").length,
      levels: levelCounts(mine),
      top: maxLevel(mine.map((i) => i.level)),
    };
  });
}
