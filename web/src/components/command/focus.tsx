"use client";

import { ArrowUpRight, ChevronRight, X } from "lucide-react";
import Link from "next/link";
import { AnimatePresence, motion } from "motion/react";
import { type ReactNode, useState } from "react";

import { SECTION_CLASS, SECTION_MOTION, SectionHeading } from "@/components/command/block";
import { Drawer } from "@/components/ui/drawer";
import { FactList } from "@/components/ui/layout";
import { IdRef, ReviewBadge, SeverityMarker, StateDot } from "@/components/ui/marks";
import { AnimatedNumber } from "@/components/ui/animated-number";
import { LevelMark } from "@/components/ui/level-mark";
import { LEVEL_HEX } from "@/components/ui/severity";
import { cn } from "@/lib/cn";
import {
  type CommandData,
  type CommandFilter,
  detectionEvents,
  filterDetections,
  filterFrames,
  filterHits,
  filterIncidents,
  filterNotifications,
  type FocusKind,
  frameTelemetry,
  isNarrowed,
} from "@/lib/command";
import { compareQueue } from "@/lib/incidents";
import { compareSiteTime, formatSiteShort, formatSiteTime } from "@/lib/time";
import { LEVEL_GLYPH, type Level } from "@/lib/vocabulary";
import type { Frame, IncidentListItem, Notification, RuleHit } from "@/server/api/schemas";

const TITLE: Record<FocusKind, string> = {
  frames: "Observations",
  detections: "Detections",
  hits: "Rule hits",
  incidents: "Incidents",
  open: "Open incidents",
  notifications: "Notifications",
};

const EMPTY: Record<FocusKind, string> = {
  frames: "No frame matches these filters.",
  detections: "No detection matches these filters.",
  hits: "No rule hit matches these filters.",
  incidents: "No incident matches these filters.",
  open: "No open incident matches these filters.",
  notifications: "No notification matches these filters.",
};

const PAGE = 12;

