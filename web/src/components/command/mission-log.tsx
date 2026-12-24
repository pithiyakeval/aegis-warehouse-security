"use client";

import {
  ArrowUpRight,
  Bell,
  CircleCheck,
  CircleOff,
  Film,
  FolderClosed,
  FolderOpen,
  type LucideIcon,
  Play,
  ScanSearch,
  UserCheck,
  Zap,
} from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import Link from "next/link";
import { useMemo, useState } from "react";

import { Block } from "@/components/command/block";
import { cn } from "@/lib/cn";
import { type CommandData, EVENT_LABEL, eventKindCounts, orderedEvents } from "@/lib/command";
import { formatSiteShort } from "@/lib/time";
import type { MissionEvent } from "@/server/api/schemas";

type Kind = MissionEvent["kind"];

// Event kinds differ by icon and word; colour is kept for state only (a completed or failed
// mission). Severity colours stay with levels, so a rule hit is not painted as if it were HIGH.
const NEUTRAL = "text-ink-2 border-line-strong bg-surface-1";
const KIND_STYLE: Record<Kind, { icon: LucideIcon; tone: string }> = {
  MISSION_STARTED: { icon: Play, tone: NEUTRAL },
  FRAME: { icon: Film, tone: "text-ink-3 border-line bg-surface-1" },
  DETECTION: { icon: ScanSearch, tone: NEUTRAL },
  RULE_HIT: { icon: Zap, tone: NEUTRAL },
  INCIDENT_OPENED: { icon: FolderOpen, tone: "text-ink border-ink-4 bg-surface-2" },
  NOTIFICATION: { icon: Bell, tone: NEUTRAL },
  INCIDENT_CLOSED: { icon: FolderClosed, tone: NEUTRAL },
  REVIEW_ACTION: { icon: UserCheck, tone: NEUTRAL },
  MISSION_COMPLETED: { icon: CircleCheck, tone: "text-ok border-ok/40 bg-surface-1" },
  MISSION_FAILED: { icon: CircleOff, tone: "text-danger border-danger/40 bg-surface-1" },
};

/** By default the log leaves out the two noisiest kinds; one click brings them back. */
const QUIET: Kind[] = ["FRAME", "DETECTION"];
const PAGE = 24;

/**
 * The mission's event history as the API derived it from stored records, in causal order. Every
 * summary is the API's own text. Frames, detections and rule hits open the frame; incident events
 * and notifications open the dossier.
 */
