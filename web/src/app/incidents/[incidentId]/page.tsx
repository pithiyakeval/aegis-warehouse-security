import { ArrowLeft } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";

import { DossierWorkspace } from "@/components/incidents/dossier";
import { Reveal, RevealFallback, Workspace } from "@/components/motion";
import { FactList } from "@/components/ui/layout";
import { IdRef, type ProvenanceKind, ProvenanceTags, ReviewBadge, SeverityMarker, StateDot } from "@/components/ui/marks";
import { ApiFailureState, EmptyState, Skeleton, TextLink } from "@/components/ui/states";
import { formatSiteTime, formatUtc } from "@/lib/time";
import { getIncidentDossier } from "@/server/api/aegis";
import type { IncidentDossier } from "@/server/api/schemas";

export const metadata: Metadata = { title: "Case dossier" };

const MAX_ID_LENGTH = 200;

export default function IncidentPage({ params }: PageProps<"/incidents/[incidentId]">) {
  return (
    <Workspace>
      <Link
        href="/incidents"
        transitionTypes={["nav-back"]}
        className="group mb-10 inline-flex items-center gap-2 text-sm text-ink-3 transition-colors hover:text-ink"
      >
        <ArrowLeft className="size-4 transition-transform group-hover:-translate-x-0.5" aria-hidden="true" />
        Incident queue
      </Link>
      <Suspense
        fallback={
          <RevealFallback>
            <DossierSkeleton />
          </RevealFallback>
        }
      >
        <Reveal>
          <Dossier params={params} />
        </Reveal>
      </Suspense>
    </Workspace>
  );
}

async function Dossier({ params }: { params: Promise<{ incidentId: string }> }) {
  const { incidentId: raw } = await params;
  let incidentId = raw;
  try {
    incidentId = decodeURIComponent(raw); // tolerate a still-encoded segment; never throw on a stray "%"
  } catch {
    incidentId = raw;
  }
  if (!incidentId || incidentId.length > MAX_ID_LENGTH) {
    return <EmptyState title="That is not an incident ID." action={<TextLink href="/incidents">Back to the queue</TextLink>} />;
  }
  const result = await getIncidentDossier(incidentId);
  if (!result.ok) {
    if (result.kind === "not_found") {
      return (
        <EmptyState
          title={`Incident ${incidentId} is not stored.`}
          action={<TextLink href="/incidents">Back to the incident queue</TextLink>}
        >
          The AEGIS API has no incident with this ID. It may belong to a mission that was re-analysed or removed.
        </EmptyState>
      );
    }
    if (result.kind === "invalid_request") {
      // The API decides what an incident ID looks like; this page only reports its verdict.
      return (
        <EmptyState
          title="That is not an incident ID."
          action={<TextLink href="/incidents">Back to the incident queue</TextLink>}
        >
          The AEGIS API rejected “{incidentId}” as an incident reference. Incident IDs look like
          AEGIS-SYN-010-I003.
        </EmptyState>
      );
    }
    return <ApiFailureState failure={result} />;
  }
  const d = result.data;
  return (
    <>
      <DossierHeader d={d} />
      <div className="grid gap-x-12 gap-y-12 xl:grid-cols-[minmax(0,1fr)_18rem]">
        <div className="min-w-0">
          <DossierWorkspace dossier={d} />
        </div>
        <CaseFacts d={d} />
      </div>
    </>
  );
}

function provenanceKinds(d: IncidentDossier): ProvenanceKind[] {
  const kinds: ProvenanceKind[] = ["stored", d.provenance.source === "SIMULATED" ? "simulated" : "recorded", "deterministic"];
  if (d.provenance.simulated_perception) kinds.push("text-perception");
  return kinds;
}

