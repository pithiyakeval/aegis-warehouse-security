import type { Metadata } from "next";
import { Suspense } from "react";

import { AnalystDesk, type DeskCapability, type DeskMission } from "@/components/analyst/analyst-desk";
import { Reveal, RevealFallback, Workspace } from "@/components/motion";
import { WorkspaceHeader } from "@/components/ui/layout";
import { ProvenanceTags } from "@/components/ui/marks";
import { ApiFailureState, EmptyState, Skeleton } from "@/components/ui/states";
import { INVESTIGATION_ID, isMissionId, parseFocus } from "@/lib/analyst";
import { getFleetIncidents, getMissions } from "@/server/api/aegis";
import { analystCall, analystWaitLimitMs, apiGet, operatorKeyConfigured } from "@/server/api/client";
import { requireOperator } from "@/server/identity";
import { AnalystStatus, Health, SystemStatus } from "@/server/api/schemas";

export const metadata: Metadata = { title: "AI Analyst" };

export default function AnalystPage({ searchParams }: PageProps<"/analyst">) {
  return (
    <Workspace>
      <WorkspaceHeader
        eyebrow="Intelligence · AI Analyst"
        title="Investigation desk"
        description="Ask about a stored mission. A language model chooses read-only evidence tools, AEGIS runs them, and every cited ID is checked against what the tools returned before the answer is shown."
        aside={<ProvenanceTags kinds={["model", "read-only"]} />}
      />
      <Suspense
        fallback={
          <RevealFallback>
            <DeskSkeleton />
          </RevealFallback>
        }
      >
        <Reveal>
          <Desk searchParams={searchParams} />
        </Reveal>
      </Suspense>
    </Workspace>
  );
}

function one(value: string | string[] | undefined): string | undefined {
  return Array.isArray(value) ? value[0] : value;
}

async function Desk({ searchParams }: { searchParams: PageProps<"/analyst">["searchParams"] }) {
  const params = await searchParams;
  const user = await requireOperator(one(params.mission));
  const operator = operatorKeyConfigured();
  const [missions, incidents, system, status, health] = await Promise.all([
    getMissions(),
    getFleetIncidents(),
    apiGet("/system/status", SystemStatus),
    operator ? analystCall("GET", "/analyst/status", AnalystStatus) : null,
    apiGet("/health", Health, { authenticated: false }),
  ]);
  if (!missions.ok) return <ApiFailureState failure={missions} />;
  const permitted = missions.data.filter(m => user.operate.has(m.mission_id));
  if (!permitted.length) {
    return (
      <EmptyState title="No stored missions">
        The analyst investigates one stored mission at a time. Record or import a mission first.
      </EmptyState>
    );
  }

  const deskMissions: DeskMission[] = permitted.map((m) => ({
    id: m.mission_id,
    name: m.mission_name,
    simulated: m.simulated,
    status: m.status,
    frames: m.frame_count,
    incidents: incidents.ok
      ? incidents.data.incidents
          .filter((i) => i.mission_id === m.mission_id)
          .map((i) => ({ id: i.incident_id, level: i.level, title: i.title, location: i.location }))
      : [],
  }));
  const requested = one(params.mission);
  const mission =
    (requested && isMissionId(requested) && deskMissions.find((m) => m.id === requested)) || deskMissions[0];
  const focus = parseFocus(one(params.focus), mission?.incidents.map((i) => i.id) ?? []);

  const config = system.ok ? system.data.analyst : null;
  const probe = status?.ok ? status.data : null;
  // What this desk may do, and why not when it cannot. Reasons name no setting, key or address.
  const reason = !operator
    ? "This frontend holds no operator key, which the analyst's routes require. The analyst's configuration is shown; questions cannot be sent from here."
    : status && !status.ok
      ? `The analyst's status could not be read (${status.status ? `HTTP ${status.status}` : status.kind}${status.code ? ` · ${status.code}` : ""}).`
      : probe && !probe.ready
        ? probe.detail
        : null;
  const capability: DeskCapability = {
    canAsk: operator && Boolean(probe?.ready),
    reason,
    probed: Boolean(probe),
    provider: probe?.provider ?? config?.provider ?? null,
    model: probe?.model ?? config?.model ?? null,
    detail: probe?.detail ?? null,
    notice: probe?.notice ?? null,
    fallback: probe?.fallback
      ? { provider: probe.fallback.provider, model: probe.fallback.model, ready: probe.fallback.ready, detail: probe.fallback.detail }
      : config?.fallback
        ? { provider: config.fallback.provider, model: config.fallback.model, ready: null, detail: null }
        : null,
    tools: probe?.tools ?? [],
    maxRounds: probe?.max_rounds ?? null,
    maxToolCalls: probe?.max_tool_calls ?? null,
    modelTimeoutSeconds: config?.timeout_seconds ?? null,
    waitLimitMs: analystWaitLimitMs(),
    rateLimitPerMinute: system.ok ? system.data.access.analyst_rate_limit_per_minute : null,
    statusRequestId: status?.ok ? status.requestId : (status?.requestId ?? null),
  };

  return (
    <AnalystDesk
      missions={deskMissions}
      initialMission={mission?.id ?? ""}
      initialFocus={focus}
      initialJob={mission?.id === requested && INVESTIGATION_ID.test(one(params.job) ?? "") ? one(params.job) : undefined}
      worker={health.ok && health.data.journal === "durable" ? health.data.worker : undefined}
      capability={capability}
      incidentsReadable={incidents.ok}
    />
  );
}

function DeskSkeleton() {
  return (
    <div aria-busy="true" aria-label="Loading the investigation desk" className="grid gap-6 xl:grid-cols-[17rem_minmax(0,1fr)_24rem]">
      <div className="panel hidden p-5 xl:block">
        <Skeleton className="h-3 w-20" />
        <Skeleton className="mt-4 h-9 w-full" />
        <Skeleton className="mt-6 h-3 w-24" />
        <Skeleton className="mt-4 h-9 w-full" />
      </div>
      <div className="panel p-6">
        <Skeleton className="h-4 w-48" />
        <Skeleton className="mt-6 h-24 w-full" />
        <Skeleton className="mt-6 h-28 w-full" />
      </div>
      <div className="panel hidden p-5 xl:block">
        <Skeleton className="h-3 w-28" />
        <Skeleton className="mt-6 h-40 w-full" />
      </div>
    </div>
  );
}
