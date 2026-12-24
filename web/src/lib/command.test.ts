import { describe, expect, it } from "vitest";

import { missionBriefing } from "@/lib/briefing";
import {
  type CommandData,
  DEFAULT_FILTER,
  detectionEvents,
  eventKindCounts,
  filterDetections,
  filterFrames,
  filterFromParams,
  filterHits,
  filterIncidents,
  filterIntoParams,
  filterNotifications,
  fleetSummaries,
  frameLevels,
  frameTelemetry,
  lastLogged,
  levelCounts,
  nearestPoint,
  orderedEvents,
  ruleSummaries,
  telemetrySeries,
  zoneSummaries,
} from "@/lib/command";
import { buildSitePlot, gridStep, segmentPath } from "@/lib/site-plot";
import { formatSiteSeconds, formatSiteShort, siteAxis, siteSeconds, siteTickLabels } from "@/lib/time";
import type { Frame, MissionEvent, Notification, RuleHit, Telemetry } from "@/server/api/schemas";
import { dossier, incident, mission } from "@/test/fixtures";

const M = "AEGIS-SYN-010";

function frame(n: number, at: string, zone: string | null, telemetry: string | null = null): Frame {
  return {
    frame_id: `${M}-F${n}`,
    mission_id: M,
    frame_number: n,
    timestamp: at,
    description: `frame ${n}`,
    source_id: "cam",
    location_id: zone,
    image_reference: null,
    telemetry_reference: telemetry,
    processing_status: "PROCESSED",
    metadata: {},
  };
}

function telemetry(seq: number, at: string, lat: number | null, lon: number | null, zone: string | null, battery = 80): Telemetry {
  return {
    telemetry_id: `${M}-T${seq}`,
    mission_id: M,
    sequence: seq,
    drone_id: "d",
    timestamp: at,
    latitude: lat,
    longitude: lon,
    altitude_m: 30,
    heading_deg: null,
    speed_mps: null,
    battery_pct: battery,
    location_id: zone,
    missing_fields: [],
    metadata: {},
  };
}

const [hitA, hitB] = dossier().hits as [RuleHit, RuleHit];

function data(): CommandData {
  const d = dossier();
  return {
    frames: [
      frame(1, "2026-12-03T12:20:00", "Gate A"),
      frame(21601, "2026-12-03T12:22:00", "Zone C"),
      frame(23521, "2026-12-03T12:23:04", "Zone C"),
      frame(4, "2026-12-03T12:30:00", null),
    ].map((f) => (f.frame_number > 1000 ? { ...f, frame_id: `${M}-F0${f.frame_number}` } : f)),
    telemetry: [
      telemetry(1, "2026-12-03T12:20:00", 18.5292, 73.8501, "Gate A"),
      telemetry(2, "2026-12-03T12:22:00", null, null, "Zone C"),
      telemetry(3, "2026-12-03T12:30:00", 18.5306, 73.8513, "Zone D", 15),
    ],
    incidents: [
      incident(),
      incident({ incident_id: `${M}-I001`, level: "LOW", location: "Gate A", auto_status: "CLOSED", review_status: "RESOLVED" }),
    ],
    events: [
      {
        event_id: "DETECTION:x",
        kind: "DETECTION",
        occurred_at: "2026-12-03T12:22:00",
        recorded_at: null,
        sequence: 1,
        mission_id: M,
        subject_id: `${M}-F021601-D01`,
        refs: [`${M}-F021601-D01`, `${M}-F021601`],
        summary: "Detected fire in the frame text",
      } satisfies MissionEvent,
    ],
    hits: [hitA, { ...hitB, level: "HIGH" }],
    notifications: d.notifications as Notification[],
  };
}

