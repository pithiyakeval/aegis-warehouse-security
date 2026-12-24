/**
 * AEGIS timestamps, formatted as text.
 *
 * Event times (frames, telemetry, incidents, rule hits) are SITE-LOCAL ISO 8601 without an offset,
 * e.g. "2026-12-03T12:22:00". `new Date()` would read them in the viewer's timezone and shift them,
 * so they are never converted: the digits are re-arranged, nothing more. System times (analysis,
 * review) carry an offset or "Z" and are shown in UTC.
 */

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const LOCAL = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?$/;
const WITH_OFFSET = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})$/i;

export interface SiteTimeParts {
  year: string;
  month: string;
  day: string;
  time: string; // HH:MM:SS
}

export function siteTimeParts(value: string): SiteTimeParts | null {
  const m = LOCAL.exec(value.trim());
  if (!m) return null;
  const [, year = "", mm = "", day = "", hh = "", min = "", ss = "00"] = m;
  const month = MONTHS[Number(mm) - 1];
  if (!month || Number(day) < 1 || Number(day) > 31) return null;
  return { year, month, day, time: `${hh}:${min}:${ss}` };
}

/** "2026-12-03T12:22:00" → "03 Dec 12:22:00" (site time). Unrecognised input is returned as is. */
export function formatSiteTime(value: string | null | undefined, { year = false } = {}): string {
  if (!value) return "—";
  const p = siteTimeParts(value);
  if (!p) return value;
  return `${p.day} ${p.month}${year ? ` ${p.year}` : ""} ${p.time}`;
}

/** "12:22:00" from a site-local timestamp. */
export function formatSiteClock(value: string | null | undefined): string {
  if (!value) return "—";
  return siteTimeParts(value)?.time ?? value;
}

/** A system time with an offset, shown in UTC: "14 Dec 2026 11:26:11 UTC". */
export function formatUtc(value: string | null | undefined): string {
  if (!value) return "—";
  if (!WITH_OFFSET.test(value.trim())) return value;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const pad = (n: number) => String(n).padStart(2, "0");
  return (
    `${pad(date.getUTCDate())} ${MONTHS[date.getUTCMonth()]} ${date.getUTCFullYear()} ` +
    `${pad(date.getUTCHours())}:${pad(date.getUTCMinutes())}:${pad(date.getUTCSeconds())} UTC`
  );
}

/** Lexical order works for site-local ISO strings of the same form; used only for sorting. */
export function compareSiteTime(a: string, b: string): number {
  return a < b ? -1 : a > b ? 1 : 0;
}

/**
 * Seconds on a continuous scale for placing site-local instants on an axis (patrol timeline). Pure
 * arithmetic on the recorded digits: no timezone is applied or assumed, so two site-local values
 * keep exactly the difference the site recorded. Not an epoch: only differences are meaningful.
 */
export function siteSeconds(value: string): number | null {
  const m = LOCAL.exec(value.trim());
  if (!m) return null;
  const [, y = "", mo = "", d = "", h = "", mi = "", s = "0"] = m;
  return Date.UTC(Number(y), Number(mo) - 1, Number(d), Number(h), Number(mi), Number(s)) / 1000;
}

/** "00:37" from a site-local timestamp; "08 Dec 00:37" when `withDay`. */
export function formatSiteShort(value: string | null | undefined, { withDay = false } = {}): string {
  if (!value) return "—";
  const p = siteTimeParts(value);
  if (!p) return value;
  return `${withDay ? `${p.day} ${p.month} ` : ""}${p.time.slice(0, 5)}`;
}

/** Labels a `siteSeconds` value: "00:37", or "08 Dec 00:37" with `withDay`. Inverse arithmetic only. */
export function formatSiteSeconds(seconds: number, { withDay = false } = {}): string {
  const iso = new Date(seconds * 1000).toISOString(); // UTC fields = the site's recorded digits
  const month = MONTHS[Number(iso.slice(5, 7)) - 1] ?? "";
  return `${withDay ? `${iso.slice(8, 10)} ${month} ` : ""}${iso.slice(11, 16)}`;
}

const TICK_STEPS = [60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400];

/** A site-time axis: the span (widened to at least two minutes) and round ticks, at most `max`. */
export function siteAxis(times: number[], max = 8): { t0: number; t1: number; ticks: number[] } | null {
  if (!times.length) return null;
  let t0 = Math.min(...times);
  let t1 = Math.max(...times);
  if (t1 - t0 < 120) {
    t0 -= 60;
    t1 += 60;
  }
  const step = TICK_STEPS.find((s) => (t1 - t0) / s <= max) ?? 86400;
  const ticks: number[] = [];
  for (let t = Math.ceil(t0 / step) * step; t <= t1; t += step) ticks.push(t);
  return { t0, t1, ticks };
}

/** Tick labels with the date only on the first tick and where the date changes. */
export function siteTickLabels(ticks: number[]): string[] {
  return ticks.map((t, i) => {
    const day = formatSiteSeconds(t, { withDay: true }).slice(0, 6);
    const prev = i ? formatSiteSeconds(ticks[i - 1]!, { withDay: true }).slice(0, 6) : null;
    return formatSiteSeconds(t, { withDay: prev === null || prev !== day });
  });
}
