"use client";

import { scopedTotals, simulationScope } from "@/lib/mission-origin";

import { Search, X } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useMemo, useState } from "react";

import { LevelMark } from "@/components/ui/level-mark";
import { MISSION_STATUS, StateDot } from "@/components/ui/marks";
import { LEVEL_FILL, LEVEL_TEXT } from "@/components/ui/severity";
import { cn } from "@/lib/cn";
import type { FleetMissionSummary } from "@/lib/command";
import {
  compareMissions,
  EMPTY_REGISTRY_FILTER,
  formatDuration,
  isRegistryFiltered,
  matchesRegistry,
  MISSION_SOURCES,
  MISSION_STATUSES,
  type RegistryFilter,
  registryFromParams,
  registryToParams,
  summariseMissions,
} from "@/lib/missions";
import { formatSiteTime } from "@/lib/time";
import { LEVEL_GLYPH, LEVELS } from "@/lib/vocabulary";
import type { Mission, MissionStatus } from "@/server/api/schemas";

const chipClass = (on: boolean) =>
  cn(
    "inline-flex h-10 items-center gap-2 rounded-[var(--radius-control)] border px-3 text-xs font-medium transition-colors",
    on ? "border-accent/50 bg-accent-wash text-ink" : "border-line text-ink-2 hover:border-line-strong hover:text-ink",
  );

/**
 * The mission registry: every stored mission, filtered on the client (the API offers no mission
 * filters, gap G10), with the incident mix read from the fleet's stored incidents. Filters live in
 * the URL. Nothing here starts, stops or changes a mission: those are operator-only writes.
 */