describe("command centre model", () => {
  it("colours each frame by its highest stored rule hit", () => {
    const levels = frameLevels([...data().hits, { ...hitA, hit_id: "x", level: "LOW" }]);
    expect(levels.get(`${M}-F023521`)).toBe("CRITICAL");
    expect(levels.get(`${M}-F021601`)).toBe("HIGH");
    expect(levels.has(`${M}-F1`)).toBe(false);
  });

  it("summarises every named place, and marks the last logged one (not a live position)", () => {
    expect(zoneSummaries(data())).toEqual([
      { id: "Gate A", frames: 1, incidents: 1, maxLevel: "LOW", lastLogged: false },
      { id: "Zone C", frames: 2, incidents: 1, maxLevel: "CRITICAL", lastLogged: false },
      { id: "Zone D", frames: 0, incidents: 0, maxLevel: null, lastLogged: true },
    ]);
    expect(lastLogged(data())).toEqual({ zone: "Zone D", at: "2026-12-03T12:30:00", altitude: 30, battery: 15, frameAt: "2026-12-03T12:30:00" });
  });

  it("links each frame to its stored telemetry, through the frame or its FRAME event", () => {
    const d = data();
    d.frames[0] = { ...d.frames[0]!, telemetry_reference: `${M}-T1` };
    d.events.push({ ...d.events[0]!, event_id: "FRAME:x", kind: "FRAME", subject_id: `${M}-F021601`, refs: [`${M}-F021601`, `${M}-T2`] });
    const linked = frameTelemetry(d);
    expect(linked.get(`${M}-F1`)?.telemetry_id).toBe(`${M}-T1`);
    expect(linked.get(`${M}-F021601`)?.telemetry_id).toBe(`${M}-T2`);
    expect(linked.has(`${M}-F4`)).toBe(false);
  });

  it("places detections through the frame they reference", () => {
    expect(detectionEvents(data()).map((d) => d.frame?.location_id)).toEqual(["Zone C"]);
  });

  it("narrows every list by severity and place", () => {
    const d = data();
    const crit = { ...DEFAULT_FILTER, levels: ["CRITICAL" as const] };
    expect(filterIncidents(d, crit).map((i) => i.level)).toEqual(["CRITICAL"]);
    expect(filterIncidents(d, DEFAULT_FILTER, true)).toHaveLength(1);
    expect(filterFrames(d, crit).map((f) => f.frame_id)).toEqual([`${M}-F023521`]);
    expect(filterFrames(d, { ...DEFAULT_FILTER, zones: ["Gate A"] })).toHaveLength(1);
    expect(filterHits(d, { ...DEFAULT_FILTER, levels: ["HIGH"] })).toHaveLength(1);
    expect(filterNotifications(d, { ...DEFAULT_FILTER, zones: ["Gate A"] })).toHaveLength(0);
    expect(filterDetections(d, { ...DEFAULT_FILTER, zones: ["Zone C"] })).toHaveLength(1);
    expect(levelCounts(d.incidents)).toEqual({ CRITICAL: 1, HIGH: 0, MEDIUM: 0, LOW: 1 });
  });

  it("round-trips filters through the URL, keeping the mission and dropping junk", () => {
    const f = { focus: "hits" as const, levels: ["CRITICAL" as const, "LOW" as const], zones: ["Zone C", "Gate A"] };
    const params = filterIntoParams(f, new URLSearchParams(`mission=${M}`));
    expect(params.get("mission")).toBe(M);
    expect(filterFromParams(params)).toEqual(f);
    expect(filterFromParams(new URLSearchParams("focus=drop&level=CRITICAL,<x>"))).toEqual({ ...DEFAULT_FILTER, levels: ["CRITICAL"] });
    expect(filterIntoParams(DEFAULT_FILTER, new URLSearchParams("focus=hits&zone=A")).toString()).toBe("");
  });
});

describe("situation summary", () => {
  it("states the window, counts and critical titles verbatim", () => {
    const text = missionBriefing({
      mission: mission(),
      frameTimes: ["2026-12-03T12:22:00", "2026-12-03T12:10:00", "2026-12-03T12:40:00"],
      incidents: [incident(), incident({ incident_id: "x", level: "LOW", auto_status: "CLOSED" })],
    })
      .map((s) => s.map((p) => (typeof p === "string" ? p : p.strong)).join(""))
      .join(" ");
    expect(text).toBe(
      "Between 03 Dec 12:10 and 12:40 the drone logged 3 frames and raised 2 incidents, including 1 critical: Fire detected at Zone C, 12:22. " +
        "1 still open (automatic status); 2 awaiting a first review.",
    );
  });

  it("says plainly when nothing was raised and when the mission failed", () => {
    const text = missionBriefing({ mission: mission({ status: "FAILED", failure_reason: "Telemetry link lost" }), frameTimes: [], incidents: [] })
      .map((s) => s.map((p) => (typeof p === "string" ? p : p.strong)).join(""))
      .join(" ");
    expect(text).toBe("The drone logged 0 frames and the analysis raised no incidents. The mission failed: Telemetry link lost.");
  });
});

