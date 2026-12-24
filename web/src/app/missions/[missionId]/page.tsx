import { ArrowLeft, ArrowRight, ArrowUpRight } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";

import { Limitations } from "@/components/evidence/frame-inspector";
import { type BrowserFailure, type EvidenceResult, type FramesResult, MissionRecord } from "@/components/missions/mission-record";
import { Reveal, RevealFallback, Workspace } from "@/components/motion";
import { Section } from "@/components/ui/layout";
import { IdRef, MISSION_STATUS, type ProvenanceKind, ProvenanceTags, ReviewBadge, SeverityMarker, StateDot } from "@/components/ui/marks";
import { ApiFailureState, EmptyState, Skeleton, TextLink } from "@/components/ui/states";
import { cn } from "@/lib/cn";
import { compareQueue } from "@/lib/incidents";
import { formatDuration, frameIdFromParams, frameSearchFromParams, MAX_ID_LENGTH, placesOf } from "@/lib/missions";
import { formatSiteTime, formatUtc } from "@/lib/time";
import { getFrameEvidence, getMissionDetail, getMissionFrames, getMissionPicture, type MissionPicture } from "@/server/api/aegis";
import type { ApiFailure } from "@/server/api/client";
import { Mission, type MissionDetail } from "@/server/api/schemas";

export const metadata: Metadata = { title: "Mission record" };

type Params = PageProps<"/missions/[missionId]">;

export default function MissionPage({ params, searchParams }: Params) {
  return (
    <Workspace>
      <Link
        href="/missions"
        transitionTypes={["nav-back"]}
        className="group mb-10 inline-flex items-center gap-2 text-sm text-ink-3 transition-colors hover:text-ink"
      >
        <ArrowLeft className="size-4 transition-transform group-hover:-translate-x-0.5" aria-hidden="true" />
        Mission registry
      </Link>
      <Suspense
        fallback={
          <RevealFallback>
            <RecordSkeleton />
          </RevealFallback>
        }
      >
        <Reveal>
          <Record params={params} searchParams={searchParams} />
        </Reveal>
      </Suspense>
    </Workspace>
  );
}

/** Only what the browser needs of a failure, with its failure state rendered here on the server. */
const forBrowser = (failure: ApiFailure): BrowserFailure => ({
  ok: false,
  kind: failure.kind,
  message: failure.message,
  code: failure.code,
  view: <ApiFailureState failure={failure} />,
});

async function Record({ params, searchParams }: Params) {
  const [{ missionId: raw }, query] = await Promise.all([params, searchParams]);
  let missionId = raw;
  try {
    missionId = decodeURIComponent(raw); // tolerate a still-encoded segment; never throw on a stray "%"
  } catch {
    missionId = raw;
  }
  if (!missionId || missionId.length > MAX_ID_LENGTH) {
    return <EmptyState title="That is not a mission ID." action={<TextLink href="/missions">Back to the registry</TextLink>} />;
  }

  const detail = await getMissionDetail(missionId);
  if (!detail.ok) {
    if (detail.kind === "not_found" || detail.kind === "invalid_request") {
      return (
        <EmptyState title={`Mission ${missionId} is not stored.`} action={<TextLink href="/missions">Back to the mission registry</TextLink>}>
          {detail.kind === "not_found"
            ? "The AEGIS API has no mission with this ID. It may have been removed."
            : `The AEGIS API rejected “${missionId}” as a mission reference. Mission IDs look like AEGIS-SYN-010.`}
        </EmptyState>
      );
    }
    return <ApiFailureState failure={detail} />;
  }
  const m = detail.data;

  const { search, ignored } = frameSearchFromParams(query);
  const frameId = frameIdFromParams(query);
  const [picture, framePage, evidence] = await Promise.all([
    // the same mission object the Command Centre reads, so both share one cached picture
    getMissionPicture(Mission.parse(m)),
    getMissionFrames(m.mission_id, {
      search: search.q,
      location: search.location,
      start_time: search.from,
      end_time: search.to,
      page: search.page,
    }),
    frameId ? getFrameEvidence(frameId) : null,
  ]);

  const frames: FramesResult = framePage.ok
    ? {
        ok: true,
        // stored metadata stays on the server
        items: framePage.data.items.map((f) => ({
          ...f,
          metadata: {},
          correlation: f.correlation ? { ...f.correlation, telemetry: f.correlation.telemetry ? { ...f.correlation.telemetry, metadata: {} } : null } : null,
        })),
        page: framePage.data.pagination.page,
        totalPages: framePage.data.pagination.total_pages,
        totalItems: framePage.data.pagination.total_items,
      }
    : forBrowser(framePage);

  let inspected: EvidenceResult | null = null;
  if (frameId && evidence) {
    if (!evidence.ok) inspected = { id: frameId, result: forBrowser(evidence) };
    else if (evidence.data.frame.mission_id !== m.mission_id) {
      inspected = {
        id: frameId,
        result: {
          ok: false,
          kind: "not_found",
          code: null,
          message: `This frame belongs to mission ${evidence.data.frame.mission_id}, not to ${m.mission_id}.`,
          view: null,
        },
      };
    } else inspected = { id: frameId, result: { ok: true, data: evidence.data } };
  }

  const data = {
    frames: picture.frames.map((f) => ({ ...f, metadata: {} })),
    telemetry: picture.telemetry.map((t) => ({ ...t, metadata: {} })),
    incidents: picture.incidents,
    events: picture.events,
    hits: picture.hits,
    notifications: picture.notifications,
  };

  return (
    <>
      <RecordHeader m={m} picture={picture} />
      {picture.gaps.length ? <GapsNotice gaps={picture.gaps} /> : null}
      <MissionRecord
        missionId={m.mission_id}
        simulated={m.simulated}
        data={data}
        analysis={picture.analysis}
        overview={<Overview m={m} picture={picture} />}
        frames={frames}
        search={search}
        ignored={ignored}
        places={placesOf([...picture.frames, ...picture.telemetry])}
        frameId={frameId}
        evidence={inspected}
      />
      <p className="mt-16 text-center text-[0.6875rem] leading-relaxed text-ink-4">
        AEGIS · stored records only · frames are text descriptions, not video · no live drone, camera or stream is connected ·
        read {formatUtc(picture.fetchedAt)}
      </p>
    </>
  );
}

