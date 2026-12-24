"use client";

import { Bell, Check, CircleDot, Film, Layers, type LucideIcon, Navigation, ScanSearch, Zap } from "lucide-react";
import { LayoutGroup, motion, MotionConfig } from "motion/react";
import { useSearchParams } from "next/navigation";
import { type ReactNode, useMemo, useState } from "react";

import { Block } from "@/components/command/block";
import { ContextBar } from "@/components/command/context-bar";
import { FleetRail } from "@/components/command/fleet-rail";
import { FlightTelemetry } from "@/components/command/flight";
import { FocusPanel, FrameDrawer } from "@/components/command/focus";
import { Insights } from "@/components/command/insights";
import { MissionLog } from "@/components/command/mission-log";
import { type MissionOption, PaletteProvider } from "@/components/command/palette";
import { PatrolPicture } from "@/components/command/patrol";
import { Provenance } from "@/components/command/provenance";
import { AnimatedNumber } from "@/components/ui/animated-number";
import { LevelMark } from "@/components/ui/level-mark";
import { LEVEL_NOUN, LEVEL_TEXT } from "@/components/ui/severity";
import { cn } from "@/lib/cn";
import {
  type CommandData,
  type CommandFilter,
  detectionEvents,
  filterFromParams,
  filterIntoParams,
  type FleetMissionSummary,
  type FocusKind,
  frameLevels,
  levelCounts,
  type ZoneSummary,
  zoneSummaries,
} from "@/lib/command";
import { scrollToSection } from "@/lib/scroll";
import { LEVEL_GLYPH, LEVELS, type Level } from "@/lib/vocabulary";
import type { MissionAnalysis } from "@/server/api/schemas";

/**
 * The Command Centre for one stored mission: the case header and fleet, then eight numbered
 * sections reached from a sticky context bar: overview figures that choose what Focus shows,
 * severity and place filters, the focused records, the recorded patrol and flight, what needs
 * attention, the mission log and how it was all produced. Every figure is counted from the records
 * the API served. Filters live in the URL, so a view can be shared; Ctrl/⌘ K reaches every action.
 */