describe("site plot", () => {
  it("projects positions to metres, north up, and breaks the track at a missing position", () => {
    const plot = buildSitePlot({ [M]: data().telemetry }, [M])!;
    expect(plot.width).toBeCloseTo(126.6, 0); // 0.0012° of longitude at 18.53°N
    expect(plot.height).toBeCloseTo(154.8, 0); // 0.0014° of latitude
    const track = plot.tracks[0]!;
    expect(track.segments).toHaveLength(2); // the point without a position is a visible gap
    expect(track.points).toBe(3);
    expect(track.positioned).toBe(2);
    expect(track.start).toEqual({ x: 0, y: plot.height });
    expect(track.end).toEqual({ x: plot.width, y: 0 });
    expect(track.minBattery).toBe(15);
    expect(plot.zones.map((z) => z.id)).toEqual(["Gate A", "Zone D"]);
    expect(segmentPath([{ x: 0, y: 1 }, { x: 2, y: 3 }])).toBe("M0 1L2 3");
  });

  it("returns nothing to draw when no position is stored", () => {
    expect(buildSitePlot({ [M]: [telemetry(1, "2026-12-03T12:00:00", null, null, null)] }, [M])).toBeNull();
    expect(gridStep(160)).toBe(20);
    expect(gridStep(9)).toBe(1);
  });
});

describe("site time axis", () => {
  it("measures differences exactly as recorded, across midnight, without a timezone", () => {
    const a = siteSeconds("2026-12-07T23:50:00")!;
    const b = siteSeconds("2026-12-08T00:10:30")!;
    expect(b - a).toBe(1230);
    expect(formatSiteSeconds(b)).toBe("00:10");
    expect(formatSiteSeconds(b, { withDay: true })).toBe("08 Dec 00:10");
    expect(siteSeconds("not a time")).toBeNull();
    expect(formatSiteShort("2026-12-08T00:37:07", { withDay: true })).toBe("08 Dec 00:37");
  });
});

describe("command centre: rules, flight, log and fleet", () => {
  it("groups rule hits by rule: most hits first, highest stored level, frames and places", () => {
    const d = data();
    const hits = [...d.hits, { ...hitA, hit_id: "h3", rule_id: 4, rule_name: "Battery low", level: "MEDIUM" as const, location: "Gate A" }];
    expect(ruleSummaries(hits)).toEqual([
      { ruleId: 1, name: "Smoke or fire", hits: 2, level: "CRITICAL", frames: 2, zones: ["Zone C"] },
      { ruleId: 4, name: "Battery low", hits: 1, level: "MEDIUM", frames: 1, zones: ["Gate A"] },
    ]);
    expect(ruleSummaries([])).toEqual([]);
  });

  it("orders telemetry in site time, drops unreadable times, and finds the nearest record", () => {
    const d = data();
    const series = telemetrySeries([d.telemetry[2]!, { ...d.telemetry[0]!, timestamp: "not a time" }, d.telemetry[1]!]);
    expect(series.map((p) => p.id)).toEqual([`${M}-T2`, `${M}-T3`]);
    expect(series[1]).toMatchObject({ battery: 15, altitude: 30, zone: "Zone D", speed: null });
    const t = siteSeconds("2026-12-03T12:23:00")!;
    expect(nearestPoint(series, t)?.id).toBe(`${M}-T2`);
    expect(nearestPoint([], t)).toBeNull();
  });

  it("counts the mission log and keeps the API's causal order (sequence is only a tie-breaker)", () => {
    const d = data();
    const later = { ...d.events[0]!, event_id: "INC", kind: "INCIDENT_OPENED" as const, sequence: 0 };
    const events = [...d.events, later];
    expect(eventKindCounts(events)).toEqual([
      { kind: "DETECTION", count: 1 },
      { kind: "INCIDENT_OPENED", count: 1 },
    ]);
    expect(orderedEvents(events).map((e) => e.event_id)).toEqual(["DETECTION:x", "INC"]);
    expect(orderedEvents(events, ["DETECTION"]).map((e) => e.event_id)).toEqual(["DETECTION:x"]);
  });

  it("summarises each mission's incidents for the fleet rail, including missions with none", () => {
    const d = data();
    const [a, b] = fleetSummaries([M, "AEGIS-SYN-001"], d.incidents);
    expect(a).toMatchObject({ id: M, incidents: 2, open: 1, awaiting: 1, top: "CRITICAL" });
    expect(a!.levels).toEqual({ CRITICAL: 1, HIGH: 0, MEDIUM: 0, LOW: 1 });
    expect(b).toMatchObject({ id: "AEGIS-SYN-001", incidents: 0, open: 0, awaiting: 0, top: null });
  });

  it("builds a site-time axis with round ticks, dated only where the date changes", () => {
    const t0 = siteSeconds("2026-12-07T23:50:00")!;
    const axis = siteAxis([t0, t0 + 25 * 60])!;
    expect(axis.ticks.length).toBeLessThanOrEqual(8);
    expect(siteTickLabels(axis.ticks)).toEqual(["07 Dec 23:50", "23:55", "08 Dec 00:00", "00:05", "00:10", "00:15"]);
    expect(siteAxis([t0])).toEqual({ t0: t0 - 60, t1: t0 + 60, ticks: [t0 - 60, t0, t0 + 60] });
    expect(siteAxis([])).toBeNull();
  });
});
