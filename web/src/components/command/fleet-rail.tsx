"use client";

import { motion } from "motion/react";
import Link from "next/link";
import { scopedTotals, simulationScope } from "@/lib/mission-origin";
import { useEffect, useRef } from "react";

import type { MissionOption } from "@/components/command/palette";
import { MISSION_STATUS, StateDot } from "@/components/ui/marks";
import { LEVEL_HEX, LEVEL_TEXT } from "@/components/ui/severity";
import { cn } from "@/lib/cn";
import type { FleetMissionSummary } from "@/lib/command";
import { formatSiteShort } from "@/lib/time";
import { LEVEL_GLYPH, LEVELS } from "@/lib/vocabulary";

/**
 * Every stored mission, most recent first, with the incidents its analysis raised: one batched read
 * (GET /incidents). Select a mission to bring it into the Command Centre.
 */
export function FleetRail({
  missions,
  summaries,
  currentId,
  unavailable,
}: {
  missions: MissionOption[];
  summaries: FleetMissionSummary[] | null;
  currentId: string;
  unavailable: string | null;
}) {
  const scroller = useRef<HTMLDivElement>(null);
  const byId = new Map(summaries?.map((s) => [s.id, s]) ?? []);

  // Bring the mission in view into the rail's view, without moving the page. Only from the rail's
  // first position: hydration can arrive after the reader has already scrolled the rail (or is
  // mid-tap on a card), and it must never pull the rail out from under them.
  useEffect(() => {
    const box = scroller.current;
    const card = box?.querySelector<HTMLElement>('[aria-current="page"]');
    if (!box || !card || box.scrollLeft !== 0) return;
    box.scrollTo({ left: card.offsetLeft - box.clientWidth / 2 + card.clientWidth / 2, behavior: "instant" });
  }, [currentId]);

  const simulated = simulationScope(missions);
  const scopeIds = new Set(missions.filter(m => m.simulated === simulated).map(m => m.id));
  const totals = scopedTotals(summaries, scopeIds);

  return (
    <motion.section
      aria-label="Fleet"
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      transition={{ duration: 0.5, delay: 0.1 }}
    >
      <header className="mb-3 flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <p className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <span className="label text-ink-2">Fleet</span>
          <span className="text-xs text-ink-3">
            {scopeIds.size} missions · {simulated ? "SIMULATED" : "RECORDED"}
            {totals ? (
              <>
                {" "}· {totals.incidents} incidents · {totals.awaiting} awaiting a first review
              </>
            ) : null}
          </span>
        </p>
        {unavailable ? <p className="text-xs text-attention">Incident counts could not be read: {unavailable}</p> : null}
      </header>
      <div ref={scroller} className="sheet edge-fade relative flex snap-x overflow-x-auto [scrollbar-width:thin]">
        {missions.map((m) => {
          const s = byId.get(m.id);
          const current = m.id === currentId;
          const status = MISSION_STATUS[m.status];
          return (
            <Link
              key={m.id}
              href={`/command?mission=${encodeURIComponent(m.id)}`}
              aria-current={current ? "page" : undefined}
              title={m.name}
              scroll={false}
              className={cn(
                "group relative flex w-[16.5rem] shrink-0 snap-start flex-col border-r border-line px-4 pt-3.5 pb-3 transition-colors duration-150 last:border-r-0",
                current ? "bg-surface-2" : "hover:bg-surface-2/60",
              )}
            >
              {current ? (
                <motion.span
                  layoutId="fleet-current"
                  aria-hidden="true"
                  className="pointer-events-none absolute inset-0 border-t-2 border-accent shadow-[inset_0_0_0_1px_rgb(176_146_95/0.32)]"
                />
              ) : null}
              <span className="flex items-center justify-between gap-2 text-[0.6875rem] whitespace-nowrap">
                <span className="flex items-center gap-1.5 text-ink-3">
                  <StateDot tone={status.tone} />
                  {status.label}
                </span>
                <span className="font-mono text-ink-4">{formatSiteShort(m.startedAt, { withDay: true })}</span>
              </span>
              {/* the whole name on up to two lines: missions are told apart by their names */}
              <span
                className={cn(
                  "mt-2 line-clamp-2 min-h-[2.625rem] text-[0.9375rem] leading-[1.4] font-medium",
                  current ? "text-ink" : "text-ink-2 group-hover:text-ink",
                )}
              >
                {m.name}
              </span>
              <span className="mt-1 mb-3 flex items-center gap-2 font-mono text-[0.6875rem] text-ink-4">
                <span className="truncate">{m.id}</span>
                {m.simulated ? <span className="font-sans text-simulated">simulated</span> : null}
                {current ? <span className="ml-auto shrink-0 font-sans font-medium text-accent-ink">In view</span> : null}
              </span>
              <span className="mt-auto border-t border-line/70 pt-2.5">
                {s && s.incidents ? (
                  <span className="flex items-center gap-2.5 text-[0.6875rem]">
                    <span className="flex h-1 w-14 shrink-0 gap-px overflow-hidden rounded-full" aria-hidden="true">
                      {LEVELS.filter((l) => s.levels[l]).map((l) => (
                        <span key={l} className="h-full" style={{ flexGrow: s.levels[l], background: LEVEL_HEX[l] }} />
                      ))}
                    </span>
                    {LEVELS.filter((l) => s.levels[l]).map((l) => (
                      <span key={l} className={cn("font-semibold", LEVEL_TEXT[l])} title={`${s.levels[l]} ${l}`}>
                        <span aria-hidden="true">{LEVEL_GLYPH[l]}</span>
                        <span className="sr-only">{l}</span> {s.levels[l]}
                      </span>
                    ))}
                    <span className="ml-auto text-ink-4">{s.awaiting ? <span className="text-ink-2">{s.awaiting} new</span> : "reviewed"}</span>
                  </span>
                ) : (
                  <span className="text-[0.6875rem] text-ink-4">{s ? "No incident stored" : "—"}</span>
                )}
              </span>
            </Link>
          );
        })}
      </div>
    </motion.section>
  );
}
