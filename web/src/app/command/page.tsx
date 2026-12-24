import { ArrowRight } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";

import { CommandCentre } from "@/components/command/command-centre";
import { MissionTrigger, type MissionOption } from "@/components/command/palette";
import { Reveal, RevealFallback, Workspace } from "@/components/motion";
import { WorkspaceHeader } from "@/components/ui/layout";
import { LevelMark } from "@/components/ui/level-mark";
import { ProvenanceTags } from "@/components/ui/marks";
import { LEVEL_TEXT } from "@/components/ui/severity";
import { ApiFailureState, EmptyState, Skeleton, TextLink } from "@/components/ui/states";
import { type BriefSentence, missionBriefing } from "@/lib/briefing";
import { cn } from "@/lib/cn";
import { fleetSummaries, levelCounts } from "@/lib/command";
import { compareSiteTime, formatSiteShort, formatUtc } from "@/lib/time";
import { LEVEL_GLYPH, LEVELS } from "@/lib/vocabulary";
import { getFleetIncidents, getMissionPicture, getMissions, type MissionPicture } from "@/server/api/aegis";
import type { Mission } from "@/server/api/schemas";

export const metadata: Metadata = { title: "Command Centre" };

export default function CommandPage({ searchParams }: PageProps<"/command">) {
  return (
    <Workspace>
      <WorkspaceHeader
        eyebrow="Operations · Command Centre"
        title="Command Centre"
        description="One stored mission at a time: its figures, filters, recorded patrol and flight, what needs review, and how the picture was produced."
        aside={<ProvenanceTags kinds={["stored", "deterministic", "read-only"]} />}
      />
      <Suspense
        fallback={
          <RevealFallback>
            <CommandSkeleton />
          </RevealFallback>
        }
      >
        <Reveal>
          <Command searchParams={searchParams} />
        </Reveal>
      </Suspense>
    </Workspace>
  );
}

/** Most recent first: the default mission is the latest one flown. */
function byRecency(a: Mission, b: Mission) {
  return compareSiteTime(b.started_at ?? "", a.started_at ?? "") || a.mission_id.localeCompare(b.mission_id);
}

async function Command({ searchParams }: { searchParams: PageProps<"/command">["searchParams"] }) {
  const params = await searchParams;
  const requested = typeof params.mission === "string" ? params.mission.slice(0, 200) : null;

  const missions = await getMissions();
  if (!missions.ok) return <ApiFailureState failure={missions} />;
  if (missions.data.length === 0) {
    return (
      <EmptyState title="No missions are stored yet." action={<TextLink href="/system">Check the platform</TextLink>}>
        The Command Centre shows a stored mission. Import or analyse one, and it will appear here.
      </EmptyState>
    );
  }
  const ordered = [...missions.data].sort(byRecency);
  const mission = requested ? ordered.find((m) => m.mission_id === requested) : ordered.find(m => !m.simulated) ?? ordered[0];
  if (!mission) {
    return (
      <EmptyState title={`Mission ${requested} is not stored.`} action={<TextLink href="/command">Open the latest mission</TextLink>}>
        The AEGIS API has no mission with this ID.
      </EmptyState>
    );
  }

  // the mission's records and the fleet's incidents (one batched read), side by side
  const [picture, fleetResult] = await Promise.all([getMissionPicture(mission), getFleetIncidents()]);
  const options: MissionOption[] = ordered.map((m) => ({
    id: m.mission_id,
    name: m.mission_name,
    status: m.status,
    simulated: m.simulated,
    startedAt: m.started_at,
    frames: m.frame_count,
  }));
  // Only what the page renders crosses to the browser: stored metadata stays on the server.
  const data = {
    frames: picture.frames.map((f) => ({ ...f, metadata: {} })),
    telemetry: picture.telemetry.map((t) => ({ ...t, metadata: {} })),
    incidents: picture.incidents,
    events: picture.events,
    hits: picture.hits,
    notifications: picture.notifications,
  };

  const fleet = fleetResult.ok
    ? {
        summaries: fleetSummaries(
          ordered.map((m) => m.mission_id),
          fleetResult.data.incidents,
        ),
        unavailable: fleetResult.data.failures.length
          ? `${fleetResult.data.failures.length} mission${fleetResult.data.failures.length === 1 ? "" : "s"} could not be read`
          : fleetResult.data.missionsTruncated
            ? "only the most recent missions were read"
            : null,
      }
    : { summaries: null, unavailable: fleetResult.message };

  return (
    <div className="flex flex-col gap-(--space-section)">
      <CommandCentre
        key={mission.mission_id}
        data={data}
        missionId={mission.mission_id}
        missions={options}
        fleet={fleet}
        analysis={picture.analysis}
        simulated={mission.simulated}
      >
        <SituationSummary picture={picture} options={options} />
        {picture.gaps.length ? <GapsNotice gaps={picture.gaps} /> : null}
      </CommandCentre>
      <p className="text-center text-[0.6875rem] leading-relaxed text-ink-4">
        AEGIS · stored records only · frames are text descriptions, not video · no live drone, camera or stream is connected ·
        figures are counted from what the API served for this mission
      </p>
    </div>
  );
}

