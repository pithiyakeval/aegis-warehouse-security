"use client";

import { ArrowRight, BellRing } from "lucide-react";
import Link from "next/link";
import { motion } from "motion/react";
import type { CSSProperties } from "react";

import { RulesFired } from "@/components/command/rules";
import { AnimatedNumber } from "@/components/ui/animated-number";
import { LevelMark } from "@/components/ui/level-mark";
import { SeverityMarker } from "@/components/ui/marks";
import { LEVEL_HEX, LEVEL_TEXT } from "@/components/ui/severity";
import { cn } from "@/lib/cn";
import { type CommandData, type CommandFilter, type FocusKind, levelCounts } from "@/lib/command";
import { compareQueue } from "@/lib/incidents";
import { compareSiteTime, formatSiteShort } from "@/lib/time";
import { LEVEL_GLYPH, LEVELS, type Level } from "@/lib/vocabulary";

/** What needs attention: the newest notifications, the risk mix and the priority queue. */
export function Insights({
  data,
  filter,
  missionId,
  onToggleLevel,
  onFocus,
}: {
  data: CommandData;
  filter: CommandFilter;
  missionId: string;
  onToggleLevel: (level: Level) => void;
  onFocus: (kind: FocusKind) => void;
}) {
  return (
    <div className="flex flex-col gap-4">
      <div className="sheet grid overflow-hidden lg:grid-cols-2 lg:divide-x lg:divide-line max-lg:divide-y max-lg:divide-line">
        <PriorityQueue data={data} missionId={missionId} />
        <Notifications data={data} onFocus={onFocus} />
      </div>
      <div className="sheet grid overflow-hidden lg:grid-cols-2 lg:divide-x lg:divide-line max-lg:divide-y max-lg:divide-line">
        <RiskDistribution data={data} filter={filter} onToggleLevel={onToggleLevel} />
        <RulesFired data={data} onShowHits={() => onFocus("hits")} />
      </div>
    </div>
  );
}

/** One half of an attention sheet: a small label, a title, then the content. */
export function Pane({ eyebrow, title, children }: { eyebrow: string; title: string; children: React.ReactNode }) {
  return (
    <section aria-label={title} className="flex min-w-0 flex-col p-5 sm:p-6">
      <h3 className="text-base font-semibold text-ink">{title}</h3>
      <p className="mt-0.5 text-xs text-ink-3">{eyebrow}</p>
      <div className="mt-5 flex min-h-0 flex-1 flex-col">{children}</div>
    </section>
  );
}

function Notifications({ data, onFocus }: { data: CommandData; onFocus: (kind: FocusKind) => void }) {
  const latest = [...data.notifications].sort((a, b) => compareSiteTime(b.timestamp, a.timestamp)).slice(0, 4);
  return (
    <Pane eyebrow="Only sent when something is new" title="Latest owner notifications">
      {latest.length ? (
        <ol className="relative space-y-5 before:absolute before:top-2 before:bottom-2 before:left-[5px] before:w-px before:bg-line-strong">
          {latest.map((n) => (
            <li key={n.notification_id} className="relative pl-6">
              <LevelMark level={n.level} size={11} className="absolute top-1.5 left-0" />
              <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[0.6875rem]">
                <span className="rounded border border-line-strong px-1.5 py-px font-medium tracking-[0.08em] text-ink-2 uppercase">
                  {n.kind}
                </span>
                <SeverityMarker level={n.level} />
                <span className="font-mono text-ink-3">{formatSiteShort(n.timestamp, { withDay: true })}</span>
              </div>
              <p className="mt-1.5 text-sm font-medium text-ink">{n.title}</p>
              <p className="mt-1 line-clamp-2 text-xs text-ink-2">{n.recommendation}</p>
              <Link
                href={`/incidents/${encodeURIComponent(n.incident_id)}`}
                transitionTypes={["nav-forward"]}
                className="mt-1.5 inline-block font-mono text-[0.6875rem] text-ink-3 underline decoration-transparent underline-offset-4 transition-colors hover:text-ink hover:decoration-accent"
              >
                {n.incident_id}
              </Link>
            </li>
          ))}
        </ol>
      ) : (
        <p className="text-sm text-ink-3">The analysis recorded no notification for this mission.</p>
      )}
      {data.notifications.length > latest.length ? (
        <button type="button" onClick={() => onFocus("notifications")} className="btn btn-secondary mt-6 !h-8 self-start text-xs">
          <BellRing aria-hidden="true" className="size-3.5" />
          All {data.notifications.length} in Focus
        </button>
      ) : null}
    </Pane>
  );
}

