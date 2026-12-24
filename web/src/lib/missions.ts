import { compareSiteTime } from "@/lib/time";
import type { Mission, MissionStatus } from "@/server/api/schemas";

/**
 * Mission Control's view model: ordering, filtering and URL state over what the API served.
 * Presentation only. A mission's status, its correlation and every frame filter are decided by the
 * API; nothing is re-derived here.
 */

export const MISSION_STATUSES = ["PROCESSING", "COMPLETED", "FAILED", "CREATED"] as const satisfies readonly MissionStatus[];
export const MISSION_SOURCES = ["simulated", "recorded"] as const;
export type MissionSource = (typeof MISSION_SOURCES)[number];

export const MAX_ID_LENGTH = 200;
const MAX_TEXT = 200;

/** Most recent first; a mission never started sorts last; ties by ID. */
export function compareMissions(a: Mission, b: Mission): number {
  if (a.started_at && !b.started_at) return -1;
  if (!a.started_at && b.started_at) return 1;
  return compareSiteTime(b.started_at ?? "", a.started_at ?? "") || a.mission_id.localeCompare(b.mission_id);
}

// ------------------------------------------------------------------ the registry

export interface RegistryFilter {
  text: string;
  statuses: MissionStatus[];
  source: MissionSource | null;
}

export const EMPTY_REGISTRY_FILTER: RegistryFilter = { text: "", statuses: [], source: null };

export function isRegistryFiltered(f: RegistryFilter): boolean {
  return Boolean(f.text.trim() || f.statuses.length || f.source);
}

export function matchesRegistry(m: Mission, f: RegistryFilter): boolean {
  if (f.statuses.length && !f.statuses.includes(m.status)) return false;
  if (f.source && (m.simulated ? "simulated" : "recorded") !== f.source) return false;
  const text = f.text.trim().toLowerCase();
  if (text) {
    const haystack = [m.mission_id, m.mission_name, m.drone_id, m.source_id, m.property_id].join(" ").toLowerCase();
    if (!text.split(/\s+/).every((word) => haystack.includes(word))) return false;
  }
  return true;
}

/** Reads a registry filter from the URL, ignoring anything that is not a known value. */
export function registryFromParams(params: URLSearchParams): RegistryFilter {
  const statuses = (params.get("status") ?? "")
    .split(",")
    .filter((v): v is MissionStatus => (MISSION_STATUSES as readonly string[]).includes(v));
  const source = params.get("source");
  return {
    text: (params.get("q") ?? "").slice(0, MAX_TEXT),
    statuses: [...new Set(statuses)],
    source: (MISSION_SOURCES as readonly string[]).includes(source ?? "") ? (source as MissionSource) : null,
  };
}

export function registryToParams(f: RegistryFilter): URLSearchParams {
  const params = new URLSearchParams();
  if (f.text.trim()) params.set("q", f.text.trim());
  if (f.statuses.length) params.set("status", f.statuses.join(","));
  if (f.source) params.set("source", f.source);
  return params;
}

export interface RegistrySummary {
  total: number;
  byStatus: Record<MissionStatus, number>;
  simulated: number;
  recorded: number;
  frames: number;
}

export function summariseMissions(missions: Mission[]): RegistrySummary {
  const byStatus: Record<MissionStatus, number> = { CREATED: 0, PROCESSING: 0, COMPLETED: 0, FAILED: 0 };
  for (const m of missions) byStatus[m.status] += 1;
  return {
    total: missions.length,
    byStatus,
    simulated: missions.filter((m) => m.simulated).length,
    recorded: missions.filter((m) => !m.simulated).length,
    frames: missions.reduce((sum, m) => sum + m.frame_count, 0),
  };
}

/** "1 h 04 min", "12 min 30 s", "45 s": a stored duration in seconds, as text. */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds) || seconds < 0) return "—";
  const total = Math.round(seconds);
  const h = Math.floor(total / 3600);
  const min = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h) return `${h} h ${String(min).padStart(2, "0")} min`;
  if (min) return s ? `${min} min ${String(s).padStart(2, "0")} s` : `${min} min`;
  return `${s} s`;
}

// ------------------------------------------------------------------ frame search

/** Site-local time as `<input type="datetime-local">` writes it, and as the API reads it. */
const LOCAL_TIME = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?$/;
const MAX_LOCATION = 64;
const MAX_PAGE = 10_000;

export interface FrameSearch {
  q: string;
  location: string;
  from: string;
  to: string;
  page: number;
}

export const EMPTY_FRAME_SEARCH: FrameSearch = { q: "", location: "", from: "", to: "", page: 1 };

export function isFrameSearchFiltered(s: FrameSearch): boolean {
  return Boolean(s.q || s.location || s.from || s.to);
}

/**
 * Reads the frame search from URL parameters. A value that is not well formed is dropped and
 * reported, never sent to the API as typed. Whether a range makes sense is the API's call
 * (INVALID_TIME_RANGE), not this function's.
 */
export function frameSearchFromParams(params: Record<string, string | string[] | undefined>): {
  search: FrameSearch;
  ignored: string[];
} {
  const one = (name: string) => {
    const v = params[name];
    return (Array.isArray(v) ? v[0] : v)?.trim() ?? "";
  };
  const ignored: string[] = [];
  const q = one("q");
  const location = one("place");
  const from = one("from");
  const to = one("to");
  const pageText = one("page");

  const search: FrameSearch = { ...EMPTY_FRAME_SEARCH };
  if (q) {
    if (q.length <= MAX_TEXT) search.q = q;
    else ignored.push("the search text is longer than 200 characters");
  }
  if (location) {
    if (location.length <= MAX_LOCATION) search.location = location;
    else ignored.push("the place name is longer than 64 characters");
  }
  if (from) {
    if (LOCAL_TIME.test(from)) search.from = from;
    else ignored.push("the start time is not a date and time");
  }
  if (to) {
    if (LOCAL_TIME.test(to)) search.to = to;
    else ignored.push("the end time is not a date and time");
  }
  if (pageText) {
    const page = Number(pageText);
    if (Number.isInteger(page) && page >= 1 && page <= MAX_PAGE) search.page = page;
    else ignored.push("the page number is not valid");
  }
  return { search, ignored };
}

export function frameSearchToParams(s: FrameSearch, params = new URLSearchParams()): URLSearchParams {
  for (const name of ["q", "place", "from", "to", "page", "frame"]) params.delete(name);
  if (s.q) params.set("q", s.q);
  if (s.location) params.set("place", s.location);
  if (s.from) params.set("from", s.from);
  if (s.to) params.set("to", s.to);
  if (s.page > 1) params.set("page", String(s.page));
  return params;
}

/** A frame ID from the URL, or null when absent or not plausible. The API decides if it exists. */
export function frameIdFromParams(params: Record<string, string | string[] | undefined>): string | null {
  const v = params.frame;
  const id = (Array.isArray(v) ? v[0] : v)?.trim() ?? "";
  return id && id.length <= MAX_ID_LENGTH ? id : null;
}

/** Every place named by a mission's frames or telemetry, sorted. */
export function placesOf(records: { location_id: string | null }[]): string[] {
  return [...new Set(records.map((r) => r.location_id).filter((p): p is string => Boolean(p)))].sort();
}
