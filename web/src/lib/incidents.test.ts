import { describe, expect, it } from "vitest";

import {
  compareQueue,
  dossierTimeline,
  EMPTY_FILTER,
  filterFromParams,
  filterToParams,
  isFiltered,
  matchesFilter,
  summarise,
} from "@/lib/incidents";
import { dossier, incident } from "@/test/fixtures";

describe("incident queue", () => {
  it("orders review NEW first, then severity, then most recently opened, then ID", () => {
    const rows = [
      incident({ incident_id: "C", level: "CRITICAL", review_status: "RESOLVED" }),
      incident({ incident_id: "B", level: "LOW", review_status: "NEW" }),
      incident({ incident_id: "A", level: "CRITICAL", review_status: "NEW", opened_at: "2026-12-03T10:00:00" }),
      incident({ incident_id: "D", level: "CRITICAL", review_status: "NEW", opened_at: "2026-12-03T11:00:00" }),
      incident({ incident_id: "E", level: "CRITICAL", review_status: "NEW", opened_at: "2026-12-03T11:00:00" }),
    ];
    expect(rows.sort(compareQueue).map((r) => r.incident_id)).toEqual(["D", "E", "A", "B", "C"]);
  });

  it("filters by severity, review, mission, automatic status and every search word", () => {
    const row = incident();
    expect(matchesFilter(row, EMPTY_FILTER)).toBe(true);
    expect(matchesFilter(row, { ...EMPTY_FILTER, levels: ["HIGH"] })).toBe(false);
    expect(matchesFilter(row, { ...EMPTY_FILTER, levels: ["HIGH", "CRITICAL"] })).toBe(true);
    expect(matchesFilter(row, { ...EMPTY_FILTER, review: "RESOLVED" })).toBe(false);
    expect(matchesFilter(row, { ...EMPTY_FILTER, mission: "AEGIS-SYN-011" })).toBe(false);
    expect(matchesFilter(row, { ...EMPTY_FILTER, auto: "CLOSED" })).toBe(false);
    expect(matchesFilter(row, { ...EMPTY_FILTER, text: "zone c FIRE" })).toBe(true);
    expect(matchesFilter(row, { ...EMPTY_FILTER, text: "fire gate" })).toBe(false);
  });

  it("round-trips filters through the URL and ignores unknown values", () => {
    const filter = { text: "smoke", levels: ["CRITICAL", "HIGH"] as const, review: "NEW", mission: "AEGIS-SYN-010", auto: "OPEN" } as const;
    const params = filterToParams({ ...filter, levels: [...filter.levels] });
    expect(filterFromParams(params)).toEqual({ ...filter, levels: ["CRITICAL", "HIGH"] });
    const hostile = filterFromParams(new URLSearchParams("level=CRITICAL,<script>&review=DROP&auto=maybe"));
    expect(hostile).toEqual({ ...EMPTY_FILTER, levels: ["CRITICAL"] });
    expect(isFiltered(hostile)).toBe(true);
    expect(filterFromParams(new URLSearchParams(`q=${"x".repeat(500)}`)).text).toHaveLength(200);
  });

  it("summarises what was served without deciding anything", () => {
    const s = summarise([
      incident({ incident_id: "1", level: "CRITICAL" }),
      incident({ incident_id: "2", level: "LOW", review_status: "RESOLVED", auto_status: "CLOSED", mission_id: "M2" }),
    ]);
    expect(s).toEqual({ total: 2, missions: 2, awaitingReview: 1, open: 1, byLevel: { CRITICAL: 1, HIGH: 0, MEDIUM: 0, LOW: 1 } });
  });
});

describe("dossier timeline", () => {
  it("lists the stored events in site time, opened before same-time hits and notifications", () => {
    const entries = dossierTimeline(dossier());
    expect(entries.map((e) => [e.at, e.kind, e.subjectId])).toEqual([
      ["2026-12-03T12:22:00", "OPENED", "AEGIS-SYN-010-I003"],
      ["2026-12-03T12:22:00", "RULE_HIT", "AEGIS-SYN-010-F021601-H01"],
      ["2026-12-03T12:22:00", "NOTIFICATION", "AEGIS-SYN-010-I003-N01"],
      ["2026-12-03T12:23:04", "RULE_HIT", "AEGIS-SYN-010-F023521-H01"],
      ["2026-12-03T12:23:04", "LAST_SEEN", "AEGIS-SYN-010-I003"],
    ]);
  });

  it("adds the automatic close only when the analysis closed the incident", () => {
    const d = dossier();
    d.incident.closed_at = "2026-12-03T12:40:00";
    expect(dossierTimeline(d).at(-1)).toMatchObject({ kind: "CLOSED", at: "2026-12-03T12:40:00" });
  });
});