function provenanceKinds(m: MissionDetail, picture: MissionPicture): ProvenanceKind[] {
  const kinds: ProvenanceKind[] = ["stored", m.simulated ? "simulated" : "recorded"];
  if (picture.analysis) kinds.push("deterministic");
  if (picture.analysis?.provenance.simulated_perception) kinds.push("text-perception");
  kinds.push("read-only");
  return kinds;
}

function RecordHeader({ m, picture }: { m: MissionDetail; picture: MissionPicture }) {
  const status = MISSION_STATUS[m.status];
  const awaiting = picture.incidents.filter((i) => i.review_status === "NEW").length;
  const id = encodeURIComponent(m.mission_id);
  const facts = [
    { label: "Drone", value: m.drone_id, mono: true },
    { label: "Camera", value: m.source_id, mono: true },
    { label: "Property", value: m.property_id, mono: true },
    { label: "Started (site)", value: formatSiteTime(m.started_at, { year: true }), mono: true },
    { label: "Duration", value: formatDuration(m.duration_seconds), mono: false },
    { label: "Frames · telemetry", value: `${m.frame_count} · ${m.telemetry_count}`, mono: true },
  ];
  return (
    <header className="pb-10">
      <p className="eyebrow">Mission record · Mission Control</p>
      <div className="mt-5 flex flex-wrap items-center gap-x-4 gap-y-3">
        <span className="flex items-center gap-2 text-sm text-ink">
          <StateDot tone={status.tone} />
          {status.label}
        </span>
        <IdRef id={m.mission_id} kind="mission" className="text-sm" />
        <ProvenanceTags kinds={provenanceKinds(m, picture)} />
      </div>
      <div className="mt-5 flex flex-col gap-6 lg:flex-row lg:items-end lg:justify-between">
        <h1 className="max-w-4xl text-display font-semibold text-ink">{m.mission_name}</h1>
        <div className="flex flex-col gap-2.5 sm:flex-row sm:flex-wrap lg:shrink-0 lg:justify-end">
          {awaiting ? (
            <Link href={`/incidents?mission=${id}&review=NEW`} className="btn btn-primary">
              Review {awaiting} new incident{awaiting === 1 ? "" : "s"}
              <ArrowRight aria-hidden="true" className="size-4" />
            </Link>
          ) : null}
          <Link href={`/command?mission=${id}`} className="btn btn-secondary">
            Open in Command Centre
          </Link>
        </div>
      </div>
      {m.status === "FAILED" ? (
        <p role="status" className="mt-6 border-l-2 border-danger/70 bg-danger/[0.04] px-5 py-3 text-sm text-ink">
          <span className="font-medium">The mission failed.</span>{" "}
          <span className="text-ink-2">{m.failure_reason ?? "No failure reason was stored."}</span>
        </p>
      ) : null}
      <dl className="mt-8 grid grid-cols-2 gap-px overflow-hidden rounded-lg border border-line bg-line sm:grid-cols-3 2xl:grid-cols-6" aria-label="Mission facts">
        {facts.map(({ label, value, mono }) => (
          <div key={label} className="min-w-0 bg-canvas px-5 py-3">
            <dt className="label">{label}</dt>
            <dd className={cn("mt-1 text-sm text-ink [overflow-wrap:anywhere]", mono && "font-mono text-[0.8125rem]")}>
              {value}
            </dd>
          </div>
        ))}
      </dl>
    </header>
  );
}