function SituationSummary({ picture, options }: { picture: MissionPicture; options: MissionOption[] }) {
  const { mission, incidents, frames, analysis } = picture;
  const briefing = missionBriefing({ mission, frameTimes: frames.map((f) => f.timestamp), incidents });
  const counts = levelCounts(incidents);
  const lastFrame = [...frames].sort((a, b) => compareSiteTime(a.timestamp, b.timestamp)).at(-1);
  const awaiting = incidents.filter((i) => i.review_status === "NEW").length;
  const basis = [
    { label: "Data", value: mission.simulated ? "Simulated" : "Recorded", tone: mission.simulated ? "text-simulated" : "text-ink" },
    { label: "Drone link", value: "Not connected", tone: "text-ink-2" },
    {
      label: "Perception",
      value:
        analysis?.analysis.perception_modality === "TEXT_DESCRIPTION"
          ? "Text descriptions"
          : analysis
            ? analysis.analysis.perception_modality
            : "Not analysed",
      tone: "text-ink-2",
    },
    { label: "Last observation", value: lastFrame ? formatSiteShort(lastFrame.timestamp, { withDay: true }) : "none", tone: "text-ink" },
  ];

  return (
    <section aria-label="Situation summary" className="grid gap-8 xl:grid-cols-[minmax(0,1fr)_21rem] xl:gap-x-16 xl:gap-y-10">
      {/* the briefing reads first; its severity tally rests on the line the panel's footnote rests on */}
      <div className="order-1 flex min-w-0 flex-col">
        <p className="label">Situation summary</p>
        <div className="mt-4 mb-7 max-w-[64ch] space-y-3 text-lg leading-relaxed text-ink-2 sm:text-xl sm:leading-[1.6]">
          {briefing.map((sentence, i) => (
            <p key={i}>
              <Sentence parts={sentence} />
            </p>
          ))}
        </div>
        <ul
          className="flex flex-wrap items-center gap-x-4 gap-y-2 border-t border-line pt-5 sm:gap-x-7 xl:mt-auto"
          aria-label="Incidents by severity"
        >
          {LEVELS.map((level) => (
            <li key={level} className="flex items-center gap-2 text-xs">
              <LevelMark level={level} size={10} />
              <span className={cn("font-semibold tracking-[0.08em]", LEVEL_TEXT[level])}>
                <span className="sr-only">{LEVEL_GLYPH[level]} </span>
                {level}
              </span>
              <span className="text-base font-medium text-ink tabular-nums">{counts[level]}</span>
            </li>
          ))}
        </ul>
      </div>

      {/* one panel for the mission in view: which mission, and what to do next */}
      <aside aria-label="Mission in view" className="sheet order-3 flex flex-col overflow-hidden md:grid md:grid-cols-2 xl:order-2 xl:flex">
        <MissionTrigger missions={options} currentId={mission.mission_id} inset />
        <div className="flex flex-col justify-center gap-2.5 border-line p-5 max-md:border-t md:border-l xl:border-t xl:border-l-0">
          {awaiting ? (
            <Link href={`/incidents?mission=${encodeURIComponent(mission.mission_id)}&review=NEW`} className="btn btn-primary w-full">
              Review {awaiting} new incident{awaiting === 1 ? "" : "s"}
              <ArrowRight aria-hidden="true" className="size-4" />
            </Link>
          ) : null}
          <Link href={`/incidents?mission=${encodeURIComponent(mission.mission_id)}`} className="btn btn-secondary w-full">
            Mission incidents in the queue
          </Link>
        </div>
        <p className="border-t border-line px-5 py-3.5 text-[0.6875rem] leading-relaxed text-ink-4 md:col-span-2 xl:mt-auto">
          Read {formatUtc(picture.fetchedAt)} · kept up to 2 minutes to respect the API&apos;s rate limit
          {picture.analysis ? ` · analysis v${picture.analysis.analysis.analysis_version}` : " · never analysed"}
        </p>
      </aside>

      {/* what the picture rests on: under the briefing on phones, across the whole case header on wide screens */}
      <dl
        className="order-2 grid grid-cols-2 gap-px overflow-hidden rounded-lg border border-line bg-line sm:grid-cols-4 xl:order-3 xl:col-span-2"
        aria-label="Data basis"
      >
        {basis.map(({ label, value, tone }) => (
          <div key={label} className="bg-canvas px-5 py-3">
            <dt className="label">{label}</dt>
            <dd className={cn("mt-1 truncate text-sm font-medium", tone)}>{value}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

function Sentence({ parts }: { parts: BriefSentence }) {
  return (
    <>
      {parts.map((part, i) =>
        typeof part === "string" ? (
          <span key={i}>{part}</span>
        ) : (
          <strong
            key={i}
            className={cn(
              "font-semibold",
              part.tone === "critical" ? "text-sev-critical" : part.tone === "accent" ? "text-accent-ink" : "text-ink",
            )}
          >
            {part.strong}
          </strong>
        ),
      )}
    </>
  );
}

function GapsNotice({ gaps }: { gaps: MissionPicture["gaps"] }) {
  return (
    <div role="status" className="border-l-2 border-attention/60 bg-attention/[0.04] px-5 py-4 text-sm">
      <p className="font-medium text-ink">Part of this mission could not be read; the figures below leave it out.</p>
      <ul className="mt-2 space-y-1 text-xs text-ink-2">
        {gaps.map(({ part, failure }) => (
          <li key={part}>
            <span className="text-ink">{part}</span>: {failure.message}
            {failure.requestId ? <span className="font-mono text-ink-4"> · request {failure.requestId}</span> : null}
          </li>
        ))}
      </ul>
    </div>
  );
}

function CommandSkeleton() {
  return (
    <div className="flex flex-col gap-14" aria-hidden="true">
      <div className="grid gap-8 xl:grid-cols-[minmax(0,1fr)_21rem] xl:gap-16">
        <Skeleton className="h-60 rounded-lg" />
        <Skeleton className="h-64 rounded-lg" />
      </div>
      <Skeleton className="h-24 rounded-lg" />
      <Skeleton className="h-36 rounded-lg" />
      <Skeleton className="h-72 rounded-lg" />
    </div>
  );
}
