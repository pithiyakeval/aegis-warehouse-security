import type { Metadata } from "next";
import { Suspense } from "react";

import { MissionRegistry } from "@/components/missions/registry";
import { Reveal, RevealFallback, Workspace } from "@/components/motion";
import { WorkspaceHeader } from "@/components/ui/layout";
import { ProvenanceTags } from "@/components/ui/marks";
import { ApiFailureState, EmptyState, Skeleton, TextLink } from "@/components/ui/states";
import { fleetSummaries } from "@/lib/command";
import { getFleetIncidents, getMissions } from "@/server/api/aegis";

export const metadata: Metadata = { title: "Mission Control" };

export default function MissionsPage() {
  return (
    <Workspace>
      <WorkspaceHeader
        eyebrow="Operations · Mission Control"
        title="Mission registry"
        description="Every stored drone mission: its lifecycle, its frames and the incidents its analysis raised. Open one for its patrol, recorded flight, frames, telemetry, events and provenance."
        aside={<ProvenanceTags kinds={["stored", "read-only"]} />}
      />
      <Suspense
        fallback={
          <RevealFallback>
            <RegistrySkeleton />
          </RevealFallback>
        }
      >
        <Reveal>
          <Registry />
        </Reveal>
      </Suspense>
    </Workspace>
  );
}

async function Registry() {
  // the missions and the fleet's incidents (one batched read), side by side
  const [missions, fleet] = await Promise.all([getMissions(), getFleetIncidents()]);
  if (!missions.ok) return <ApiFailureState failure={missions} />;
  if (missions.data.length === 0) {
    return (
      <EmptyState title="No missions are stored yet." action={<TextLink href="/system">Check the platform</TextLink>}>
        Missions are created and imported through the AEGIS API with the operator key. This frontend holds a read-only key, so
        nothing can be created here.
      </EmptyState>
    );
  }

  const summaries = fleet.ok ? fleetSummaries(missions.data.map((m) => m.mission_id), fleet.data.incidents) : null;
  const partial = fleet.ok
    ? fleet.data.failures.length
      ? `Incidents of ${fleet.data.failures.length} mission${fleet.data.failures.length === 1 ? "" : "s"} could not be read; their counts below are incomplete.`
      : fleet.data.missionsTruncated
        ? "The API read incidents of its most recent missions only; older missions show none."
        : null
    : `Incidents could not be read (${fleet.message}). The registry lists missions without their incident counts.`;

  return (
    <>
      {partial ? (
        <p role="status" className="mb-8 rounded-[var(--radius-panel)] border border-attention/30 px-6 py-4 text-sm font-medium text-ink">
          {partial}
        </p>
      ) : null}
      <MissionRegistry missions={missions.data.map((m) => ({ ...m, metadata: {} }))} incidents={summaries} />
      <p className="mt-10 text-center text-[0.6875rem] leading-relaxed text-ink-4">
        AEGIS · stored records only · no live drone, camera or stream is connected · missions are created, started and closed
        through the API with the operator key, never from this frontend
      </p>
    </>
  );
}

function RegistrySkeleton() {
  return (
    <div aria-busy="true" aria-label="Loading the mission registry">
      <div className="grid grid-cols-2 gap-12 border-y border-line py-8 sm:grid-cols-4">
        {[0, 1, 2, 3].map((i) => (
          <div key={i}>
            <Skeleton className="h-9 w-16" />
            <Skeleton className="mt-3 h-3 w-32" />
          </div>
        ))}
      </div>
      <div className="flex gap-3 py-8">
        <Skeleton className="h-10 w-80" />
        <Skeleton className="h-10 w-72" />
      </div>
      <div className="panel overflow-hidden">
        {Array.from({ length: 8 }, (_, i) => (
          <div key={i} className="flex items-center gap-8 border-b border-line/70 px-5 py-5">
            <Skeleton className="h-3 w-20" />
            <div className="flex-1">
              <Skeleton className="h-4 w-2/3" />
              <Skeleton className="mt-2 h-3 w-48" />
            </div>
            <Skeleton className="h-5 w-20" />
          </div>
        ))}
      </div>
    </div>
  );
}