function Overview({ m, picture }: { m: MissionDetail; picture: MissionPicture }) {
  const c = m.correlation;
  const uncorrelated = Math.max(0, m.frame_count - c.correlated_frames);
  const quality = [
    { label: "Exact", value: c.exact, fill: "bg-ok", tone: "ok" as const },
    { label: "Approximate", value: c.approximate, fill: "bg-attention", tone: "attention" as const },
    { label: "Missing", value: c.missing, fill: "bg-offline/60", tone: "offline" as const },
    { label: "Not correlated", value: uncorrelated, fill: "bg-surface-3", tone: "neutral" as const },
  ];
  const incidents = [...picture.incidents].sort(compareQueue);
  const metadata = Object.entries(m.metadata);
  const a = picture.analysis;

  return (
    <div className="grid gap-x-14 gap-y-4 xl:grid-cols-[minmax(0,1fr)_22rem]">
      <div className="min-w-0">
        <Section title="Lifecycle">
          <ol className="grid gap-px overflow-hidden rounded-lg border border-line bg-line sm:grid-cols-3">
            {[
              { label: "Created", value: "Stored", note: "mission registered through the API" },
              { label: "Started (site)", value: formatSiteTime(m.started_at, { year: true }), note: m.started_at ? "first stored moment" : "never started" },
              {
                label: m.status === "FAILED" ? "Failed (site)" : "Ended (site)",
                value: formatSiteTime(m.ended_at, { year: true }),
                note: m.ended_at ? formatDuration(m.duration_seconds) : m.status === "PROCESSING" ? "no end stored yet" : "not ended",
              },
            ].map((step) => (
              <li key={step.label} className="bg-canvas px-5 py-4">
                <p className="label">{step.label}</p>
                <p className="mt-1.5 font-mono text-sm text-ink">{step.value}</p>
                <p className="mt-1 text-xs text-ink-3">{step.note}</p>
              </li>
            ))}
          </ol>
          {m.status === "PROCESSING" ? (
            <p className="mt-3 text-xs text-ink-3">“Running” is the stored status (started, not yet closed). No live link to the drone exists.</p>
          ) : null}
        </Section>

        <Section title="Frame ↔ telemetry correlation" meta={c.up_to_date ? "up to date with stored frames" : "stale: frames changed since it ran"}>
          <div className="flex h-2 gap-[2px] overflow-hidden rounded-full bg-surface-2" aria-hidden="true">
            {quality.map((q) => (q.value ? <span key={q.label} className={cn("rounded-full", q.fill)} style={{ flexGrow: q.value }} /> : null))}
          </div>
          <ul className="mt-4 grid grid-cols-2 gap-x-6 gap-y-3 text-sm sm:grid-cols-4" aria-label="Frames by correlation quality">
            {quality.map((q) => (
              <li key={q.label}>
                <span className="flex items-center gap-2 text-xs text-ink-3">
                  <StateDot tone={q.tone} />
                  {q.label}
                </span>
                <span className="mt-1 block font-mono text-lg text-ink tabular-nums">{q.value}</span>
              </li>
            ))}
          </ul>
          <p className="mt-4 text-xs leading-relaxed text-ink-3">
            {c.correlated_frames} of {m.frame_count} frames carry a stored correlation result; “missing” means no telemetry record
            fell within the tolerance. The match is made by the API
            (operator-only); this frontend only reads it.
            {!c.up_to_date ? " The stored result predates the current frames and should be run again by an operator." : ""}
          </p>
        </Section>

        <Section title={`Incidents · ${incidents.length}`} meta={incidents.length ? <Link className="text-accent-ink hover:text-accent-hover" href={`/incidents?mission=${encodeURIComponent(m.mission_id)}`}>Open in the queue</Link> : undefined}>
          {incidents.length ? (
            <ul className="panel divide-y divide-line/70 overflow-hidden">
              {incidents.map((i) => (
                <li key={i.incident_id} className="group relative flex flex-wrap items-center gap-x-4 gap-y-2 px-5 py-3.5 transition-colors hover:bg-white/[0.025]">
                  <SeverityMarker level={i.level} />
                  <span className="min-w-0 flex-1">
                    <Link
                      href={`/incidents/${encodeURIComponent(i.incident_id)}`}
                      transitionTypes={["nav-forward"]}
                      className="block truncate text-sm font-medium text-ink transition-colors group-hover:text-accent-ink after:absolute after:inset-0 after:content-['']"
                    >
                      {i.title}
                    </Link>
                    <span className="mt-0.5 block font-mono text-xs text-ink-3">
                      {i.incident_id} · {i.location} · {formatSiteTime(i.opened_at)}
                    </span>
                  </span>
                  <ReviewBadge status={i.review_status} />
                  <ArrowUpRight aria-hidden="true" className="size-4 text-ink-4 transition-colors group-hover:text-accent-ink" />
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-sm text-ink-3">
              {a ? "The analysis raised no incident for this mission." : "No incident: this mission has not been analysed."}
            </p>
          )}
        </Section>
      </div>

      <aside className="min-w-0" aria-label="Analysis and stored metadata">
        <Section title="Analysis">
          {a ? (
            <dl className="grid grid-cols-[max-content_1fr] gap-x-6 gap-y-2.5 text-sm">
              <dt className="label pt-0.5">Version</dt>
              <dd className="font-mono text-ink">v{a.analysis.analysis_version}</dd>
              <dt className="label pt-0.5">Analysed</dt>
              <dd className="font-mono text-xs text-ink">{formatUtc(a.analysis.analysed_at)}</dd>
              <dt className="label pt-0.5">Reader</dt>
              <dd className="text-ink-2">{a.analysis.reader}</dd>
              <dt className="label pt-0.5">Counts</dt>
              <dd className="text-ink-2">
                {a.analysis.detection_count} detections · {a.analysis.hit_count} rule hits · {a.analysis.incident_count} incidents
              </dd>
            </dl>
          ) : (
            <p className="text-sm text-ink-3">Never analysed. Analysis is an operator-only API call; nothing here can run it.</p>
          )}
        </Section>
        <Section title="Stored metadata · verbatim">
          {metadata.length ? (
            <dl className="space-y-3 text-sm">
              {metadata.map(([key, value]) => (
                <div key={key} className="min-w-0">
                  <dt className="font-mono text-xs text-ink-3">{key}</dt>
                  <dd className="mt-0.5 break-words text-ink-2">{typeof value === "string" ? value : JSON.stringify(value)}</dd>
                </div>
              ))}
            </dl>
          ) : (
            <p className="text-sm text-ink-3">No metadata is stored with this mission.</p>
          )}
        </Section>
        <Limitations
          items={[
            "Stored records only: no live drone, camera or stream is connected.",
            "Frames are text descriptions; no image or video is stored or analysed.",
            "Creating, starting, closing, correlating and analysing a mission are operator-only API calls; this frontend holds a read-only key.",
          ]}
        />
      </aside>
    </div>
  );
}

function GapsNotice({ gaps }: { gaps: MissionPicture["gaps"] }) {
  return (
    <div role="status" className="mb-8 border-l-2 border-attention/60 bg-attention/[0.04] px-5 py-4 text-sm">
      <p className="font-medium text-ink">Part of this mission could not be read; the tabs below leave it out.</p>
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

function RecordSkeleton() {
  return (
    <div aria-busy="true" aria-label="Loading the mission record">
      <Skeleton className="h-3 w-48" />
      <div className="mt-6 flex gap-3">
        <Skeleton className="h-5 w-24" />
        <Skeleton className="h-5 w-48" />
      </div>
      <Skeleton className="mt-6 h-10 w-2/3" />
      <Skeleton className="mt-8 h-16 w-full rounded-lg" />
      <div className="mt-12 flex gap-6 border-b border-line pb-3">
        {Array.from({ length: 6 }, (_, i) => (
          <Skeleton key={i} className="h-4 w-20" />
        ))}
      </div>
      <Skeleton className="mt-10 h-24 w-full max-w-3xl rounded-lg" />
      <Skeleton className="mt-8 h-5 w-3/4 max-w-2xl" />
    </div>
  );
}