export function CommandCentre({
  data,
  missionId,
  missions,
  fleet,
  analysis,
  simulated,
  children,
}: {
  data: CommandData;
  missionId: string;
  missions: MissionOption[];
  fleet: { summaries: FleetMissionSummary[] | null; unavailable: string | null };
  analysis: MissionAnalysis | null;
  simulated: boolean;
  /** The situation summary, rendered on the server; it opens the palette through context. */
  children: ReactNode;
}) {
  const params = useSearchParams();
  const [filter, setFilterState] = useState<CommandFilter>(() => filterFromParams(new URLSearchParams(params)));
  const [frameId, setFrameId] = useState<string | null>(null);

  const setFilter = (next: CommandFilter) => {
    setFilterState(next);
    const query = filterIntoParams(next, new URLSearchParams(window.location.search)).toString();
    window.history.replaceState(window.history.state, "", query ? `?${query}` : window.location.pathname);
  };
  const toggleLevel = (level: Level) =>
    setFilter({
      ...filter,
      levels: filter.levels.includes(level) ? filter.levels.filter((l) => l !== level) : [...filter.levels, level],
    });
  const toggleZone = (zone: string) =>
    setFilter({
      ...filter,
      zones: filter.zones.includes(zone) ? filter.zones.filter((z) => z !== zone) : [...filter.zones, zone],
    });
  const focusOn = (kind: FocusKind, scroll = false) => {
    setFilter({ ...filter, focus: kind });
    if (scroll) scrollToSection("focus");
  };

  const levels = useMemo(() => frameLevels(data.hits), [data.hits]);
  const zones = useMemo(() => zoneSummaries(data), [data]);
  const severity = useMemo(() => levelCounts(data.incidents), [data.incidents]);
  const detections = useMemo(() => detectionEvents(data).length, [data]);
  const open = data.incidents.filter((i) => i.auto_status === "OPEN").length;

  const figures: { kind: FocusKind; label: string; value: number; caption: string; icon: LucideIcon }[] = [
    { kind: "frames", label: "Observations", value: data.frames.length, caption: "every stored frame", icon: Film },
    { kind: "detections", label: "Detections", value: detections, caption: "people, vehicles, animals", icon: ScanSearch },
    { kind: "hits", label: "Rule hits", value: data.hits.length, caption: "before merging", icon: Zap },
    { kind: "incidents", label: "Incidents", value: data.incidents.length, caption: "one story per event", icon: Layers },
    { kind: "open", label: "Open incidents", value: open, caption: "automatic status: open", icon: CircleDot },
    { kind: "notifications", label: "Notifications", value: data.notifications.length, caption: "what the owner receives", icon: Bell },
  ];
  const counts = {
    frames: data.frames.length,
    detections,
    hits: data.hits.length,
    incidents: data.incidents.length,
    open,
    notifications: data.notifications.length,
    levels: severity,
  };

  return (
    <MotionConfig reducedMotion="user">
      <PaletteProvider
        missions={missions}
        currentId={missionId}
        data={data}
        zones={zones}
        counts={counts}
        filter={filter}
        actions={{
          setFocus: (kind) => focusOn(kind, true),
          toggleLevel,
          toggleZone,
          clearFilters: () => setFilter({ ...filter, levels: [], zones: [] }),
          openFrame: setFrameId,
        }}
      >
        {/* One rhythm. The case header, fleet and section bar sit together; below the bar every major
            section is separated by the same --space-section gap. The bar's parent spans every
            section, so it stays pinned all the way down. */}
        <div className="flex flex-col gap-10 sm:gap-12">
          {children}
          <FleetRail missions={missions} summaries={fleet.summaries} currentId={missionId} unavailable={fleet.unavailable} />

          <div className="flex flex-col">
            <ContextBar filter={filter} missionId={missionId} />

            <div className="mt-10 flex flex-col gap-(--space-section) sm:mt-12">
              <Block id="overview" index="01" title="Overview" subtitle="Select a figure to bring its records into Focus">
                <LayoutGroup id="figures">
                  <div className="sheet grid grid-cols-2 gap-px overflow-hidden !bg-line md:grid-cols-3 xl:grid-cols-6">
                    {figures.map((f, index) => (
                      <FigureCell
                        key={f.kind}
                        {...f}
                        index={index}
                        active={filter.focus === f.kind}
                        onSelect={() => setFilter({ ...filter, focus: f.kind })}
                      />
                    ))}
                  </div>
                </LayoutGroup>
              </Block>

              <Block
                id="filters"
                index="02"
                title="Filters"
                subtitle="Narrow Focus and the patrol picture by alert level and by place. The address bar keeps the view."
              >
                <div className="sheet grid overflow-hidden lg:grid-cols-[minmax(0,0.8fr)_minmax(0,1.2fr)] lg:divide-x lg:divide-line max-lg:divide-y max-lg:divide-line">
                  <section aria-label="Severity" className="min-w-0">
                    <SubHead title="Alert level" note="incidents raised at each level" />
                    <ul>
                      {LEVELS.map((level) => (
                        <li key={level} className="border-t border-line first:border-t-0">
                          <SeverityRow level={level} count={severity[level]} active={filter.levels.includes(level)} onToggle={() => toggleLevel(level)} />
                        </li>
                      ))}
                    </ul>
                  </section>
                  <section aria-label="Locations" className="min-w-0">
                    <SubHead title="Place" note="observations · highest alert · incidents" />
                    {zones.length ? (
                      <ul>
                        {zones.map((zone) => (
                          <li key={zone.id} className="border-t border-line first:border-t-0">
                            <LocationRow zone={zone} active={filter.zones.includes(zone.id)} onToggle={() => toggleZone(zone.id)} />
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <p className="px-5 py-6 text-sm text-ink-3">No frame, incident or telemetry record of this mission names a place.</p>
                    )}
                  </section>
                </div>
              </Block>

              <FocusPanel data={data} filter={filter} levels={levels} onFilter={setFilter} onFrame={setFrameId} />

              <PatrolPicture
                data={data}
                filter={filter}
                levels={levels}
                zones={zones}
                missionId={missionId}
                onFrame={setFrameId}
                onToggleZone={toggleZone}
              />

              <FlightTelemetry data={data} />

              <Block
                id="attention"
                index="06"
                title="Needs attention"
                subtitle="The priority queue and the newest owner notifications; the risk mix and the rules behind it"
              >
                <Insights
                  data={data}
                  filter={filter}
                  missionId={missionId}
                  onToggleLevel={toggleLevel}
                  onFocus={(kind) => focusOn(kind, true)}
                />
              </Block>

              <MissionLog data={data} onFrame={setFrameId} />

              <Provenance analysis={analysis} simulated={simulated} />
            </div>
          </div>

          <FrameDrawer data={data} frameId={frameId} levels={levels} onClose={() => setFrameId(null)} onFrame={setFrameId} />
        </div>
      </PaletteProvider>
    </MotionConfig>
  );
}

function SubHead({ title, note }: { title: string; note: string }) {
  return (
    <p className="flex items-baseline justify-between gap-4 border-b border-line bg-surface-2/40 px-5 py-2.5">
      <span className="label text-ink-2">{title}</span>
      <span className="truncate text-[0.6875rem] text-ink-4">{note}</span>
    </p>
  );
}

function FigureCell({
  label,
  value,
  caption,
  icon: Icon,
  active,
  index,
  onSelect,
}: {
  label: string;
  value: number;
  caption: string;
  icon: LucideIcon;
  active: boolean;
  index: number;
  onSelect: () => void;
}) {
  return (
    <button
      type="button"
      aria-pressed={active}
      onClick={onSelect}
      className={cn(
        "group relative flex flex-col items-start px-4 py-4 text-left transition-colors duration-150 sm:px-5 sm:py-5",
        active ? "bg-surface-2" : "bg-surface-1 hover:bg-surface-2/70",
      )}
    >
      <span className={cn("label flex items-center gap-1.5 transition-colors", active ? "text-ink" : "group-hover:text-ink-2")}>
        <Icon aria-hidden="true" className="size-3.5 shrink-0 max-sm:hidden" strokeWidth={1.7} />
        {label}
      </span>
      <AnimatedNumber value={value} delay={0.1 + index * 0.05} className="figure mt-4 text-[1.875rem] sm:mt-5 sm:text-[2.25rem]" />
      <span className="mt-1.5 text-xs text-ink-3">{caption}</span>
      {/* one bronze rule that glides to whichever figure is in focus */}
      {active ? (
        <motion.span
          layoutId="figure-active"
          aria-hidden="true"
          className="absolute inset-x-0 bottom-0 h-[2px] bg-accent"
          transition={{ type: "spring", stiffness: 500, damping: 40 }}
        />
      ) : null}
    </button>
  );
}

function Tick({ on }: { on: boolean }) {
  return (
    <span
      aria-hidden="true"
      className={cn(
        "grid size-[1.125rem] shrink-0 place-items-center rounded-[4px] border transition-colors",
        on ? "border-accent bg-accent text-on-accent" : "border-line-strong text-transparent group-hover:border-ink-4",
      )}
    >
      <Check className="size-3" strokeWidth={2.5} />
    </span>
  );
}

function SeverityRow({ level, count, active, onToggle }: { level: Level; count: number; active: boolean; onToggle: () => void }) {
  return (
    <button type="button" aria-pressed={active} onClick={onToggle} className="row-toggle group flex w-full items-center gap-3.5 px-5 py-3 text-left">
      <Tick on={active} />
      <span className={cn("flex w-[6.5rem] shrink-0 items-center gap-2 text-xs font-semibold tracking-[0.08em]", LEVEL_TEXT[level])}>
        <LevelMark level={level} size={10} />
        <span className="sr-only">{LEVEL_GLYPH[level]}</span>
        {level}
      </span>
      <span className="flex-1" />
      <span className="flex items-baseline gap-1.5">
        <span className="figure text-lg">{count}</span>
        <span className="text-xs text-ink-4">
          {LEVEL_NOUN[level]} incident{count === 1 ? "" : "s"}
        </span>
      </span>
    </button>
  );
}

function LocationRow({ zone, active, onToggle }: { zone: ZoneSummary; active: boolean; onToggle: () => void }) {
  return (
    <button
      type="button"
      aria-pressed={active}
      onClick={onToggle}
      className="row-toggle group grid w-full grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-x-3.5 gap-y-0.5 px-5 py-3 text-left sm:grid-cols-[auto_minmax(0,1fr)_5.5rem_6.5rem_4.5rem]"
    >
      <Tick on={active} />
      <span className="min-w-0">
        <span className="flex items-center gap-2 text-sm font-medium text-ink">
          <span className="truncate">{zone.id}</span>
          {zone.lastLogged ? (
            <span
              className="inline-flex shrink-0 items-center gap-1 text-[0.6875rem] font-normal text-ink-3"
              title="The drone's last logged position was in this zone (recorded, not live)."
            >
              <Navigation aria-hidden="true" className="size-3 text-accent" />
              last logged
            </span>
          ) : null}
        </span>
        <span className="mt-0.5 block text-xs text-ink-4 sm:hidden">
          {zone.frames} observation{zone.frames === 1 ? "" : "s"} · {zone.incidents} incident{zone.incidents === 1 ? "" : "s"}
        </span>
      </span>
      <span className="hidden text-right text-sm text-ink-2 tabular-nums sm:block">
        {zone.frames}
        <span className="ml-1 text-xs text-ink-4">obs.</span>
      </span>
      <span className="flex items-center justify-end gap-1.5 text-xs sm:justify-start">
        {zone.maxLevel ? (
          <span className={cn("inline-flex items-center gap-1.5 font-semibold tracking-[0.08em]", LEVEL_TEXT[zone.maxLevel])}>
            <LevelMark level={zone.maxLevel} size={9} />
            {zone.maxLevel}
          </span>
        ) : (
          <span className="text-ink-4">No incident</span>
        )}
      </span>
      <span className="hidden text-right text-sm text-ink-2 tabular-nums sm:block">
        {zone.incidents}
        <span className="ml-1 text-xs text-ink-4">inc.</span>
      </span>
    </button>
  );
}