export function MissionRegistry({
  missions,
  incidents,
}: {
  missions: Mission[];
  /** Per-mission incident counts, or null when the fleet's incidents could not be read. */
  incidents: FleetMissionSummary[] | null;
}) {
  const params = useSearchParams();
  const [filter, setFilterState] = useState<RegistryFilter>(() => registryFromParams(new URLSearchParams(params)));

  const setFilter = (next: RegistryFilter) => {
    setFilterState(next);
    const query = registryToParams(next).toString();
    window.history.replaceState(window.history.state, "", query ? `?${query}` : window.location.pathname);
  };
  const toggleStatus = (status: MissionStatus) =>
    setFilter({
      ...filter,
      statuses: filter.statuses.includes(status) ? filter.statuses.filter((s) => s !== status) : [...filter.statuses, status],
    });

  const ordered = useMemo(() => [...missions].sort(compareMissions), [missions]);
  const visible = useMemo(() => ordered.filter((m) => matchesRegistry(m, filter)), [ordered, filter]);
  const simulated = simulationScope(missions,filter.source);
  const scoped = missions.filter(m=>m.simulated===simulated);
  const all = summariseMissions(scoped);
  const byMission = useMemo(() => new Map((incidents ?? []).map((s) => [s.id, s])), [incidents]);
  const totals = scopedTotals(incidents,new Set(scoped.map(m=>m.mission_id)));

  return (
    <div>
      {/* the fleet at a glance */}
      <div className="grid grid-cols-2 gap-x-6 gap-y-8 border-y border-line py-8 sm:grid-cols-4 xl:grid-cols-[repeat(4,max-content)_minmax(0,1fr)] xl:gap-x-12">
        <Figure value={all.total} label={`missions · ${all.simulated} simulated, ${all.recorded} recorded`} />
        <Figure value={all.frames} label="stored frames" />
        <Figure value={totals ? totals.incidents : "—"} label="stored incidents" />
        <Figure value={totals ? totals.awaiting : "—"} label="awaiting review (NEW)" tone={totals?.awaiting ? "text-accent-ink" : undefined} />
        <ul className="col-span-2 grid grid-cols-2 gap-x-6 gap-y-2 self-end text-xs sm:col-span-4 sm:grid-cols-4 xl:col-span-1 xl:grid-cols-2 xl:justify-self-end" aria-label="Missions by status">
          {MISSION_STATUSES.map((status) => (
            <li key={status} className="flex items-center gap-2">
              <StateDot tone={MISSION_STATUS[status].tone} />
              <span className="text-ink-2">{MISSION_STATUS[status].label}</span>
              <span className="font-mono text-ink">{all.byStatus[status]}</span>
            </li>
          ))}
        </ul>
      </div>

      {/* filters */}
      <div className="flex flex-wrap items-center gap-3 py-8" role="search" aria-label="Filter missions">
        <label className="relative w-full sm:w-auto sm:min-w-[16rem] sm:flex-[1_1_22rem]">
          <span className="sr-only">Search missions</span>
          <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-ink-3" aria-hidden="true" />
          <input
            type="search"
            value={filter.text}
            maxLength={200}
            onChange={(e) => setFilter({ ...filter, text: e.target.value })}
            placeholder="Search name, ID, drone, camera, property"
            className="field w-full pl-9"
          />
        </label>
        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Status">
          {MISSION_STATUSES.map((status) => {
            const on = filter.statuses.includes(status);
            return (
              <button key={status} type="button" aria-pressed={on} onClick={() => toggleStatus(status)} className={chipClass(on)}>
                <StateDot tone={MISSION_STATUS[status].tone} />
                {MISSION_STATUS[status].label}
              </button>
            );
          })}
        </div>
        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Data source">
          {MISSION_SOURCES.map((source) => {
            const on = filter.source === source;
            return (
              <button
                key={source}
                type="button"
                aria-pressed={on}
                onClick={() => setFilter({ ...filter, source: on ? null : source })}
                className={chipClass(on)}
              >
                {source === "simulated" ? "Simulated" : "Recorded"}
              </button>
            );
          })}
        </div>
        {isRegistryFiltered(filter) ? (
          <button
            type="button"
            onClick={() => setFilter(EMPTY_REGISTRY_FILTER)}
            className="inline-flex h-10 items-center gap-1.5 rounded-[var(--radius-control)] px-3 text-sm text-accent-ink hover:text-accent-hover"
          >
            <X className="size-4" aria-hidden="true" /> Clear
          </button>
        ) : null}
      </div>

      <p className="pb-4 text-xs text-ink-3" aria-live="polite">
        {isRegistryFiltered(filter) ? `${visible.length} of ${missions.length} missions match` : `${missions.length} missions`}
        {" · "}most recent first · times are site-local, as recorded
      </p>

      {visible.length === 0 ? (
        <div className="rounded-[var(--radius-panel)] border border-dashed border-line-strong px-8 py-12">
          <p className="text-lg font-medium text-ink">No mission matches these filters.</p>
          <p className="mt-2 text-sm text-ink-2">Widen the status or source filters, or clear them.</p>
        </div>
      ) : (
        <div className="panel overflow-hidden">
          <table className="w-full border-collapse text-left text-sm">
            <caption className="sr-only">Mission registry</caption>
            <thead>
              <tr className="border-b border-line text-[0.6875rem] tracking-[0.12em] text-ink-3 uppercase">
                <th scope="col" className="w-[8.5rem] px-5 py-3.5 font-medium max-md:hidden">Status</th>
                <th scope="col" className="px-5 py-3.5 font-medium">Mission</th>
                <th scope="col" className="hidden w-[11rem] px-5 py-3.5 font-medium xl:table-cell">Drone · camera</th>
                <th scope="col" className="hidden w-[10.5rem] px-5 py-3.5 font-medium lg:table-cell">Started (site)</th>
                <th scope="col" className="hidden w-[7rem] px-5 py-3.5 text-right font-medium md:table-cell">Frames</th>
                <th scope="col" className="w-[9.5rem] px-5 py-3.5 font-medium max-md:hidden">Incidents</th>
              </tr>
            </thead>
            <tbody>
              {visible.map((m) => (
                <MissionRow key={m.mission_id} mission={m} summary={incidents ? byMission.get(m.mission_id) ?? null : undefined} />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function MissionRow({ mission: m, summary }: { mission: Mission; summary: FleetMissionSummary | null | undefined }) {
  const status = MISSION_STATUS[m.status];
  return (
    <tr className="group relative border-b border-line/70 transition-colors duration-150 last:border-0 hover:bg-white/[0.025] focus-within:bg-white/[0.03]">
      <td className="px-5 py-4 align-top whitespace-nowrap max-md:hidden">
        <span className="flex items-center gap-2 text-xs text-ink-2">
          <StateDot tone={status.tone} />
          {status.label}
        </span>
      </td>
      <td className="max-w-0 px-5 py-4 align-top">
        <Link
          href={`/missions/${encodeURIComponent(m.mission_id)}`}
          transitionTypes={["nav-forward"]}
          className="block font-medium text-ink transition-colors group-hover:text-accent-ink after:absolute after:inset-0 after:content-[''] focus-visible:outline-none"
        >
          {m.mission_name}
        </Link>
        <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-ink-3">
          <span className="flex items-center gap-1.5 md:hidden">
            <StateDot tone={status.tone} />
            {status.label}
          </span>
          <span className="font-mono whitespace-nowrap">{m.mission_id}</span>
          <span className={m.simulated ? "text-simulated" : "text-ink-2"}>{m.simulated ? "Simulated" : "Recorded"}</span>
          <span className="font-mono xl:hidden">{m.drone_id}</span>
          <span className="font-mono lg:hidden">{formatSiteTime(m.started_at)}</span>
          <span className="md:hidden">
            {m.frame_count} frames
            {summary ? ` · ${summary.incidents} incident${summary.incidents === 1 ? "" : "s"}` : ""}
          </span>
        </div>
        {m.status === "FAILED" && m.failure_reason ? (
          <p className="mt-2 text-xs text-danger">
            <span className="sr-only">Failure reason: </span>
            {m.failure_reason}
          </p>
        ) : null}
      </td>
      <td className="hidden px-5 py-4 align-top xl:table-cell">
        <div className="font-mono text-xs text-ink-2">{m.drone_id}</div>
        <div className="mt-1 truncate font-mono text-xs text-ink-4" title={m.source_id}>
          {m.source_id}
        </div>
      </td>
      <td className="hidden px-5 py-4 align-top lg:table-cell">
        <div className="font-mono text-xs whitespace-nowrap text-ink-2">{formatSiteTime(m.started_at)}</div>
        <div className="mt-1 text-xs text-ink-4">{formatDuration(m.duration_seconds)}</div>
      </td>
      <td className="hidden px-5 py-4 text-right align-top font-mono text-ink-2 tabular-nums md:table-cell">{m.frame_count}</td>
      <td className="px-5 py-4 align-top max-md:hidden">
        <IncidentMix summary={summary} />
      </td>
    </tr>
  );
}

/** Stored incidents by level as one thin bar, the count, and how many await a first review. */
function IncidentMix({ summary }: { summary: FleetMissionSummary | null | undefined }) {
  if (summary === undefined) return <span className="text-xs text-ink-4">not read</span>;
  if (!summary || summary.incidents === 0) return <span className="text-xs text-ink-4">None stored</span>;
  return (
    <div>
      <div className="flex items-center gap-2">
        {summary.top ? <LevelMark level={summary.top} size={9} /> : null}
        <span className="font-medium text-ink tabular-nums">{summary.incidents}</span>
        {summary.top ? (
          <span className={cn("text-[0.6875rem] font-semibold tracking-[0.08em]", LEVEL_TEXT[summary.top])}>
            <span className="sr-only">highest level {LEVEL_GLYPH[summary.top]} </span>
            {summary.top}
          </span>
        ) : null}
      </div>
      <div className="mt-2 flex h-1 gap-[2px] overflow-hidden rounded-full" aria-hidden="true">
        {LEVELS.map((level) =>
          summary.levels[level] ? <span key={level} className={cn("rounded-full", LEVEL_FILL[level])} style={{ flexGrow: summary.levels[level] }} /> : null,
        )}
      </div>
      {summary.awaiting ? <p className="mt-1.5 text-[0.6875rem] text-accent-ink">{summary.awaiting} awaiting review</p> : null}
    </div>
  );
}

function Figure({ value, label, tone }: { value: number | string; label: string; tone?: string }) {
  return (
    <div className="min-w-0">
      <div className={cn("text-3xl font-semibold tracking-tight tabular-nums md:text-4xl", tone ?? "text-ink")}>{value}</div>
      <div className="mt-1.5 text-xs text-ink-3">{label}</div>
    </div>
  );
}