/** "Exactly what you selected": the records behind the chosen figure, narrowed by severity and place. */
export function FocusPanel({
  data,
  filter,
  levels,
  onFilter,
  onFrame,
}: {
  data: CommandData;
  filter: CommandFilter;
  levels: Map<string, Level>;
  onFilter: (f: CommandFilter) => void;
  onFrame: (frameId: string) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const rows = focusRows(data, filter, levels, onFrame);
  const visible = expanded ? rows : rows.slice(0, PAGE);

  return (
    <motion.section id="focus" aria-label="Focus" className={SECTION_CLASS} {...SECTION_MOTION}>
      <SectionHeading index="03" title="Focus" subtitle="Exactly the records behind the figure you selected, narrowed by the filters" />
      <div className="sheet overflow-hidden">
        <header className="flex flex-wrap items-center justify-between gap-x-5 gap-y-3 border-b border-line bg-surface-2/40 px-5 py-3.5 sm:px-6">
          <h3 className="flex items-baseline gap-3 text-base font-semibold text-ink">
            <AnimatePresence mode="wait" initial={false}>
              <motion.span
                key={filter.focus}
                initial={{ opacity: 0, y: 4 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -4 }}
                transition={{ duration: 0.16 }}
              >
                {TITLE[filter.focus]}
              </motion.span>
            </AnimatePresence>
            <span className="font-mono text-xs font-normal text-ink-3" aria-live="polite">
              <AnimatedNumber value={rows.length} /> result{rows.length === 1 ? "" : "s"}
            </span>
          </h3>
          <div className="flex flex-wrap items-center gap-2">
            <AnimatePresence initial={false}>
              {filter.levels.map((level) => (
                <Chip key={level} onRemove={() => onFilter({ ...filter, levels: filter.levels.filter((l) => l !== level) })}>
                  <LevelMark level={level} size={9} />
                  <span className="sr-only">{LEVEL_GLYPH[level]}</span>
                  {level}
                </Chip>
              ))}
              {filter.zones.map((zone) => (
                <Chip key={zone} onRemove={() => onFilter({ ...filter, zones: filter.zones.filter((z) => z !== zone) })}>
                  {zone}
                </Chip>
              ))}
            </AnimatePresence>
            {isNarrowed(filter) ? (
              <button type="button" className="btn btn-quiet !h-8 text-xs" onClick={() => onFilter({ ...filter, levels: [], zones: [] })}>
                Clear filters
              </button>
            ) : (
              <span className="text-xs text-ink-4">All alert levels · all places</span>
            )}
          </div>
        </header>

        {rows.length === 0 ? (
          <p className="px-8 py-14 text-center text-sm text-ink-3">{EMPTY[filter.focus]}</p>
        ) : (
          <div
            className={cn(
              filter.focus === "incidents" || filter.focus === "open"
                ? "grid lg:grid-cols-2"
                : "divide-y divide-line",
            )}
          >
            {/* records glide in and out as the filters change, instead of the list being replaced */}
            <AnimatePresence initial={false} mode="popLayout">
              {visible.map((row, index) => (
                <motion.div
                  key={`${filter.focus}:${row.key}`}
                  layout
                  className={cn(
                    "bg-surface-1",
                    (filter.focus === "incidents" || filter.focus === "open") &&
                      "border-line max-lg:[&:not(:last-child)]:border-b lg:[&:nth-child(odd)]:border-r lg:[&:nth-child(n+3)]:border-t",
                  )}
                  initial={{ opacity: 0, y: 8 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, transition: { duration: 0.14 } }}
                  transition={{ duration: 0.3, delay: Math.min(index, 8) * 0.025, ease: [0.22, 1, 0.36, 1] }}
                >
                  {row.node}
                </motion.div>
              ))}
            </AnimatePresence>
          </div>
        )}
        {rows.length > PAGE ? (
          <div className="border-t border-line px-6 py-3.5 text-center">
            <button type="button" className="btn btn-secondary !h-9 text-xs" onClick={() => setExpanded((v) => !v)}>
              {expanded ? "Show fewer" : `Show all ${rows.length}`}
            </button>
          </div>
        ) : null}
      </div>
    </motion.section>
  );
}

function Chip({ children, onRemove }: { children: ReactNode; onRemove: () => void }) {
  return (
    <motion.span
      layout
      initial={{ opacity: 0, scale: 0.92 }}
      animate={{ opacity: 1, scale: 1 }}
      exit={{ opacity: 0, scale: 0.92 }}
      transition={{ type: "spring", stiffness: 500, damping: 34 }}
      className="inline-flex h-8 items-center gap-1.5 rounded-md border border-accent/60 bg-accent-wash pr-1 pl-2.5 text-xs font-medium text-ink"
    >
      {children}
      <button
        type="button"
        onClick={onRemove}
        className="grid size-6 place-items-center rounded text-ink-3 transition-colors hover:bg-white/10 hover:text-ink"
        aria-label="Remove filter"
      >
        <X aria-hidden="true" className="size-3" />
      </button>
    </motion.span>
  );
}

function focusRows(
  data: CommandData,
  filter: CommandFilter,
  levels: Map<string, Level>,
  onFrame: (id: string) => void,
): { key: string; node: ReactNode }[] {
  const zoneOf = new Map(data.frames.map((f) => [f.frame_id, f.location_id]));
  switch (filter.focus) {
    case "incidents":
    case "open":
      return filterIncidents(data, filter, filter.focus === "open")
        .sort(compareQueue)
        .map((incident) => ({
          key: incident.incident_id,
          node: <IncidentCard incident={incident} hits={data.hits.filter((h) => incident.evidence_hit_ids.includes(h.hit_id))} />,
        }));
    case "frames":
      return filterFrames(data, filter, levels)
        .sort((a, b) => compareSiteTime(a.timestamp, b.timestamp))
        .map((frame) => ({ key: frame.frame_id, node: <FrameRow frame={frame} level={levels.get(frame.frame_id) ?? null} onFrame={onFrame} /> }));
    case "detections":
      return filterDetections(data, filter, levels)
        .sort((a, b) => compareSiteTime(a.event.occurred_at ?? "", b.event.occurred_at ?? ""))
        .map(({ event, frame }) => ({
          key: event.event_id,
          node: (
            <RecordRow
              at={event.occurred_at}
              zone={frame?.location_id ?? null}
              marker={<span className="text-[0.6875rem] font-semibold tracking-[0.12em] text-ink-3 uppercase">Detection</span>}
              title={event.summary}
              ids={[event.subject_id]}
              onOpen={frame ? () => onFrame(frame.frame_id) : undefined}
            />
          ),
        }));
    case "hits":
      return filterHits(data, filter)
        .sort((a, b) => compareSiteTime(a.timestamp, b.timestamp))
        .map((hit) => ({
          key: hit.hit_id,
          node: (
            <RecordRow
              at={hit.timestamp}
              zone={hit.location}
              marker={<SeverityMarker level={hit.level} />}
              title={hit.title}
              detail={`Rule ${hit.rule_id} · ${hit.rule_name}`}
              ids={[hit.hit_id]}
              onOpen={() => onFrame(hit.frame_id)}
            />
          ),
        }));
    case "notifications":
      return filterNotifications(data, filter)
        .sort((a, b) => compareSiteTime(b.timestamp, a.timestamp))
        .map((n) => ({ key: n.notification_id, node: <NotificationRow notification={n} zone={zoneOf.get(n.frame_id) ?? null} /> }));
  }
}

function IncidentCard({ incident, hits }: { incident: IncidentListItem; hits: RuleHit[] }) {
  const open = incident.auto_status === "OPEN";
  return (
    <article className="group relative h-full px-5 py-5 transition-colors duration-150 hover:bg-surface-2/50 sm:px-6">
      <span aria-hidden="true" className="absolute inset-y-5 left-0 w-[2px] rounded-r" style={{ background: LEVEL_HEX[incident.level] }} />
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <SeverityMarker level={incident.level} />
        <span className="inline-flex items-center gap-1.5 text-[0.6875rem] text-ink-3">
          <StateDot tone={open ? "attention" : "offline"} />
          {open ? "Open" : "Closed"}
        </span>
        <ReviewBadge status={incident.review_status} />
        <IdRef id={incident.incident_id} kind="incident" className="ml-auto" />
      </div>
      <h4 className="mt-3.5 text-base leading-snug font-semibold text-ink">{incident.title}</h4>
      <p className="mt-1 text-xs text-ink-3">
        {incident.location} · opened <span className="font-mono">{formatSiteTime(incident.opened_at)}</span>
      </p>
      <p className="mt-3 text-sm text-ink-2">{incident.reason}</p>
      <div className="mt-4 border-l-2 border-line-strong pl-3.5">
        <p className="label">Recommended action</p>
        <p className="mt-1 text-sm text-ink">{incident.recommendation}</p>
      </div>
      <ol className="mt-4 space-y-1 text-xs">
        <li className="text-ink-2">
          <span className="mr-2 font-mono text-ink-4">{formatSiteShort(incident.opened_at)}</span>opened
        </li>
        {hits
          .filter((h) => h.timestamp !== incident.opened_at)
          .sort((a, b) => compareSiteTime(a.timestamp, b.timestamp))
          .slice(0, 3)
          .map((h) => (
            <li key={h.hit_id} className="text-ink-2">
              <span className="mr-2 font-mono text-ink-4">{formatSiteShort(h.timestamp)}</span>update: {h.title}
            </li>
          ))}
        {incident.closed_at ? (
          <li className="text-ink-3">
            <span className="mr-2 font-mono text-ink-4">{formatSiteShort(incident.closed_at)}</span>closed automatically
          </li>
        ) : null}
      </ol>
      <div className="mt-4 flex items-center justify-between gap-3">
        <span className="text-xs text-ink-4">
          {incident.evidence_hit_ids.length} rule hit{incident.evidence_hit_ids.length === 1 ? "" : "s"} merged
        </span>
        <Link
          href={`/incidents/${encodeURIComponent(incident.incident_id)}`}
          transitionTypes={["nav-forward"]}
          className="btn btn-secondary !h-8 !px-3 text-xs"
        >
          Open dossier
          <ArrowUpRight aria-hidden="true" className="size-3.5" />
        </Link>
      </div>
    </article>
  );
}

function LevelPill({ level }: { level: Level | null }) {
  if (!level) return <span className="text-[0.6875rem] font-semibold tracking-[0.12em] text-ink-4 uppercase">Normal</span>;
  return <SeverityMarker level={level} />;
}

function FrameRow({ frame, level, onFrame }: { frame: Frame; level: Level | null; onFrame: (id: string) => void }) {
  return (
    <RecordRow
      at={frame.timestamp}
      zone={frame.location_id}
      marker={<LevelPill level={level} />}
      title={frame.description}
      ids={[frame.frame_id]}
      onOpen={() => onFrame(frame.frame_id)}
      mark={<LevelMark level={level} size={10} />}
    />
  );
}

function RecordRow({
  at,
  zone,
  marker,
  title,
  detail,
  ids,
  onOpen,
  mark,
}: {
  at: string | null;
  zone: string | null;
  marker: ReactNode;
  title: string;
  detail?: string;
  ids: string[];
  onOpen?: () => void;
  mark?: ReactNode;
}) {
  const body = (
    <>
      <span className="flex items-center gap-2.5 font-mono text-xs text-ink-2">
        {mark ? <span className="grid w-3 place-items-center">{mark}</span> : null}
        {formatSiteShort(at, { withDay: true })}
      </span>
      <span className="text-xs text-ink-3">{zone ?? "place not recorded"}</span>
      <span className="min-w-0">
        <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
          {marker}
          <span className="text-sm text-ink">{title}</span>
        </span>
        {detail ? <span className="mt-1 block text-xs text-ink-3">{detail}</span> : null}
      </span>
      <span className="hidden items-center gap-2 justify-self-end lg:flex">
        {ids.map((id) => (
          <span key={id} className="font-mono text-[0.6875rem] text-ink-4">
            {id}
          </span>
        ))}
        {onOpen ? <ChevronRight aria-hidden="true" className="size-4 text-ink-4 transition-transform group-hover:translate-x-0.5 group-hover:text-ink-2" /> : null}
      </span>
    </>
  );
  const cls = "group grid w-full items-center gap-x-6 gap-y-1 px-5 py-3.5 text-left sm:px-6 md:grid-cols-[8.5rem_7rem_minmax(0,1fr)_auto]";
  return onOpen ? (
    <button type="button" onClick={onOpen} className={cn(cls, "transition-colors duration-150 hover:bg-surface-2/60")}>
      {body}
    </button>
  ) : (
    <div className={cls}>{body}</div>
  );
}

function NotificationRow({ notification: n, zone }: { notification: Notification; zone: string | null }) {
  return (
    <div className="grid gap-x-6 gap-y-2 px-5 py-4 sm:px-6 md:grid-cols-[8.5rem_minmax(0,1fr)_auto]">
      <span className="flex flex-col gap-1.5">
        <span className="font-mono text-xs text-ink-2">{formatSiteShort(n.timestamp, { withDay: true })}</span>
        <span className="label w-fit rounded border border-line-strong px-1.5 py-px !text-[0.6875rem] text-ink-2">
          {n.kind}
        </span>
      </span>
      <span className="min-w-0">
        <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <SeverityMarker level={n.level} />
          <span className="text-sm font-medium text-ink">{n.title}</span>
        </span>
        <span className="mt-1.5 block text-sm text-ink-2">{n.recommendation}</span>
        <span className="mt-1.5 block text-xs text-ink-4">{zone ?? ""}</span>
      </span>
      <Link
        href={`/incidents/${encodeURIComponent(n.incident_id)}`}
        transitionTypes={["nav-forward"]}
        className="self-start font-mono text-xs text-ink-2 underline decoration-line-strong underline-offset-4 hover:text-ink hover:decoration-accent"
      >
        {n.incident_id}
      </Link>
    </div>
  );
}

/** The frame inspector: the stored frame, its logged telemetry, detections and rule hits. */
export function FrameDrawer({
  data,
  frameId,
  levels,
  onClose,
  onFrame,
}: {
  data: CommandData;
  frameId: string | null;
  levels: Map<string, Level>;
  onClose: () => void;
  onFrame: (id: string) => void;
}) {
  const ordered = [...data.frames].sort((a, b) => compareSiteTime(a.timestamp, b.timestamp) || a.frame_number - b.frame_number);
  const index = ordered.findIndex((f) => f.frame_id === frameId);
  const frame = index >= 0 ? ordered[index]! : null;
  const telemetry = frame ? frameTelemetry(data).get(frame.frame_id) ?? null : null;
  const detections = frame ? detectionEvents(data).filter((d) => d.frame?.frame_id === frame.frame_id) : [];
  const hits = frame ? data.hits.filter((h) => h.frame_id === frame.frame_id) : [];
  const level = frame ? levels.get(frame.frame_id) ?? null : null;
  const prev = index > 0 ? ordered[index - 1] : undefined;
  const next = index >= 0 && index < ordered.length - 1 ? ordered[index + 1] : undefined;

  return (
    <Drawer
      open={frame !== null}
      onOpenChange={(open) => (open ? undefined : onClose())}
      eyebrow="Observation · stored frame"
      title={frame ? <span className="font-mono text-lg">{frame.frame_id}</span> : ""}
      description={frame ? `${formatSiteTime(frame.timestamp, { year: true })} site time · ${frame.location_id ?? "place not recorded"}` : undefined}
    >
      {frame ? (
        <div className="space-y-9">
          <div className="flex items-center justify-between gap-3">
            <LevelPill level={level} />
            <div className="flex gap-2">
              <button type="button" className="btn btn-secondary !h-8 !px-3 text-xs" disabled={!prev} onClick={() => prev && onFrame(prev.frame_id)}>
                ← Previous
              </button>
              <button type="button" className="btn btn-secondary !h-8 !px-3 text-xs" disabled={!next} onClick={() => next && onFrame(next.frame_id)}>
                Next →
              </button>
            </div>
          </div>
          <div>
            <p className="eyebrow mb-3">Description · stored text, verbatim</p>
            <p className="verbatim text-base">{frame.description}</p>
            <p className="mt-3 text-xs text-ink-3">
              {frame.image_reference ? "An image reference is stored for this frame." : "No image stored (text description only)."}
            </p>
          </div>
          <div>
            <p className="eyebrow mb-4">Logged telemetry</p>
            {telemetry ? (
              <FactList
                facts={[
                  { label: "Record", value: <IdRef id={telemetry.telemetry_id} kind="telemetry" /> },
                  { label: "Time (site)", value: formatSiteTime(telemetry.timestamp) },
                  {
                    label: "Position",
                    value: telemetry.latitude !== null && telemetry.longitude !== null ? `${telemetry.latitude}, ${telemetry.longitude}` : "not recorded",
                  },
                  { label: "Altitude", value: telemetry.altitude_m !== null ? `${telemetry.altitude_m} m` : "not recorded" },
                  { label: "Battery", value: telemetry.battery_pct !== null ? `${telemetry.battery_pct} %` : "not recorded" },
                  { label: "Speed", value: telemetry.speed_mps !== null ? `${telemetry.speed_mps} m/s` : "not recorded" },
                  { label: "Heading", value: telemetry.heading_deg !== null ? `${telemetry.heading_deg}°` : "not recorded" },
                ]}
              />
            ) : (
              <p className="text-sm text-ink-3">No telemetry record is linked to this frame.</p>
            )}
          </div>
          <div>
            <p className="eyebrow mb-4">Detections · {detections.length}</p>
            {detections.length ? (
              <ul className="space-y-2 text-sm text-ink">
                {detections.map(({ event }) => (
                  <li key={event.event_id} className="rounded-md border border-line bg-surface-2/50 px-4 py-3">
                    {event.summary}
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-sm text-ink-3">Nothing was detected in this frame&apos;s text.</p>
            )}
          </div>
          <div>
            <p className="eyebrow mb-4">Rule hits · {hits.length}</p>
            {hits.length ? (
              <ul className="space-y-3">
                {hits.map((h) => (
                  <li key={h.hit_id} className="rounded-md border border-line bg-surface-2/50 px-4 py-3">
                    <div className="flex flex-wrap items-center gap-3">
                      <SeverityMarker level={h.level} />
                      <span className="text-sm font-medium text-ink">{h.title}</span>
                    </div>
                    <p className="mt-1.5 text-xs text-ink-3">
                      Rule {h.rule_id} · {h.rule_name} · <span className="font-mono">{h.hit_id}</span>
                    </p>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-sm text-ink-3">No rule matched this frame.</p>
            )}
          </div>
        </div>
      ) : null}
    </Drawer>
  );
}

