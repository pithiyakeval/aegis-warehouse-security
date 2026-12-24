import "server-only";

import { cache } from "react";
import type { z } from "zod";

import { type EvidenceSearch, registryApiQuery } from "@/lib/evidence";
import { type ApiFailure, type ApiResult, apiGet, apiPath } from "@/server/api/client";
import {
  CorrelatedFramePage,
  EventPage,
  type EvidenceEntry,
  EvidenceItem,
  EvidencePage,
  FleetIncidentPage,
  type Frame,
  FrameEvidence,
  FramePage,
  Health,
  IncidentDossier,
  type IncidentListItem,
  IncidentPage,
  type Mission,
  MissionAnalysis,
  MissionDetail,
  type MissionEvent,
  MissionPage,
  Review,
  type Notification,
  type RuleHit,
  type Telemetry,
  TelemetryPage,
} from "@/server/api/schemas";

/**
 * Read operations on the AEGIS API used by the workspaces.
 *
 * Single reads are wrapped in React `cache`, so a render that asks twice (layout and page) makes
 * one request. Fleet incidents come from one batched GET /incidents; fleet telemetry and an older
 * API without that endpoint still fan out per mission. Reads stay request-local to prevent cross-user reuse.
 */

const PAGE_SIZE = 100; // the API maximum
const MAX_PAGES = 50; // a guard against a pagination bug turning into an unbounded loop
const MISSION_CONCURRENCY = 4; // per-request fan-out, kept well under the API's per-key rate limit

export const getHealth = cache(() => apiGet("/health", Health, { authenticated: false }));

async function allPages<T>(
  load: (page: number) => Promise<ApiResult<{ items: T[]; pagination: { total_pages: number } }>>,
): Promise<ApiResult<T[]>> {
  const items: T[] = [];
  let requestId: string | null = null;
  for (let page = 1; page <= MAX_PAGES; page += 1) {
    const result = await load(page);
    if (!result.ok) return result;
    requestId ??= result.requestId;
    items.push(...result.data.items);
    if (page >= result.data.pagination.total_pages) break;
  }
  return { ok: true, data: items, requestId };
}

type PageSchema = z.ZodType<{ items: unknown[]; pagination: { total_pages: number } }>;

/** Every page of a paginated list, validated against its page schema. */
function everyPage<S extends PageSchema>(path: string, schema: S): Promise<ApiResult<z.infer<S>["items"]>> {
  return allPages((page) => apiGet(path, schema, { query: { page, page_size: PAGE_SIZE } }));
}

/** Runs `task` for every mission, a few at a time; failures are collected, never dropped. */
async function perMission<T>(
  missions: Mission[],
  task: (mission: Mission) => Promise<ApiResult<T[]>>,
): Promise<{ byMission: Map<string, T[]>; failures: MissionFailure[] }> {
  const byMission = new Map<string, T[]>();
  const failures: MissionFailure[] = [];
  const queue = [...missions];
  const worker = async () => {
    for (let mission = queue.shift(); mission; mission = queue.shift()) {
      const result = await task(mission);
      if (result.ok) byMission.set(mission.mission_id, result.data);
      else failures.push({ mission, failure: result });
    }
  };
  await Promise.all(Array.from({ length: MISSION_CONCURRENCY }, worker));
  failures.sort((a, b) => a.mission.mission_id.localeCompare(b.mission.mission_id));
  return { byMission, failures };
}

export const getMissions = cache(() =>
  allPages<Mission>((page) => apiGet("/missions", MissionPage, { query: { page, page_size: PAGE_SIZE } })),
);

export interface MissionFailure {
  mission: Mission;
  failure: ApiFailure;
}

export interface FleetIncidents {
  missions: Mission[];
  incidents: IncidentListItem[];
  /** Missions whose incidents could not be read: shown to the operator, never silently dropped. */
  failures: MissionFailure[];
  /** True when the API read only its most recent missions (a fixed cap): older incidents are missing. */
  missionsTruncated: boolean;
  /** `fleet`: one batched GET /incidents. `per-mission`: an older API without it, read mission by mission. */
  source: "fleet" | "per-mission";
  /** When this read was made (UTC, ISO 8601). */
  fetchedAt: string;
}

export interface FleetTelemetry {
  /** Stored telemetry per mission ID, in the API's order. */
  byMission: Record<string, Telemetry[]>;
  failures: MissionFailure[];
}

