"use client";

import { simulationScope } from "@/lib/mission-origin";

import { Search, X } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useMemo, useState } from "react";

import { ReviewBadge, SeverityBar, SeverityMarker, StateDot } from "@/components/ui/marks";
import { LEVEL_FILL, LEVEL_TEXT } from "@/components/ui/severity";
import { cn } from "@/lib/cn";
import {
  compareQueue,
  EMPTY_FILTER,
  filterFromParams,
  filterToParams,
  isFiltered,
  matchesFilter,
  type QueueFilter,
  summarise,
} from "@/lib/incidents";
import { formatSiteTime } from "@/lib/time";
import { LEVEL_GLYPH, LEVELS, type Level, REVIEW_LABEL, REVIEW_STATUSES, type ReviewStatus } from "@/lib/vocabulary";
import type { IncidentListItem, Mission } from "@/server/api/schemas";

const selectClass = "field";

export function IncidentQueue({ incidents, missions }: { incidents: IncidentListItem[]; missions: Mission[] }) {
  const params = useSearchParams();
  const [filter, setFilterState] = useState<QueueFilter>(() => filterFromParams(new URLSearchParams(params)));

  const setFilter = (next: QueueFilter) => {
    setFilterState(next);
    const query = filterToParams(next).toString();
    // Shareable filters without a server round trip: the list is already on the client.
    window.history.replaceState(window.history.state, "", query ? `?${query}` : window.location.pathname);
  };

  const simulated = missions.find(m=>m.mission_id===filter.mission)?.simulated ?? simulationScope(missions);
  const scoped = useMemo(()=>{
    const ids=new Set(missions.filter(m=>m.simulated===simulated).map(m=>m.mission_id));
    return incidents.filter(i=>ids.has(i.mission_id));
  },[missions,incidents,simulated]);
  const ordered = useMemo(() => [...scoped].sort(compareQueue), [scoped]);
  const visible = useMemo(() => ordered.filter((row) => matchesFilter(row, filter)), [ordered, filter]);
  const all = useMemo(() => summarise(scoped), [scoped]);
  const missionName = useMemo(() => new Map(missions.map((m) => [m.mission_id, (m.simulated ? "SIMULATED · " : "RECORDED · ")+m.mission_name])), [missions]);
  const missionOptions = useMemo(
    () => missions.filter((m) => incidents.some((i) => i.mission_id === m.mission_id)),
    [missions, incidents],
  );

  const toggleLevel = (level: Level) =>
    setFilter({
      ...filter,
      levels: filter.levels.includes(level) ? filter.levels.filter((l) => l !== level) : [...filter.levels, level],
    });

  return (
    <div>
      {/* the fleet at a glance: a few figures, one distribution */}
      <div className="grid grid-cols-3 gap-x-6 gap-y-8 border-y border-line py-8 md:grid-cols-[repeat(3,max-content)] md:gap-x-12 xl:grid-cols-[repeat(3,max-content)_minmax(0,1fr)]">
        <Figure value={all.total} label={`${simulated ? "SIMULATED" : "RECORDED"} · incidents across ${all.missions} mission${all.missions === 1 ? "" : "s"}`} />
        <Figure value={all.awaitingReview} label="awaiting review (NEW)" tone="text-accent-ink" />
        <Figure value={all.open} label="open (automatic status)" />
        <div className="col-span-3 min-w-0 self-end xl:col-span-1">
          <div className="flex h-1.5 overflow-hidden rounded-full bg-surface-3" aria-hidden="true">
            {LEVELS.map((level) =>
              all.byLevel[level] ? (
                <span key={level} className={LEVEL_FILL[level]} style={{ flexGrow: all.byLevel[level] }} />
              ) : null,
            )}
          </div>
          <ul className="mt-3 flex flex-wrap gap-x-5 gap-y-1 text-xs" aria-label="Incidents by severity">
            {LEVELS.map((level) => (
              <li key={level} className="flex items-baseline gap-1.5">
                <span className={cn("font-semibold tracking-[0.08em]", LEVEL_TEXT[level])}>
                  <span aria-hidden="true">{LEVEL_GLYPH[level]} </span>
                  {level}
                </span>
                <span className="font-mono text-ink">{all.byLevel[level]}</span>
              </li>
            ))}
          </ul>
        </div>
      </div>

      {/* filters */}
      <div className="flex flex-wrap items-center gap-3 py-8" role="search" aria-label="Filter incidents">
        <label className="relative w-full sm:w-auto sm:min-w-[16rem] sm:flex-[1_1_22rem]">
          <span className="sr-only">Search incidents</span>
          <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-ink-3" aria-hidden="true" />
          <input
            type="search"
            value={filter.text}
            maxLength={200}
            onChange={(e) => setFilter({ ...filter, text: e.target.value })}
            placeholder="Search ID, title, reason, location"
            className="field w-full pl-9"
          />
        </label>
        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Severity">
          {LEVELS.map((level) => {
            const on = filter.levels.includes(level);
            return (
              <button
                key={level}
                type="button"
                aria-pressed={on}
                onClick={() => toggleLevel(level)}
                className={cn(
                  "h-10 rounded-[var(--radius-control)] border px-3 text-xs font-semibold tracking-[0.08em] transition-colors",
                  on ? "border-accent/50 bg-accent-wash text-ink" : "border-line text-ink-2 hover:border-line-strong hover:text-ink",
                )}
              >
                <span aria-hidden="true" className={LEVEL_TEXT[level]}>
                  {LEVEL_GLYPH[level]}{" "}
                </span>
                {level}
              </button>
            );
          })}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <label>
            <span className="sr-only">Review status</span>
            <select
              className={selectClass}
              value={filter.review ?? ""}
              onChange={(e) => setFilter({ ...filter, review: (e.target.value || null) as ReviewStatus | null })}
            >
              <option value="">Any review</option>
              {REVIEW_STATUSES.map((s) => (
                <option key={s} value={s}>
                  {REVIEW_LABEL[s]}
                </option>
              ))}
            </select>
          </label>
          <label>
            <span className="sr-only">Automatic status</span>
            <select
              className={selectClass}
              value={filter.auto ?? ""}
              onChange={(e) => setFilter({ ...filter, auto: (e.target.value || null) as QueueFilter["auto"] })}
            >
              <option value="">Open or closed</option>
              <option value="OPEN">Open</option>
              <option value="CLOSED">Closed</option>
            </select>
          </label>
          <label>
            <span className="sr-only">Mission</span>
            <select
              className={cn(selectClass, "max-w-[16rem]")}
              value={filter.mission ?? ""}
              onChange={(e) => setFilter({ ...filter, mission: e.target.value || null })}
            >
              <option value="">{simulationScope(missions) ? "All simulated missions" : "Recorded missions"}</option>
              {missionOptions.map((m) => (
                <option key={m.mission_id} value={m.mission_id}>
                  {m.mission_id} · {missionName.get(m.mission_id)}
                </option>
              ))}
            </select>
          </label>
          {isFiltered(filter) ? (
            <button
              type="button"
              onClick={() => setFilter(EMPTY_FILTER)}
              className="inline-flex h-10 items-center gap-1.5 rounded-[var(--radius-control)] px-3 text-sm text-accent-ink hover:text-accent-hover"
            >
              <X className="size-4" aria-hidden="true" /> Clear
            </button>
          ) : null}
        </div>
      </div>

      <p className="pb-4 text-xs text-ink-3" aria-live="polite">
        {isFiltered(filter) ? `${visible.length} of ${scoped.length} incidents match` : `${scoped.length} incidents`}
        {" · "}ordered: awaiting review first, then severity, then most recently opened
      </p>

      {visible.length === 0 ? (
        <div className="rounded-[var(--radius-panel)] border border-dashed border-line-strong px-8 py-12">
          <p className="text-lg font-medium text-ink">No incident matches these filters.</p>
          <p className="mt-2 text-sm text-ink-2">Widen the severity or review filters, or clear them.</p>
        </div>
      ) : (
        <div className="panel overflow-hidden">
          <table className="w-full border-collapse text-left text-sm">
            <caption className="sr-only">Incident queue</caption>
            <thead>
              <tr className="border-b border-line text-[0.6875rem] tracking-[0.12em] text-ink-3 uppercase">
                <th scope="col" className="w-0 p-0">
                  <span className="sr-only">Severity bar</span>
                </th>
                <th scope="col" className="w-[8.5rem] px-5 py-3.5 font-medium">Severity</th>
                <th scope="col" className="px-5 py-3.5 font-medium">Incident</th>
                <th scope="col" className="hidden w-[9rem] px-5 py-3.5 font-medium lg:table-cell">Location</th>
                <th scope="col" className="hidden px-5 py-3.5 font-medium 2xl:table-cell">Mission</th>
                <th scope="col" className="hidden w-[10.5rem] px-5 py-3.5 font-medium md:table-cell">Opened (site)</th>
                <th scope="col" className="w-[7.5rem] px-5 py-3.5 font-medium">Review</th>
              </tr>
            </thead>
            <tbody>
              {visible.map((row) => (
                <tr
                  key={row.incident_id}
                  className="group relative border-b border-line/70 transition-colors duration-150 last:border-0 hover:bg-white/[0.025] focus-within:bg-white/[0.03]"
                >
                  <td className="w-0 p-0">
                    <SeverityBar level={row.level} className="absolute inset-y-3 left-0" />
                  </td>
                  <td className="px-5 py-4 align-top whitespace-nowrap">
                    <SeverityMarker level={row.level} />
                  </td>
                  <td className="max-w-0 px-5 py-4 align-top">
                    <Link
                      href={`/incidents/${encodeURIComponent(row.incident_id)}`}
                      transitionTypes={["nav-forward"]}
                      className="block truncate font-medium text-ink transition-colors group-hover:text-accent-ink after:absolute after:inset-0 after:content-[''] focus-visible:outline-none"
                    >
                      {row.title}
                    </Link>
                    <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-ink-3">
                      <span className="font-mono whitespace-nowrap">{row.incident_id}</span>
                      <span className="truncate 2xl:hidden" title={missionName.get(row.mission_id)}>
                        {missionName.get(row.mission_id) ?? row.mission_id}
                      </span>
                      <span className="lg:hidden">{row.location}</span>
                      <span className="md:hidden">{formatSiteTime(row.opened_at)}</span>
                    </div>
                  </td>
                  <td className="hidden px-5 py-4 align-top text-ink-2 lg:table-cell">{row.location}</td>
                  <td className="hidden max-w-[16rem] px-5 py-4 align-top 2xl:table-cell">
                    <div className="truncate text-ink-2" title={missionName.get(row.mission_id)}>
                      {missionName.get(row.mission_id) ?? row.mission_id}
                    </div>
                    <div className="mt-1 font-mono text-xs text-ink-3">{row.mission_id}</div>
                  </td>
                  <td className="hidden px-5 py-4 align-top font-mono text-xs whitespace-nowrap text-ink-2 md:table-cell">
                    {formatSiteTime(row.opened_at)}
                  </td>
                  <td className="px-5 py-4 align-top">
                    <div className="flex flex-col items-start gap-1.5">
                      <ReviewBadge status={row.review_status} />
                      <span className="flex items-center gap-1.5 text-[0.6875rem] text-ink-3">
                        <StateDot tone={row.auto_status === "OPEN" ? "attention" : "offline"} />
                        {row.auto_status === "OPEN" ? "Open" : "Closed"}
                      </span>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function Figure({ value, label, tone }: { value: number; label: string; tone?: string }) {
  return (
    <div>
      <div className={cn("text-3xl font-semibold tracking-tight tabular-nums md:text-4xl", tone ?? "text-ink")}>{value}</div>
      <div className="mt-1.5 text-xs text-ink-3">{label}</div>
    </div>
  );
}
