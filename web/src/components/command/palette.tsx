"use client";

import * as Dialog from "@radix-ui/react-dialog";
import { Command } from "cmdk";
import {
  ArrowUpRight,
  Bell,
  Check,
  ChevronsUpDown,
  CircleDot,
  CornerDownLeft,
  Film,
  LayoutGrid,
  Layers,
  ListTree,
  type LucideIcon,
  MapPin,
  Plane,
  Route,
  ScanSearch,
  Search,
  ShieldCheck,
  SlidersHorizontal,
  Zap,
} from "lucide-react";
import { useRouter } from "next/navigation";
import { createContext, type ReactNode, use, useEffect, useState } from "react";

import { LevelMark } from "@/components/ui/level-mark";
import { MISSION_STATUS, StateDot } from "@/components/ui/marks";
import { LEVEL_TEXT } from "@/components/ui/severity";
import { cn } from "@/lib/cn";
import { scrollToSection } from "@/lib/scroll";
import type { CommandData, CommandFilter, FocusKind, ZoneSummary } from "@/lib/command";
import { compareQueue } from "@/lib/incidents";
import { compareSiteTime, formatSiteShort } from "@/lib/time";
import { LEVEL_GLYPH, LEVELS, type Level } from "@/lib/vocabulary";

export interface MissionOption {
  id: string;
  name: string;
  status: "CREATED" | "PROCESSING" | "COMPLETED" | "FAILED";
  simulated: boolean;
  startedAt: string | null;
  frames: number;
}

export { MISSION_STATUS } from "@/components/ui/marks";

type Page = "all" | "missions";

const PaletteContext = createContext<{ open: (page?: Page) => void } | null>(null);

/** Opens the Command Centre palette from anywhere inside it (the summary's mission card, the hint). */
export function usePalette() {
  const api = use(PaletteContext);
  if (!api) throw new Error("usePalette needs the Command Centre");
  return api;
}

/** The "Mission in view" card: opens the palette on the mission list. `inset`: borderless, a row inside a panel. */
export function MissionTrigger({
  missions,
  currentId,
  inset = false,
}: {
  missions: MissionOption[];
  currentId: string;
  inset?: boolean;
}) {
  const { open } = usePalette();
  const current = missions.find((m) => m.id === currentId);
  return (
    <button
      type="button"
      onClick={() => open("missions")}
      className={cn(
        "group flex w-full items-center gap-4 text-left transition-colors",
        inset ? "px-5 py-4 hover:bg-surface-2" : "sheet px-4 py-3 hover:border-line-strong hover:bg-surface-2",
      )}
    >
      <span className="min-w-0 flex-1">
        <span className="label block">Mission in view</span>
        <span className={cn("mt-1.5 block font-medium text-ink", inset ? "text-[0.9375rem] leading-snug" : "truncate text-sm")}>
          {current?.name ?? currentId}
        </span>
        <span className="mt-0.5 block font-mono text-[0.6875rem] text-ink-4">{currentId}</span>
      </span>
      <ChevronsUpDown aria-hidden="true" className="size-4 shrink-0 text-ink-3 transition-colors group-hover:text-ink" />
    </button>
  );
}

const FOCUS: { kind: FocusKind; label: string; icon: LucideIcon }[] = [
  { kind: "frames", label: "Observations", icon: Film },
  { kind: "detections", label: "Detections", icon: ScanSearch },
  { kind: "hits", label: "Rule hits", icon: Zap },
  { kind: "incidents", label: "Incidents", icon: Layers },
  { kind: "open", label: "Open incidents", icon: CircleDot },
  { kind: "notifications", label: "Notifications", icon: Bell },
];

const SECTIONS: { id: string; label: string; icon: LucideIcon }[] = [
  { id: "overview", label: "Overview", icon: LayoutGrid },
  { id: "filters", label: "Filters", icon: SlidersHorizontal },
  { id: "focus", label: "Focus", icon: ListTree },
  { id: "patrol", label: "Patrol picture", icon: Route },
  { id: "flight", label: "Flight telemetry", icon: Plane },
  { id: "attention", label: "Needs attention", icon: Bell },
  { id: "mission-log", label: "Mission log", icon: ListTree },
  { id: "provenance", label: "How this picture was produced", icon: ShieldCheck },
];