/** Every page of GET /incidents, or the API's failure. `truncated` is read from the first page. */
async function readFleetIncidentList(): Promise<ApiResult<{ incidents: IncidentListItem[]; truncated: boolean }>> {
  const incidents: IncidentListItem[] = [];
  let truncated = false;
  let requestId: string | null = null;
  for (let page = 1; page <= MAX_PAGES; page += 1) {
    const result = await apiGet("/incidents", FleetIncidentPage, { query: { page, page_size: PAGE_SIZE } });
    if (!result.ok) return result;
    requestId ??= result.requestId;
    truncated ||= result.data.missions_truncated;
    incidents.push(...result.data.items);
    if (page >= result.data.pagination.total_pages) break;
  }
  return { ok: true, data: { incidents, truncated }, requestId };
}

async function loadFleetIncidents(): Promise<ApiResult<FleetIncidents>> {
  const missions = await getMissions();
  if (!missions.ok) return missions;

  // One batched read when the API offers it (GET /incidents). An API without that endpoint answers
  // 404: then, and only then, read mission by mission as before.
  const fleet = await readFleetIncidentList();
  if (fleet.ok) {
    return {
      ok: true,
      data: {
        missions: missions.data,
        incidents: fleet.data.incidents,
        failures: [],
        missionsTruncated: fleet.data.truncated,
        source: "fleet",
        fetchedAt: new Date().toISOString(),
      },
      requestId: fleet.requestId,
    };
  }
  if (fleet.kind !== "not_found") return fleet;

  const { byMission, failures } = await perMission(missions.data, (mission) =>
    allPages<IncidentListItem>((page) =>
      apiGet(apiPath`/missions/${mission.mission_id}/incidents`, IncidentPage, {
        query: { page, page_size: PAGE_SIZE },
      }),
    ),
  );
  return {
    ok: true,
    data: {
      missions: missions.data,
      incidents: [...byMission.values()].flat(),
      failures,
      missionsTruncated: false,
      source: "per-mission",
      fetchedAt: new Date().toISOString(),
    },
    requestId: missions.requestId,
  };
}

async function loadFleetTelemetry(missions: Mission[]): Promise<FleetTelemetry> {
  const { byMission, failures } = await perMission(missions, (mission) =>
    allPages<Telemetry>((page) =>
      apiGet(apiPath`/missions/${mission.mission_id}/telemetry`, TelemetryPage, {
        query: { page, page_size: PAGE_SIZE },
      }),
    ),
  );
  return { byMission: Object.fromEntries(byMission), failures };
}

export const getFleetIncidents = cache(loadFleetIncidents);
export const getFleetTelemetry = cache(loadFleetTelemetry);

export const getIncidentDossier = cache((incidentId: string) =>
  apiGet(apiPath`/incidents/${incidentId}`, IncidentDossier),
);

/** Everything the Command Centre shows for one stored mission. */
export interface MissionPicture {
  mission: Mission;
  /** The stored analysis header (authoritative counts), or null when the mission was never analysed. */
  analysis: MissionAnalysis | null;
  frames: Frame[];
  telemetry: Telemetry[];
  incidents: IncidentListItem[];
  /** The mission's event history; detections are taken from here, verbatim. */
  events: MissionEvent[];
  /** Rule hits and notifications, read from each incident's dossier. */
  hits: RuleHit[];
  notifications: Notification[];
  /** Parts that could not be read: the page says what is missing instead of hiding it. */
  gaps: { part: string; failure: ApiFailure }[];
  fetchedAt: string;
}

const DOSSIER_CONCURRENCY = 4;

