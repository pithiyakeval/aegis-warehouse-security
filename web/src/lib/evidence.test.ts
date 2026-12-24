import { describe, expect, it } from "vitest";

import {
  ambiguousCandidates,
  EMPTY_EVIDENCE_SEARCH,
  EVIDENCE_KINDS,
  evidenceHref,
  evidenceSearchFromParams,
  evidenceSearchToParams,
  FINGERPRINT_SCOPES,
  frameHref,
  imageReferenceOf,
  incidentHref,
  INTEGRITY,
  integritySteps,
  isEvidenceIdForm,
  isEvidenceSearchFiltered,
  KIND_LABEL,
  kindFromIdForm,
  recordTree,
  registryApiQuery,
  registryHref,
} from "@/lib/evidence";

describe("integrity is never claimed as checked or verified", () => {
  it.each(FINGERPRINT_SCOPES)("%s: the four states answer from what is stored", (scope) => {
    const steps = integritySteps(scope);
    expect(steps.map((s) => s.label)).toEqual([
      "Fingerprint recorded",
      "Fingerprint checked",
      "Integrity verified",
      "Verification unavailable",
    ]);
    const byKey = Object.fromEntries(steps.map((s) => [s.key, s.state]));
    expect(byKey.checked).toBe("no");
    expect(byKey.verified).toBe("never");
    expect(byKey.recorded).toBe(scope === "NOT_COVERED" ? "no" : "yes");
    expect(byKey.unavailable).toBe(scope === "NOT_COVERED" ? "yes" : "no");
  });

  it("no short label or explanation says verified or checked as a fact", () => {
    for (const view of Object.values(INTEGRITY)) {
      expect(view.label).not.toMatch(/verified|checked|intact|valid/i);
      expect(view.detail).not.toMatch(/\bverified\b/i);
    }
    expect(INTEGRITY.NOT_COVERED.label).toBe("Verification unavailable");
    expect(INTEGRITY.ANALYSIS_INPUT.tone).toBe("recorded");
    expect(INTEGRITY.NOT_COVERED.tone).toBe("unavailable");
  });
});

describe("registry search in the URL", () => {
  it("reads every filter, with kinds repeated or comma separated, in causal order", () => {
    const { search, ignored } = evidenceSearchFromParams({
      kind: ["incident", "FRAME,RULE_HIT"],
      mission: "AEGIS-SYN-010",
      q: " smoke ",
      place: "Zone D",
      from: "2026-12-03T12:00",
      to: "2026-12-03T12:30:00",
      page: "3",
    });
    expect(ignored).toEqual([]);
    expect(search).toEqual({
      kinds: ["FRAME", "RULE_HIT", "INCIDENT"],
      mission: "AEGIS-SYN-010",
      q: "smoke",
      location: "Zone D",
      from: "2026-12-03T12:00",
      to: "2026-12-03T12:30:00",
      page: 3,
    });
    expect(isEvidenceSearchFiltered(search)).toBe(true);
  });

  it("drops and reports malformed values instead of sending them", () => {
    const { search, ignored } = evidenceSearchFromParams({
      kind: ["OBSERVATION", "FRAME", "FRAME"],
      mission: "bad mission!",
      q: "x".repeat(201),
      place: "p".repeat(65),
      from: "yesterday",
      to: "2026-13",
      page: "0",
    });
    expect(search).toEqual({ ...EMPTY_EVIDENCE_SEARCH, kinds: ["FRAME"] });
    expect(ignored).toHaveLength(7);
    expect(ignored[0]).toContain("OBSERVATION");
  });

  it("round-trips through the address and leaves the first page implicit", () => {
    const search = { ...EMPTY_EVIDENCE_SEARCH, kinds: ["DETECTION" as const, "AUDIT" as const], q: "a&b", page: 1 };
    const params = evidenceSearchToParams(search);
    expect(params.getAll("kind")).toEqual(["DETECTION", "AUDIT"]);
    expect(params.has("page")).toBe(false);
    expect(evidenceSearchFromParams(Object.fromEntries([...new Set(params.keys())].map((k) => [k, params.getAll(k)]))).search).toEqual(search);
    expect(registryHref(EMPTY_EVIDENCE_SEARCH)).toBe("/evidence");
    expect(registryHref({ ...EMPTY_EVIDENCE_SEARCH, page: 2 })).toBe("/evidence?page=2");
  });

  it("maps to the API's parameter names and leaves empty filters out", () => {
    expect(registryApiQuery(EMPTY_EVIDENCE_SEARCH)).toEqual({ page: 1, page_size: 25 });
    expect(
      registryApiQuery({
        kinds: ["FRAME"],
        mission: "M-1",
        q: "smoke",
        location: "Zone C",
        from: "2026-12-03T12:00",
        to: "2026-12-03T13:00",
        page: 4,
      }),
    ).toEqual({
      page: 4,
      page_size: 25,
      kind: ["FRAME"],
      mission_id: "M-1",
      q: "smoke",
      location: "Zone C",
      start_time: "2026-12-03T12:00",
      end_time: "2026-12-03T13:00",
    });
  });
});