export interface PaletteActions {
  setFocus: (kind: FocusKind) => void;
  toggleLevel: (level: Level) => void;
  toggleZone: (zone: string) => void;
  clearFilters: () => void;
  openFrame: (frameId: string) => void;
}

/**
 * The Command Centre palette (cmdk): switch mission, bring records into focus, filter by severity
 * or place, open an incident dossier or a frame, or jump to a section. Ctrl/⌘ K or "/" opens it.
 */
export function PaletteProvider({
  children,
  missions,
  currentId,
  data,
  zones,
  counts,
  filter,
  actions,
}: {
  children: ReactNode;
  missions: MissionOption[];
  currentId: string;
  data: CommandData;
  zones: ZoneSummary[];
  counts: Record<FocusKind, number> & { levels: Record<Level, number> };
  filter: CommandFilter;
  actions: PaletteActions;
}) {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [page, setPage] = useState<Page>("all");
  const [search, setSearch] = useState("");

  const show = (next: Page = "all") => {
    setPage(next);
    setSearch("");
    setOpen(true);
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const typing = e.target instanceof HTMLElement && (e.target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName));
      if ((e.key === "k" || e.key === "K") && (e.metaKey || e.ctrlKey)) {
        e.preventDefault();
        setOpen((o) => !o);
        setPage("all");
        setSearch("");
      } else if (e.key === "/" && !typing && !e.metaKey && !e.ctrlKey && !e.altKey) {
        e.preventDefault();
        setPage("all");
        setSearch("");
        setOpen(true);
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);

  const run = (action: () => void) => {
    setOpen(false);
    action();
  };

  const incidents = [...data.incidents].sort(compareQueue);
  const frames = [...data.frames].sort((a, b) => compareSiteTime(a.timestamp, b.timestamp));

  return (
    <PaletteContext value={{ open: show }}>
      {children}
      <Dialog.Root open={open} onOpenChange={setOpen}>
        <Dialog.Portal>
          <Dialog.Overlay className="palette-overlay fixed inset-0 z-40 bg-obsidian/60 backdrop-blur-[3px]" />
          <Dialog.Content className="palette glass fixed top-[11vh] left-1/2 z-50 flex max-h-[72vh] w-[min(44rem,calc(100vw-2rem))] -translate-x-1/2 flex-col overflow-hidden focus-visible:outline-none">
            <Dialog.Title className="sr-only">Command Centre palette</Dialog.Title>
            <Dialog.Description className="sr-only">
              Type to search missions, incidents, frames, places and actions; arrow keys to move, Enter to run.
            </Dialog.Description>
      <Command
        label="Command Centre palette"
        loop
        className="flex min-h-0 flex-1 flex-col"
        onKeyDown={(e) => {
          if (e.key === "Backspace" && search === "" && page !== "all") {
            e.preventDefault();
            setPage("all");
          }
        }}
      >
        <div className="flex items-center gap-3 border-b border-line px-5">
          <Search aria-hidden="true" className="size-4 text-ink-3" />
          {page === "missions" ? (
            <span className="rounded border border-line-strong bg-surface-2 px-2 py-0.5 text-[0.6875rem] font-medium text-ink-2">Missions</span>
          ) : null}
          <Command.Input
            value={search}
            onValueChange={(v) => setSearch(v.slice(0, 120))}
            placeholder={page === "missions" ? "Search missions by name or ID" : "Search missions, incidents, frames, places, actions…"}
            className="h-14 min-w-0 flex-1 bg-transparent text-base text-ink placeholder:text-ink-4 focus-visible:outline-none"
          />
          <kbd className="kbd">Esc</kbd>
        </div>
        <Command.List className="min-h-0 flex-1 overflow-y-auto overscroll-contain p-2 [&_[cmdk-group-heading]]:px-3 [&_[cmdk-group-heading]]:pt-3 [&_[cmdk-group-heading]]:pb-1.5 [&_[cmdk-group-heading]]:text-[0.6875rem] [&_[cmdk-group-heading]]:font-medium [&_[cmdk-group-heading]]:tracking-[0.08em] [&_[cmdk-group-heading]]:text-ink-4 [&_[cmdk-group-heading]]:uppercase">
          <Command.Empty className="px-4 py-12 text-center text-sm text-ink-3">Nothing matches “{search}”.</Command.Empty>

          <Command.Group heading={`Stored missions · ${missions.length}`}>
            {(page === "missions" ? missions : missions.slice(0, search ? missions.length : 5)).map((m) => {
              const status = MISSION_STATUS[m.status];
              return (
                <Item
                  key={m.id}
                  value={`mission ${m.id}`}
                  keywords={[m.name, m.status, m.simulated ? "simulated" : "recorded"]}
                  onSelect={() => run(() => m.id !== currentId && router.push(`/command?mission=${encodeURIComponent(m.id)}`))}
                >
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-sm text-ink">{m.name}</span>
                    <span className="mt-0.5 flex flex-wrap items-center gap-x-3 font-mono text-[0.6875rem] text-ink-3">
                      {m.id}
                      <span>{formatSiteShort(m.startedAt, { withDay: true })}</span>
                      <span>{m.frames} frames</span>
                    </span>
                  </span>
                  <span className="hidden items-center gap-1.5 text-[0.6875rem] text-ink-2 sm:flex">
                    <StateDot tone={status.tone} />
                    {status.label}
                  </span>
                  {m.simulated ? (
                    <span className="rounded border border-simulated/40 bg-simulated-wash px-1.5 py-px text-[0.6875rem] font-semibold tracking-[0.1em] text-simulated uppercase">
                      Simulated
                    </span>
                  ) : null}
                  {m.id === currentId ? <Check aria-label="in view" className="size-4 text-accent" /> : <span className="size-4" />}
                </Item>
              );
            })}
            {page === "all" && !search && missions.length > 5 ? (
              <Item value="show every mission" onSelect={() => show("missions")}>
                <span className="flex-1 text-sm text-ink-2">All {missions.length} stored missions…</span>
              </Item>
            ) : null}
          </Command.Group>

          {page === "all" ? (
            <>
              <Command.Group heading="Bring into focus">
                {FOCUS.map(({ kind, label, icon: Icon }) => (
                  <Item key={kind} value={`focus ${label}`} keywords={["show", "list", "overview"]} onSelect={() => run(() => actions.setFocus(kind))}>
                    <Icon aria-hidden="true" className="size-4 text-ink-3" strokeWidth={1.7} />
                    <span className="flex-1 text-sm text-ink">{label}</span>
                    <span className="font-mono text-xs text-ink-3">{counts[kind]}</span>
                    {filter.focus === kind ? <Check aria-label="in focus" className="size-4 text-accent" /> : <span className="size-4" />}
                  </Item>
                ))}
              </Command.Group>

              <Command.Group heading="Filter by severity">
                {LEVELS.map((level) => (
                  <Item key={level} value={`severity ${level}`} keywords={["level", "filter", LEVEL_GLYPH[level]]} onSelect={() => run(() => actions.toggleLevel(level))}>
                    <LevelMark level={level} size={11} />
                    <span className={cn("flex-1 text-sm font-medium tracking-[0.06em]", LEVEL_TEXT[level])}>{level}</span>
                    <span className="font-mono text-xs text-ink-3">
                      {counts.levels[level]} incident{counts.levels[level] === 1 ? "" : "s"}
                    </span>
                    {filter.levels.includes(level) ? <Check aria-label="filtering" className="size-4 text-accent" /> : <span className="size-4" />}
                  </Item>
                ))}
              </Command.Group>

              {zones.length ? (
                <Command.Group heading="Filter by place">
                  {zones.map((z) => (
                    <Item key={z.id} value={`place ${z.id}`} keywords={["zone", "location", "filter"]} onSelect={() => run(() => actions.toggleZone(z.id))}>
                      <MapPin aria-hidden="true" className="size-4 text-ink-3" strokeWidth={1.7} />
                      <span className="flex-1 text-sm text-ink">{z.id}</span>
                      <span className="font-mono text-xs text-ink-3">
                        {z.frames} frames · {z.incidents} incidents
                      </span>
                      {filter.zones.includes(z.id) ? <Check aria-label="filtering" className="size-4 text-accent" /> : <span className="size-4" />}
                    </Item>
                  ))}
                  {filter.levels.length || filter.zones.length ? (
                    <Item value="clear every filter" keywords={["reset", "all"]} onSelect={() => run(actions.clearFilters)}>
                      <span className="flex-1 text-sm text-ink-2">Clear filters</span>
                    </Item>
                  ) : null}
                </Command.Group>
              ) : null}

              {incidents.length ? (
                <Command.Group heading={`Incidents · open the dossier`}>
                  {incidents.map((i) => (
                    <Item
                      key={i.incident_id}
                      value={`incident ${i.incident_id}`}
                      keywords={[i.title, i.location, i.level, i.review_status]}
                      onSelect={() => run(() => router.push(`/incidents/${encodeURIComponent(i.incident_id)}`))}
                    >
                      <LevelMark level={i.level} size={11} />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm text-ink">{i.title}</span>
                        <span className="mt-0.5 block font-mono text-[0.6875rem] text-ink-3">
                          {i.incident_id} · {i.location}
                        </span>
                      </span>
                      <ArrowUpRight aria-hidden="true" className="size-4 text-ink-4" />
                    </Item>
                  ))}
                </Command.Group>
              ) : null}

              {search ? (
                <Command.Group heading="Observations · open the frame">
                  {frames.map((f) => (
                    <Item
                      key={f.frame_id}
                      value={`frame ${f.frame_id}`}
                      keywords={[f.description, f.location_id ?? "", formatSiteShort(f.timestamp)]}
                      onSelect={() => run(() => actions.openFrame(f.frame_id))}
                    >
                      <Film aria-hidden="true" className="size-4 shrink-0 text-ink-3" strokeWidth={1.7} />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm text-ink">{f.description}</span>
                        <span className="mt-0.5 block font-mono text-[0.6875rem] text-ink-3">
                          {formatSiteShort(f.timestamp)} · {f.location_id ?? "place not recorded"} · {f.frame_id}
                        </span>
                      </span>
                    </Item>
                  ))}
                </Command.Group>
              ) : null}

              <Command.Group heading="Jump to">
                {SECTIONS.map(({ id, label, icon: Icon }) => (
                  <Item key={id} value={`section ${label}`} keywords={["go", "scroll"]} onSelect={() => run(() => scrollToSection(id))}>
                    <Icon aria-hidden="true" className="size-4 text-ink-3" strokeWidth={1.7} />
                    <span className="flex-1 text-sm text-ink">{label}</span>
                  </Item>
                ))}
                <Item value="incident queue" keywords={["go", "all incidents", "review"]} onSelect={() => run(() => router.push(`/incidents?mission=${encodeURIComponent(currentId)}`))}>
                  <Layers aria-hidden="true" className="size-4 text-ink-3" strokeWidth={1.7} />
                  <span className="flex-1 text-sm text-ink">This mission in the incident queue</span>
                  <ArrowUpRight aria-hidden="true" className="size-4 text-ink-4" />
                </Item>
              </Command.Group>
            </>
          ) : null}
        </Command.List>
        <p className="flex items-center gap-4 border-t border-line px-5 py-2.5 text-[0.6875rem] text-ink-4">
          <span>↑ ↓ to move</span>
          <span className="inline-flex items-center gap-1">
            <CornerDownLeft aria-hidden="true" className="size-3" /> to run
          </span>
          {page !== "all" ? <span>⌫ back to everything</span> : <span>Ctrl/⌘ K or / anywhere</span>}
          <span className="ml-auto">{missions.length} stored missions</span>
        </p>
      </Command>
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
    </PaletteContext>
  );
}

function Item({
  value,
  keywords,
  onSelect,
  children,
}: {
  value: string;
  keywords?: string[];
  onSelect: () => void;
  children: ReactNode;
}) {
  return (
    <Command.Item
      value={value}
      keywords={keywords}
      onSelect={onSelect}
      className="relative flex cursor-pointer items-center gap-3.5 rounded-lg px-3.5 py-2.5 transition-colors duration-150 data-[selected=true]:bg-white/[0.05] data-[selected=true]:before:absolute data-[selected=true]:before:inset-y-2 data-[selected=true]:before:left-0 data-[selected=true]:before:w-[2px] data-[selected=true]:before:rounded-full data-[selected=true]:before:bg-accent"
    >
      {children}
    </Command.Item>
  );
}
