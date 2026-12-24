import { LEVEL_RANK } from "@/lib/incidents";
import { compareSiteTime, siteTimeParts } from "@/lib/time";
import type { IncidentListItem, Mission } from "@/server/api/schemas";

/**
 * The situation summary: a few plain sentences composed from stored records. A template, not a
 * language model: every number is counted from what the API served, and every title is quoted
 * verbatim.
 */

export type BriefPart = string | { strong: string; tone?: "critical" | "accent" };
export type BriefSentence = BriefPart[];

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/** "08 Dec 00:30" for the first instant; only "00:54" for a later one on the same day. */
function span(first: string, last: string): [string, string] | null {
  const a = siteTimeParts(first);
  const b = siteTimeParts(last);
  if (!a || !b) return null;
  const sameDay = first.slice(0, 10) === last.slice(0, 10);
  return [`${a.day} ${a.month} ${a.time.slice(0, 5)}`, sameDay ? b.time.slice(0, 5) : `${b.day} ${b.month} ${b.time.slice(0, 5)}`];
}

export function missionBriefing({
  mission,
  frameTimes,
  incidents,
}: {
  mission: Mission;
  frameTimes: string[];
  incidents: IncidentListItem[];
}): BriefSentence[] {
  const sentences: BriefSentence[] = [];
  const times = [...frameTimes].sort(compareSiteTime);
  const window = times.length ? span(times[0]!, times.at(-1)!) : null;

  const opening: BriefSentence = [];
  if (window) opening.push("Between ", { strong: window[0] }, " and ", { strong: window[1] }, " the drone logged ");
  else opening.push("The drone logged ");
  opening.push({ strong: plural(times.length, "frame") });

  if (incidents.length === 0) {
    opening.push(" and the analysis raised no incidents.");
    sentences.push(opening);
  } else {
    opening.push(" and raised ", { strong: plural(incidents.length, "incident") });
    const critical = incidents
      .filter((i) => i.level === "CRITICAL")
      .sort((a, b) => compareSiteTime(a.opened_at, b.opened_at));
    if (critical.length) {
      opening.push(", including ", { strong: `${critical.length} critical`, tone: "critical" }, ": ");
      critical.slice(0, 2).forEach((incident, index) => {
        if (index) opening.push(" and ");
        opening.push({ strong: incident.title });
      });
      if (critical.length > 2) opening.push(` and ${critical.length - 2} more`);
    }
    opening.push(".");
    sentences.push(opening);

    const open = incidents.filter((i) => i.auto_status === "OPEN").length;
    const awaiting = incidents.filter((i) => i.review_status === "NEW").length;
    const follow: BriefSentence = [];
    follow.push(open ? { strong: `${open} still open` } : "None is still open", " (automatic status)");
    if (awaiting) follow.push("; ", { strong: `${awaiting} awaiting`, tone: "accent" }, " a first review.");
    else follow.push("; every one has been reviewed.");
    sentences.push(follow);
  }

  if (mission.status === "FAILED") {
    sentences.push(
      mission.failure_reason ? ["The mission failed: ", { strong: mission.failure_reason }, "."] : ["The mission failed."],
    );
  }
  return sentences;
}

/** Incidents of the highest level first, then the earliest. */
export function mostSevere(incidents: IncidentListItem[]): IncidentListItem | null {
  return (
    [...incidents].sort(
      (a, b) => LEVEL_RANK[b.level] - LEVEL_RANK[a.level] || compareSiteTime(a.opened_at, b.opened_at),
    )[0] ?? null
  );
}
