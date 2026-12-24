import { describe, expect, it } from "vitest";

import {
  compareMissions,
  EMPTY_FRAME_SEARCH,
  EMPTY_REGISTRY_FILTER,
  formatDuration,
  frameIdFromParams,
  frameSearchFromParams,
  frameSearchToParams,
  isFrameSearchFiltered,
  isRegistryFiltered,
  matchesRegistry,
  placesOf,
  registryFromParams,
  registryToParams,
  summariseMissions,
} from "@/lib/missions";
import { mission } from "@/test/fixtures";

describe("mission registry", () => {
  it("orders the most recent mission first, never-started missions last, then by ID", () => {
    const rows = [
      mission({ mission_id: "C", started_at: null }),
      mission({ mission_id: "B", started_at: "2026-12-03T10:00:00" }),
      mission({ mission_id: "A", started_at: "2026-12-04T09:00:00" }),
      mission({ mission_id: "D", started_at: "2026-12-03T10:00:00" }),
    ];
    expect(rows.sort(compareMissions).map((m) => m.mission_id)).toEqual(["A", "B", "D", "C"]);
  });

  it("filters by status, source and every search word over ID, name, drone, camera and property", () => {
    const row = mission();
    expect(matchesRegistry(row, EMPTY_REGISTRY_FILTER)).toBe(true);
    expect(matchesRegistry(row, { ...EMPTY_REGISTRY_FILTER, statuses: ["FAILED"] })).toBe(false);
    expect(matchesRegistry(row, { ...EMPTY_REGISTRY_FILTER, statuses: ["FAILED", "COMPLETED"] })).toBe(true);
    expect(matchesRegistry(row, { ...EMPTY_REGISTRY_FILTER, source: "recorded" })).toBe(false);
    expect(matchesRegistry(row, { ...EMPTY_REGISTRY_FILTER, source: "simulated" })).toBe(true);
    expect(matchesRegistry(row, { ...EMPTY_REGISTRY_FILTER, text: "GRAIN syn-drone-01" })).toBe(true);
    expect(matchesRegistry(row, { ...EMPTY_REGISTRY_FILTER, text: "cam-main warehouse-1" })).toBe(true);
    expect(matchesRegistry(row, { ...EMPTY_REGISTRY_FILTER, text: "grain gate" })).toBe(false);
  });

  it("round-trips the filter through the URL and ignores unknown values", () => {
    const filter = { text: "fire", statuses: ["FAILED", "COMPLETED"] as const, source: "simulated" } as const;
    const params = registryToParams({ ...filter, statuses: [...filter.statuses] });
    expect(params.toString()).toBe("q=fire&status=FAILED%2CCOMPLETED&source=simulated");
    expect(registryFromParams(params)).toEqual({ ...filter, statuses: ["FAILED", "COMPLETED"] });
    const junk = registryFromParams(new URLSearchParams("status=LIVE,FAILED,FAILED&source=hacked&q=" + "x".repeat(300)));
    expect(junk.statuses).toEqual(["FAILED"]);
    expect(junk.source).toBeNull();
    expect(junk.text).toHaveLength(200);
    expect(isRegistryFiltered(EMPTY_REGISTRY_FILTER)).toBe(false);
    expect(isRegistryFiltered({ ...EMPTY_REGISTRY_FILTER, text: "  " })).toBe(false);
  });

  it("counts missions by status and source, and adds up their frames", () => {
    const summary = summariseMissions([
      mission({ status: "COMPLETED", frame_count: 10 }),
      mission({ status: "FAILED", simulated: false, frame_count: 3 }),
      mission({ status: "COMPLETED", frame_count: 0 }),
    ]);
    expect(summary).toEqual({
      total: 3,
      byStatus: { CREATED: 0, PROCESSING: 0, COMPLETED: 2, FAILED: 1 },
      simulated: 2,
      recorded: 1,
      frames: 13,
    });
  });

  it("formats stored durations and leaves missing ones as a dash", () => {
    expect(formatDuration(2400)).toBe("40 min");
    expect(formatDuration(3840)).toBe("1 h 04 min");
    expect(formatDuration(750)).toBe("12 min 30 s");
    expect(formatDuration(45)).toBe("45 s");
    expect(formatDuration(null)).toBe("—");
    expect(formatDuration(-1)).toBe("—");
  });
});

describe("frame search", () => {
  it("reads a well-formed search from the URL", () => {
    const { search, ignored } = frameSearchFromParams({
      q: " smoke ",
      place: "Gate A",
      from: "2026-12-03T12:00",
      to: "2026-12-03T12:30:15",
      page: "2",
    });
    expect(search).toEqual({ q: "smoke", location: "Gate A", from: "2026-12-03T12:00", to: "2026-12-03T12:30:15", page: 2 });
    expect(ignored).toEqual([]);
    expect(isFrameSearchFiltered(search)).toBe(true);
  });

  it("drops malformed values and says so, instead of sending them to the API", () => {
    const { search, ignored } = frameSearchFromParams({
      q: "x".repeat(201),
      place: "p".repeat(65),
      from: "yesterday",
      to: "2026-12-03 12:00",
      page: "0",
    });
    expect(search).toEqual(EMPTY_FRAME_SEARCH);
    expect(ignored).toHaveLength(5);
    expect(frameSearchFromParams({ page: "1.5" }).ignored).toHaveLength(1);
    expect(frameSearchFromParams({ page: "10001" }).search.page).toBe(1);
  });

  it("takes the first value of a repeated parameter", () => {
    expect(frameSearchFromParams({ q: ["fire", "smoke"] }).search.q).toBe("fire");
  });

  it("writes the search to the URL, keeping unrelated parameters and closing the inspector", () => {
    const params = frameSearchToParams(
      { q: "fire", location: "Zone C", from: "", to: "2026-12-03T12:30", page: 1 },
      new URLSearchParams("frame=X-F000001&keep=1&page=4"),
    );
    expect(params.toString()).toBe("keep=1&q=fire&place=Zone+C&to=2026-12-03T12%3A30");
    expect(frameSearchToParams({ ...EMPTY_FRAME_SEARCH, page: 3 }).toString()).toBe("page=3");
  });

  it("reads a frame ID only when present and of a plausible length", () => {
    expect(frameIdFromParams({ frame: "AEGIS-DEMO-001-F030601" })).toBe("AEGIS-DEMO-001-F030601");
    expect(frameIdFromParams({ frame: "" })).toBeNull();
    expect(frameIdFromParams({ frame: "x".repeat(201) })).toBeNull();
    expect(frameIdFromParams({})).toBeNull();
  });

  it("lists every named place once, sorted", () => {
    expect(placesOf([{ location_id: "Zone C" }, { location_id: null }, { location_id: "Gate A" }, { location_id: "Zone C" }])).toEqual([
      "Gate A",
      "Zone C",
    ]);
  });
});
