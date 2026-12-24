import type { Telemetry } from "@/server/api/schemas";

/**
 * Geometry for the Command Centre's site plot: stored telemetry positions drawn on a plain metric
 * grid, with no basemap and no map tiles.
 *
 * Positions (WGS 84) are projected to local metres with an equirectangular projection around the
 * site's mean latitude. That is accurate to well under a metre across a site a few hundred metres
 * wide. North is up. Nothing is interpolated or invented: a point without a position breaks the
 * track, and the gap stays visible.
 */

export interface PlotPoint {
  x: number;
  y: number;
}

export interface PlotTrack {
  missionId: string;
  /** Runs of consecutive positioned points; a point without a position ends a run. */
  segments: PlotPoint[][];
  /** Length of each segment in metres, for drawing the track in recorded order. */
  segmentLengths: number[];
  length: number;
  points: number;
  positioned: number;
  start: PlotPoint | null;
  end: PlotPoint | null;
  firstAt: string | null;
  lastAt: string | null;
  minBattery: number | null;
}

/** Where the drone was when it logged a zone: the mean of its positioned points in that zone. */
export interface PlotZone {
  id: string;
  x: number;
  y: number;
  samples: number;
}

/** The projection used by a plot, to place other positioned records on it. */
export interface PlotOrigin {
  minLon: number;
  maxLat: number;
  mPerDegLon: number;
}

export function projectPosition(origin: PlotOrigin, latitude: number, longitude: number): PlotPoint {
  return {
    x: round((longitude - origin.minLon) * origin.mPerDegLon),
    y: round((origin.maxLat - latitude) * M_PER_DEG_LAT),
  };
}

export interface SitePlot {
  origin: PlotOrigin;
  /** Extent of all positioned points, in metres. */
  width: number;
  height: number;
  tracks: PlotTrack[];
  zones: PlotZone[];
  points: number;
  positioned: number;
}

const M_PER_DEG_LAT = 110_574;
const M_PER_DEG_LON_EQUATOR = 111_320;

const round = (v: number) => Math.round(v * 10) / 10;
const hasPosition = (t: Telemetry): t is Telemetry & { latitude: number; longitude: number } =>
  t.latitude !== null && t.longitude !== null;

export function buildSitePlot(telemetry: Record<string, Telemetry[]>, missionOrder: string[]): SitePlot | null {
  const all = missionOrder.flatMap((id) => telemetry[id] ?? []);
  const located = all.filter(hasPosition);
  if (located.length === 0) return null;

  const meanLat = located.reduce((sum, t) => sum + t.latitude, 0) / located.length;
  const minLon = Math.min(...located.map((t) => t.longitude));
  const maxLat = Math.max(...located.map((t) => t.latitude));
  const mPerDegLon = M_PER_DEG_LON_EQUATOR * Math.cos((meanLat * Math.PI) / 180);
  const origin: PlotOrigin = { minLon, maxLat, mPerDegLon };
  const project = (t: { latitude: number; longitude: number }) => projectPosition(origin, t.latitude, t.longitude);

  const tracks = missionOrder.map((missionId): PlotTrack => {
    const ordered = [...(telemetry[missionId] ?? [])].sort((a, b) => a.sequence - b.sequence);
    const segments: PlotPoint[][] = [];
    let run: PlotPoint[] = [];
    for (const t of ordered) {
      if (hasPosition(t)) run.push(project(t));
      else if (run.length) {
        segments.push(run);
        run = [];
      }
    }
    if (run.length) segments.push(run);
    const segmentLengths = segments.map((seg) =>
      round(seg.slice(1).reduce((sum, p, i) => sum + Math.hypot(p.x - seg[i]!.x, p.y - seg[i]!.y), 0)),
    );
    const batteries = ordered.map((t) => t.battery_pct).filter((b): b is number => b !== null);
    return {
      missionId,
      segments,
      segmentLengths,
      length: round(segmentLengths.reduce((a, b) => a + b, 0)),
      points: ordered.length,
      positioned: ordered.filter(hasPosition).length,
      start: segments[0]?.[0] ?? null,
      end: segments.at(-1)?.at(-1) ?? null,
      firstAt: ordered[0]?.timestamp ?? null,
      lastAt: ordered.at(-1)?.timestamp ?? null,
      minBattery: batteries.length ? Math.min(...batteries) : null,
    };
  });

  const sums = new Map<string, { x: number; y: number; n: number }>();
  for (const t of located) {
    if (!t.location_id) continue;
    const p = project(t);
    const acc = sums.get(t.location_id) ?? { x: 0, y: 0, n: 0 };
    sums.set(t.location_id, { x: acc.x + p.x, y: acc.y + p.y, n: acc.n + 1 });
  }
  const zones = [...sums.entries()]
    .map(([id, { x, y, n }]) => ({ id, x: round(x / n), y: round(y / n), samples: n }))
    .sort((a, b) => a.id.localeCompare(b.id));

  const projected = located.map(project);
  return {
    origin,
    width: Math.max(...projected.map((p) => p.x)),
    height: Math.max(...projected.map((p) => p.y)),
    tracks,
    zones,
    points: all.length,
    positioned: located.length,
  };
}

/** A round grid step giving roughly six to twelve lines across `extent` metres. */
export function gridStep(extent: number): number {
  const steps = [1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000];
  return steps.find((s) => extent / s <= 12) ?? 1000;
}

/** SVG path data for one segment. */
export function segmentPath(segment: PlotPoint[]): string {
  return segment.map((p, i) => `${i ? "L" : "M"}${p.x} ${p.y}`).join("");
}