function DossierHeader({ d }: { d: IncidentDossier }) {
  const i = d.incident;
  return (
    <header className="pb-12">
      <p className="eyebrow">
        Case dossier · {d.mission.mission_name}
      </p>
      <div className="mt-5 flex flex-wrap items-center gap-x-4 gap-y-3">
        <SeverityMarker level={i.level} size="lg" />
        <IdRef id={i.incident_id} kind="incident" className="text-sm" />
        <ReviewBadge status={d.review.status} />
        <span className="flex items-center gap-1.5 text-xs text-ink-2">
          <StateDot tone={i.auto_status === "OPEN" ? "attention" : "offline"} />
          {i.auto_status === "OPEN" ? "Open (automatic status)" : "Closed (automatic status)"}
        </span>
      </div>
      <h1 className="mt-5 max-w-4xl text-display font-semibold text-ink">{i.title}</h1>
      <div className="mt-5 flex flex-wrap items-center gap-x-6 gap-y-3 text-sm text-ink-2">
        <span>{i.location}</span>
        <span className="font-mono text-xs">opened {formatSiteTime(i.opened_at, { year: true })} site time</span>
        <ProvenanceTags kinds={provenanceKinds(d)} />
      </div>
    </header>
  );
}

function CaseFacts({ d }: { d: IncidentDossier }) {
  const i = d.incident;
  const m = d.mission;
  return (
    <aside className="xl:sticky xl:top-8 xl:self-start" aria-label="Case facts">
      <div className="panel px-6 py-6">
        <p className="eyebrow mb-5">Case facts</p>
        <FactList
          layout="stacked"
          facts={[
            { label: "Mission", value: <span className="block"><IdRef id={m.mission_id} kind="mission" /><Link href={`/missions/${encodeURIComponent(m.mission_id)}`} className="mt-1.5 block text-sm text-ink-2 transition-colors hover:text-accent-ink">{m.mission_name}</Link></span> },
            { label: "Drone", value: <span className="font-mono text-sm">{m.drone_id}</span> },
            { label: "Location", value: i.location },
            { label: "Opened", value: <span className="font-mono text-xs">{formatSiteTime(i.opened_at)}</span>, hint: "site time" },
            { label: "Last seen", value: <span className="font-mono text-xs">{formatSiteTime(i.last_seen)}</span>, hint: "site time" },
            {
              label: "Closed",
              value: i.closed_at ? <span className="font-mono text-xs">{formatSiteTime(i.closed_at)}</span> : <span className="text-ink-3">still open at mission end</span>,
            },
            { label: "Rules", value: i.rule_ids.map((r) => `Rule ${r}`).join(", ") },
            { label: "Assignee", value: d.review.assignee ?? <span className="text-ink-3">unassigned</span> },
          ]}
        />
      </div>
      <p className="mt-4 px-1 text-xs leading-relaxed text-ink-4">
        Analysis v{d.analysis.analysis_version}, {formatUtc(d.analysis.analysed_at)}. Event times are site-local, as
        recorded.
      </p>
    </aside>
  );
}

function DossierSkeleton() {
  return (
    <div aria-busy="true" aria-label="Loading the case dossier">
      <Skeleton className="h-3 w-48" />
      <div className="mt-6 flex gap-3">
        <Skeleton className="h-5 w-24" />
        <Skeleton className="h-5 w-48" />
      </div>
      <Skeleton className="mt-6 h-10 w-2/3" />
      <Skeleton className="mt-5 h-4 w-1/3" />
      <div className="mt-14 grid gap-12 xl:grid-cols-[minmax(0,1fr)_18rem]">
        <div>
          <div className="flex gap-6 border-b border-line pb-3">
            {Array.from({ length: 6 }, (_, i) => (
              <Skeleton key={i} className="h-4 w-20" />
            ))}
          </div>
          <Skeleton className="mt-10 h-5 w-full max-w-2xl" />
          <Skeleton className="mt-3 h-5 w-5/6 max-w-2xl" />
          <Skeleton className="mt-10 h-5 w-3/4 max-w-2xl" />
        </div>
        <Skeleton className="h-72 w-full" />
      </div>
    </div>
  );
}