async function loadMissionPicture(mission: Mission): Promise<MissionPicture> {
  const id = mission.mission_id;
  const [analysis, frames, telemetry, incidents, events] = await Promise.all([
    apiGet(apiPath`/missions/${id}/analysis`, MissionAnalysis),
    everyPage(apiPath`/missions/${id}/frames`, FramePage),
    everyPage(apiPath`/missions/${id}/telemetry`, TelemetryPage),
    everyPage(apiPath`/missions/${id}/incidents`, IncidentPage),
    everyPage(apiPath`/missions/${id}/events`, EventPage),
  ]);

  const gaps: MissionPicture["gaps"] = [];
  const take = <T,>(part: string, result: ApiResult<T[]>): T[] => {
    if (result.ok) return result.data;
    gaps.push({ part, failure: result });
    return [];
  };
  if (!analysis.ok && analysis.kind !== "not_found") gaps.push({ part: "analysis", failure: analysis });
  const incidentList = take("incidents", incidents);

  const hits = new Map<string, RuleHit>();
  const notifications = new Map<string, Notification>();
  const queue = [...incidentList];
  const worker = async () => {
    for (let incident = queue.shift(); incident; incident = queue.shift()) {
      const dossier = await apiGet(apiPath`/incidents/${incident.incident_id}`, IncidentDossier);
      if (!dossier.ok) {
        gaps.push({ part: `dossier ${incident.incident_id}`, failure: dossier });
        continue;
      }
      for (const hit of dossier.data.hits) hits.set(hit.hit_id, hit);
      for (const n of dossier.data.notifications) notifications.set(n.notification_id, n);
    }
  };
  await Promise.all(Array.from({ length: DOSSIER_CONCURRENCY }, worker));

  return {
    mission,
    analysis: analysis.ok ? analysis.data : null,
    frames: take("frames", frames),
    telemetry: take("telemetry", telemetry),
    incidents: incidentList,
    events: take("events", events),
    hits: [...hits.values()],
    notifications: [...notifications.values()],
    gaps,
    fetchedAt: new Date().toISOString(),
  };
}

export const getMissionPicture = cache(loadMissionPicture);

/** GET /missions/{id}: the mission with its telemetry count and stored correlation summary. */
export const getMissionDetail = cache((missionId: string) => apiGet(apiPath`/missions/${missionId}`, MissionDetail));

/** The frame search Mission Control sends to GET /missions/{id}/frames; the API applies every filter. */
export interface FrameQuery {
  search?: string;
  location?: string;
  start_time?: string;
  end_time?: string;
  page: number;
}

export const FRAME_PAGE_SIZE = 25;

/** One page of a mission's frames with their stored telemetry correlation, filtered by the API. */
export const getMissionFrames = cache((missionId: string, query: FrameQuery) =>
  apiGet(apiPath`/missions/${missionId}/frames`, CorrelatedFramePage, {
    query: {
      page: query.page,
      page_size: FRAME_PAGE_SIZE,
      ...(query.search ? { search: query.search } : {}),
      ...(query.location ? { location: query.location } : {}),
      ...(query.start_time ? { start_time: query.start_time } : {}),
      ...(query.end_time ? { end_time: query.end_time } : {}),
    },
  }),
);

/** GET /frames/{id}/evidence: the stored frame, its detections, rule hits, incidents and notifications. */
export const getFrameEvidence = cache((frameId: string) => apiGet(apiPath`/frames/${frameId}/evidence`, FrameEvidence));

// ------------------------------------------------------------------ evidence laboratory

/** One page of GET /evidence (approved 2026-12-16): the API lists, filters, orders and pages. */
export const getEvidencePage = cache((search: EvidenceSearch) => apiGet("/evidence", EvidencePage, { query: registryApiQuery(search) }));

/** How many records are stored in all (one-row read of the unfiltered registry). */
export const getEvidenceTotal = cache(() => apiGet("/evidence", EvidencePage, { query: { page: 1, page_size: 1 } }));

/** GET /evidence/{id}: the stored record one evidence ID names, verbatim, with its links and provenance. */
export const resolveEvidence = cache((evidenceId: string) => apiGet(apiPath`/evidence/${evidenceId}`, EvidenceItem));

/**
 * The registry row of one resolved record: its stored times, summary and fingerprint coverage. Read
 * with the record's own kind and mission, and the ID as text; the row whose ID is exactly this one
 * is taken (null when the registry has none, e.g. an API older than the registry).
 */
export const getEvidenceEntry = cache(
  async (evidenceId: string, kind: EvidenceEntry["kind"], missionId: string | null): Promise<ApiResult<EvidenceEntry | null>> => {
    const result = await apiGet("/evidence", EvidencePage, {
      query: { page: 1, page_size: 100, kind: [kind], q: evidenceId, ...(missionId ? { mission_id: missionId } : {}) },
    });
    if (!result.ok) return result;
    return { ok: true, data: result.data.items.find((e) => e.evidence_id === evidenceId) ?? null, requestId: result.requestId };
  },
);

/** GET /incidents/{id}/review: the human review and its audit trail (read only). */
export const getIncidentReview = cache((incidentId: string) => apiGet(apiPath`/incidents/${incidentId}/review`, Review));