describe("IDs and links", () => {
  it("accepts the API's evidence-ID form only", () => {
    expect(isEvidenceIdForm("AEGIS-SYN-010-F005461-H01")).toBe(true);
    expect(isEvidenceIdForm("AUD-12")).toBe(true);
    expect(isEvidenceIdForm("OBS-1")).toBe(true); // well formed; the API says it is session scoped
    for (const bad of ["", "-starts-with-dash", "has space", "semi;colon", "../etc", "x".repeat(121)]) {
      expect(isEvidenceIdForm(bad)).toBe(false);
    }
  });

  it("names a kind from the documented ID form, never guessing a mission", () => {
    expect(kindFromIdForm("AEGIS-SYN-010-F005461")).toBe("FRAME");
    expect(kindFromIdForm("AEGIS-SYN-010-T000045")).toBe("TELEMETRY");
    expect(kindFromIdForm("AEGIS-SYN-010-F005461-D01")).toBe("DETECTION");
    expect(kindFromIdForm("AEGIS-SYN-010-F005461-H01")).toBe("RULE_HIT");
    expect(kindFromIdForm("AEGIS-SYN-010-I001")).toBe("INCIDENT");
    expect(kindFromIdForm("AEGIS-SYN-010-I001-N01")).toBe("NOTIFICATION");
    expect(kindFromIdForm("AUD-3")).toBe("AUDIT");
    expect(kindFromIdForm("AEGIS-SYN-010")).toBeNull();
  });

  it("encodes every link segment", () => {
    expect(evidenceHref("A/B")).toBe("/evidence/A%2FB");
    expect(frameHref("M 1", "M 1-F1")).toBe("/missions/M%201?frame=M%201-F1#frames");
    expect(incidentHref("M-1-I001")).toBe("/incidents/M-1-I001");
  });

  it("labels every kind", () => {
    for (const k of EVIDENCE_KINDS) expect(KIND_LABEL[k]).toBeTruthy();
    expect(KIND_LABEL.AUDIT).toBe("Review action");
  });
});

describe("stored records", () => {
  it("keeps the record verbatim, in order, with nulls and lists", () => {
    const tree = recordTree({ b: 2, a: null, list: ["x", { y: true }], empty: {} });
    expect(tree).toEqual({
      type: "object",
      fields: [
        { key: "b", value: { type: "number", value: "2" } },
        { key: "a", value: { type: "null" } },
        {
          key: "list",
          value: {
            type: "list",
            items: [
              { type: "text", value: "x" },
              { type: "object", fields: [{ key: "y", value: { type: "boolean", value: "true" } }] },
            ],
          },
        },
        { key: "empty", value: { type: "object", fields: [] } },
      ],
    });
  });

  it("reads a frame's image reference, and nothing for other kinds", () => {
    expect(imageReferenceOf("FRAME", { frame: { image_reference: null } })).toBeNull();
    expect(imageReferenceOf("FRAME", { frame: { image_reference: "cam/1.jpg" } })).toBe("cam/1.jpg");
    expect(imageReferenceOf("FRAME", {})).toBeNull();
    expect(imageReferenceOf("TELEMETRY", { frame: { image_reference: "x" } })).toBeUndefined();
  });

  it("reads the candidates of an ambiguous ID and ignores anything malformed", () => {
    expect(
      ambiguousCandidates({ candidates: [{ kind: "MISSION", mission_id: "M-1" }, { kind: "FRAME", mission_id: null }, { nope: 1 }, "x"] }),
    ).toEqual([
      { kind: "MISSION", mission_id: "M-1" },
      { kind: "FRAME", mission_id: null },
    ]);
    expect(ambiguousCandidates(null)).toEqual([]);
    expect(ambiguousCandidates({ candidates: "x" })).toEqual([]);
  });
});
