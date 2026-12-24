import type { Metadata } from "next";
import { Suspense } from "react";

import { IncidentQueue } from "@/components/incidents/incident-queue";
import { Reveal, RevealFallback, Workspace } from "@/components/motion";
import { WorkspaceHeader } from "@/components/ui/layout";
import { ProvenanceTags } from "@/components/ui/marks";
import { ApiFailureState, EmptyState, Skeleton } from "@/components/ui/states";
import { getFleetIncidents } from "@/server/api/aegis";

export const metadata: Metadata = { title: "Incident Intelligence" };

export default function IncidentsPage() {
  return (
    <Workspace>
      <WorkspaceHeader
        eyebrow="Operations · Incident Intelligence"
        title="Incident queue"
        description="Every incident stored by the deterministic analysis of a mission. Open one to examine its case dossier: timeline, evidence chain, frames, notifications, review and provenance."
        aside={<ProvenanceTags kinds={["stored", "deterministic", "read-only"]} />}
      />
      <Suspense
        fallback={
          <RevealFallback>
            <QueueSkeleton />
          </RevealFallback>
        }
      >
        <Reveal>
          <Queue />
        </Reveal>
      </Suspense>
    </Workspace>
  );
}

async function Queue() {
  const result = await getFleetIncidents();
  if (!result.ok) return <ApiFailureState failure={result} />;
  const { missions, incidents, failures, missionsTruncated } = result.data;

  if (missions.length === 0) {
    return (
      <EmptyState title="No missions are stored.">
        Incidents come from analysed missions. The connected AEGIS API has none yet.
      </EmptyState>
    );
  }
  return (
    <>
      {missionsTruncated ? (
        <p role="status" className="mb-8 rounded-[var(--radius-panel)] border border-attention/30 px-6 py-4 text-sm font-medium text-ink">
          The API read only its most recent missions; incidents of the oldest missions are not in this queue.
        </p>
      ) : null}
      {failures.length ? (
        <div role="status" className="mb-8 rounded-[var(--radius-panel)] border border-attention/30 px-6 py-4 text-sm">
          <p className="font-medium text-ink">
            Incidents of {failures.length} mission{failures.length === 1 ? "" : "s"} could not be read; the queue
            below is incomplete.
          </p>
          <ul className="mt-2 space-y-1 text-ink-2">
            {failures.map(({ mission, failure }) => (
              <li key={mission.mission_id}>
                <span className="font-mono text-xs">{mission.mission_id}</span>: {failure.message}
                {failure.requestId ? <span className="font-mono text-xs text-ink-4"> (request {failure.requestId})</span> : null}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {incidents.length === 0 ? (
        <EmptyState title="No incident is stored.">
          {missions.length} mission{missions.length === 1 ? " is" : "s are"} stored, but none has an incident. Incidents
          appear once a mission has been analysed and a security rule matched.
        </EmptyState>
      ) : (
        <IncidentQueue incidents={incidents} missions={missions} />
      )}
    </>
  );
}

function QueueSkeleton() {
  return (
    <div aria-busy="true" aria-label="Loading the incident queue">
      <div className="grid gap-12 border-y border-line py-8 md:grid-cols-4">
        {[0, 1, 2, 3].map((i) => (
          <div key={i}>
            <Skeleton className="h-9 w-16" />
            <Skeleton className="mt-3 h-3 w-32" />
          </div>
        ))}
      </div>
      <div className="flex gap-3 py-8">
        <Skeleton className="h-10 w-80" />
        <Skeleton className="h-10 w-64" />
      </div>
      <div className="panel space-y-0 overflow-hidden">
        {Array.from({ length: 8 }, (_, i) => (
          <div key={i} className="flex items-center gap-8 border-b border-line/70 px-5 py-5">
            <Skeleton className="h-3 w-20" />
            <div className="flex-1">
              <Skeleton className="h-4 w-2/3" />
              <Skeleton className="mt-2 h-3 w-40" />
            </div>
            <Skeleton className="h-5 w-20" />
          </div>
        ))}
      </div>
    </div>
  );
}