export function MissionLog({
  data,
  onFrame,
  index = "07",
}: {
  data: CommandData;
  onFrame: (frameId: string) => void;
  index?: string | null;
}) {
  const counts = useMemo(() => eventKindCounts(data.events), [data.events]);
  const [kinds, setKinds] = useState<Kind[]>(() => counts.map((c) => c.kind).filter((k) => !QUIET.includes(k)));
  const [expanded, setExpanded] = useState(false);
  const events = useMemo(() => (kinds.length ? orderedEvents(data.events, kinds) : []), [data.events, kinds]);
  const visible = expanded ? events : events.slice(0, PAGE);

  const hitFrame = useMemo(() => new Map(data.hits.map((h) => [h.hit_id, h.frame_id])), [data.hits]);
  const notificationIncident = useMemo(() => new Map(data.notifications.map((n) => [n.notification_id, n.incident_id])), [data.notifications]);
  const frameIds = useMemo(() => new Set(data.frames.map((f) => f.frame_id)), [data.frames]);

  const target = (e: MissionEvent): { frame?: string; incident?: string } => {
    switch (e.kind) {
      case "FRAME":
        return frameIds.has(e.subject_id) ? { frame: e.subject_id } : {};
      case "DETECTION": {
        const frame = e.refs.find((r) => frameIds.has(r));
        return frame ? { frame } : {};
      }
      case "RULE_HIT": {
        const frame = hitFrame.get(e.subject_id);
        return frame ? { frame } : {};
      }
      case "INCIDENT_OPENED":
      case "INCIDENT_CLOSED":
      case "REVIEW_ACTION":
        return { incident: e.subject_id };
      case "NOTIFICATION": {
        const incident = notificationIncident.get(e.subject_id);
        return incident ? { incident } : {};
      }
      default:
        return {};
    }
  };

  const toggle = (kind: Kind) => setKinds((ks) => (ks.includes(kind) ? ks.filter((k) => k !== kind) : [...ks, kind]));

  return (
    <Block
      id="mission-log"
      title="Mission log"
      index={index ?? undefined}
      subtitle="Everything the stored records say happened, in causal order, in the API's own words"
    >
      <div>
        <div className="flex flex-wrap gap-2 pb-4" role="group" aria-label="Event kinds shown">
          {counts.map(({ kind, count }) => {
            const on = kinds.includes(kind);
            const { icon: Icon } = KIND_STYLE[kind];
            return (
              <motion.button
                key={kind}
                type="button"
                aria-pressed={on}
                onClick={() => toggle(kind)}
                whileTap={{ scale: 0.97 }}
                className="chip"
              >
                <Icon aria-hidden="true" className="size-3.5" strokeWidth={1.8} />
                {EVENT_LABEL[kind]}
                <span className={cn("font-mono", on ? "text-ink-3" : "text-ink-4")}>{count}</span>
              </motion.button>
            );
          })}
        </div>

        {events.length === 0 ? (
          <p className="px-8 py-14 text-center text-sm text-ink-3">Choose at least one kind of event to show.</p>
        ) : (
          <ol className="relative border-y border-line py-3">
            <span aria-hidden="true" className="absolute top-6 bottom-6 left-4 w-px bg-line-strong" />
            <AnimatePresence initial={false} mode="popLayout">
              {visible.map((e) => {
                const { icon: Icon, tone } = KIND_STYLE[e.kind];
                const go = target(e);
                return (
                  <motion.li
                    key={e.event_id}
                    layout
                    initial={{ opacity: 0, x: -10 }}
                    animate={{ opacity: 1, x: 0 }}
                    exit={{ opacity: 0, x: 10 }}
                    transition={{ duration: 0.28, ease: [0.22, 1, 0.36, 1] }}
                    className="relative flex gap-4 py-2"
                  >
                    <span className={cn("relative z-10 grid size-8 shrink-0 place-items-center rounded-full border", tone)}>
                      <Icon aria-hidden="true" className="size-3.5" strokeWidth={1.8} />
                    </span>
                    <div className="min-w-0 flex-1 pt-0.5">
                      <p className="flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[0.6875rem]">
                        <span className="font-mono text-ink-2">{formatSiteShort(e.occurred_at, { withDay: true })}</span>
                        <span className="label">{EVENT_LABEL[e.kind]}</span>
                      </p>
                      <p className="mt-0.5 text-sm text-ink">{e.summary}</p>
                    </div>
                    {go.frame ? (
                      <button type="button" onClick={() => onFrame(go.frame!)} className="btn btn-secondary !h-8 shrink-0 self-center !px-3 text-[0.6875rem]">
                        Frame
                      </button>
                    ) : go.incident ? (
                      <Link
                        href={`/incidents/${encodeURIComponent(go.incident)}`}
                        transitionTypes={["nav-forward"]}
                        className="btn btn-secondary !h-8 shrink-0 self-center !px-3 text-[0.6875rem]"
                      >
                        Dossier
                        <ArrowUpRight aria-hidden="true" className="size-3" />
                      </Link>
                    ) : null}
                  </motion.li>
                );
              })}
            </AnimatePresence>
          </ol>
        )}
        {events.length > PAGE ? (
          <div className="pt-4 text-center">
            <button type="button" className="btn btn-secondary !h-9 text-xs" onClick={() => setExpanded((v) => !v)}>
              {expanded ? "Show fewer" : `Show all ${events.length} events`}
            </button>
          </div>
        ) : null}
      </div>
    </Block>
  );
}
