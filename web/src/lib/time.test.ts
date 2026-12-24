import { afterEach, describe, expect, it, vi } from "vitest";

import { compareSiteTime, formatSiteClock, formatSiteTime, formatUtc, siteTimeParts } from "@/lib/time";

describe("site-local timestamps", () => {
  afterEach(() => vi.unstubAllEnvs());

  it("re-arranges the digits without converting", () => {
    expect(formatSiteTime("2026-12-03T12:22:00")).toBe("03 Dec 12:22:00");
    expect(formatSiteTime("2026-12-03T12:22:00", { year: true })).toBe("03 Dec 2026 12:22:00");
    expect(formatSiteTime("2026-01-31T00:05")).toBe("31 Jan 00:05:00");
    expect(formatSiteClock("2026-12-03T23:59:59.123")).toBe("23:59:59");
  });

  it("is independent of the viewer's timezone", () => {
    vi.stubEnv("TZ", "Pacific/Kiritimati"); // UTC+14: new Date() would move this to the next day
    expect(formatSiteTime("2026-12-31T23:30:00")).toBe("31 Dec 23:30:00");
  });

  it("returns unrecognised input unchanged instead of guessing", () => {
    expect(formatSiteTime("yesterday")).toBe("yesterday");
    expect(siteTimeParts("2026-13-01T00:00:00")).toBeNull();
    expect(formatSiteTime(null)).toBe("—");
  });

  it("formats system times with an offset in UTC", () => {
    expect(formatUtc("2026-12-14T11:26:11Z")).toBe("14 Dec 2026 11:26:11 UTC");
    expect(formatUtc("2026-12-14T16:56:11+05:30")).toBe("14 Dec 2026 11:26:11 UTC");
    // a site-local value is not a system time: shown as is, never converted
    expect(formatUtc("2026-12-14T11:26:11")).toBe("2026-12-14T11:26:11");
  });

  it("orders site-local timestamps lexically", () => {
    expect(["2026-12-03T12:23:04", "2026-12-03T12:22:00"].sort(compareSiteTime)).toEqual([
      "2026-12-03T12:22:00",
      "2026-12-03T12:23:04",
    ]);
  });
});