function RiskDistribution({
  data,
  filter,
  onToggleLevel,
}: {
  data: CommandData;
  filter: CommandFilter;
  onToggleLevel: (level: Level) => void;
}) {
  const counts = levelCounts(data.incidents);
  const total = data.incidents.length;
  const GAP = total > 1 ? 1.2 : 0; // a hairline between arcs
  const present = LEVELS.filter((l) => counts[l] > 0);
  const shares = present.map((l) => (counts[l] / total) * 100);
  const arcs = present.map((level, i) => ({
    level,
    share: shares[i]!,
    offset: shares.slice(0, i).reduce((a, b) => a + b, 0),
    delay: 300 + i * 160,
  }));
  return (
    <Pane eyebrow="Incidents by severity" title="Risk distribution">
      <div className="relative mx-auto my-1 size-40">
        <svg viewBox="0 0 120 120" className="size-full -rotate-90" aria-hidden="true">
          <circle cx="60" cy="60" r="48" fill="none" stroke="rgb(255 255 255 / 0.05)" strokeWidth="10" />
          {arcs.map((a) => {
            const dim = filter.levels.length > 0 && !filter.levels.includes(a.level);
            return (
              <circle
                key={a.level}
                cx="60"
                cy="60"
                r="48"
                fill="none"
                pathLength={100}
                stroke={LEVEL_HEX[a.level]}
                strokeWidth={dim ? 7 : 10}
                strokeDasharray={`${Math.max(a.share - GAP, 0.01)} ${100 - Math.max(a.share - GAP, 0.01)}`}
                strokeDashoffset={-a.offset}
                className="arc-in transition-[stroke-width,opacity] duration-300"
                opacity={dim ? 0.25 : 1}
                style={{ "--delay": `${a.delay}ms` } as CSSProperties}
              />
            );
          })}
        </svg>
        <div className="absolute inset-0 grid place-items-center text-center">
          <div>
            <AnimatedNumber value={total} delay={0.3} className="figure text-[2rem]" />
            <p className="label mt-1.5">incidents</p>
          </div>
        </div>
      </div>
      <ul className="mt-5 space-y-1" aria-label="Filter by severity">
        {LEVELS.map((level) => {
          const active = filter.levels.includes(level);
          const pct = total ? Math.round((counts[level] / total) * 100) : 0;
          return (
            <li key={level}>
              <button
                type="button"
                aria-pressed={active}
                onClick={() => onToggleLevel(level)}
                className={cn(
                  "row-toggle flex w-full items-center gap-3 rounded-md px-3 py-2 text-xs",
                )}
              >
                <span className={cn("flex w-[5.5rem] shrink-0 items-center gap-1.5 text-left font-semibold tracking-[0.08em]", LEVEL_TEXT[level])}>
                  <LevelMark level={level} size={9} />
                  <span className="sr-only">{LEVEL_GLYPH[level]}</span>
                  {level}
                </span>
                <span className="h-1 min-w-12 flex-1 overflow-hidden rounded-full bg-white/[0.06]">
                  <motion.span
                    className="block h-full rounded-full"
                    style={{ background: LEVEL_HEX[level] }}
                    initial={{ width: 0 }}
                    animate={{ width: `${pct}%` }}
                    transition={{ duration: 0.9, delay: 0.3, ease: [0.22, 1, 0.36, 1] }}
                  />
                </span>
                <span className="w-5 shrink-0 text-right font-mono text-ink">{counts[level]}</span>
                <span className="w-8 shrink-0 text-right font-mono text-ink-4">{pct}%</span>
              </button>
            </li>
          );
        })}
      </ul>
    </Pane>
  );
}

function PriorityQueue({ data, missionId }: { data: CommandData; missionId: string }) {
  const ordered = [...data.incidents].sort(compareQueue);
  return (
    <Pane eyebrow="Awaiting review first, then severity" title="Priority queue">
      {ordered.length ? (
        <ol className="-mx-3 mb-6 divide-y divide-line">
          {ordered.slice(0, 6).map((incident) => (
            <li key={incident.incident_id}>
              <Link
                href={`/incidents/${encodeURIComponent(incident.incident_id)}`}
                transitionTypes={["nav-forward"]}
                className="group relative block rounded-md px-3 py-3 transition-colors duration-150 hover:bg-surface-2/70"
              >
                <span
                  aria-hidden="true"
                  className="absolute inset-y-3 left-0 w-[2px] rounded-full"
                  style={{ background: LEVEL_HEX[incident.level] }}
                />
                <span className="flex items-center gap-2.5">
                  <SeverityMarker level={incident.level} />
                  <span className="ml-auto font-mono text-[0.6875rem] text-ink-4">{formatSiteShort(incident.opened_at, { withDay: true })}</span>
                </span>
                <span className="mt-1 block truncate text-sm font-medium text-ink underline decoration-transparent underline-offset-4 transition-colors group-hover:decoration-accent">{incident.title}</span>
                <span className="mt-0.5 block text-[0.6875rem] text-ink-3">
                  <span className="font-mono text-ink-4">{incident.incident_id}</span> · {incident.location} · {incident.evidence_hit_ids.length} hit
                  {incident.evidence_hit_ids.length === 1 ? "" : "s"} · {incident.auto_status === "OPEN" ? "open" : "closed"}
                </span>
              </Link>
            </li>
          ))}
        </ol>
      ) : (
        <p className="text-sm text-ink-3">The analysis raised no incidents for this mission.</p>
      )}
      <Link
        href={`/incidents?mission=${encodeURIComponent(missionId)}`}
        className="btn btn-secondary mt-auto !h-8 self-start text-xs"
      >
        Open this mission in the incident queue
        <ArrowRight aria-hidden="true" className="size-3.5" />
      </Link>
    </Pane>
  );
}
