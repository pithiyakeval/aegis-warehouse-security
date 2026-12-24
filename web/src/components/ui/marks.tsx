import { LEVEL_FILL, LEVEL_TEXT } from "@/components/ui/severity";
import { cn } from "@/lib/cn";
import { LEVEL_GLYPH, type Level, REVIEW_LABEL, type ReviewStatus } from "@/lib/vocabulary";

/**
 * Marks that carry meaning. Severity always pairs colour with a glyph and a word; provenance tags
 * say where a record comes from (stored, simulated, deterministic, model...) so it is never implied.
 */


export function SeverityMarker({ level, size = "sm" }: { level: Level; size?: "sm" | "lg" }) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 font-semibold tracking-[0.08em] uppercase",
        size === "lg" ? "text-xs" : "text-[0.6875rem]",
        LEVEL_TEXT[level],
      )}
    >
      <span aria-hidden="true">{LEVEL_GLYPH[level]}</span>
      {level}
    </span>
  );
}

/** A thin vertical bar in the severity colour, for row edges. Decorative: the marker carries the meaning. */
export function SeverityBar({ level, className }: { level: Level; className?: string }) {
  return <span aria-hidden="true" className={cn("block w-0.5 rounded-full", LEVEL_FILL[level], className)} />;
}

const REVIEW_STYLE: Record<ReviewStatus, string> = {
  NEW: "text-accent-ink border-accent/40",
  ACKNOWLEDGED: "text-ink-2 border-line-strong",
  INVESTIGATING: "text-attention border-attention/40",
  RESOLVED: "text-ok border-ok/40",
  FALSE_ALARM: "text-ink-3 border-line-strong",
};

export function ReviewBadge({ status }: { status: ReviewStatus }) {
  return (
    <span
      className={cn(
        "inline-flex items-center rounded-[4px] border px-1.5 py-px text-[0.6875rem] font-medium tracking-wide",
        REVIEW_STYLE[status],
      )}
    >
      {REVIEW_LABEL[status]}
    </span>
  );
}

export type ProvenanceKind =
  | "stored"
  | "session"
  | "recorded"
  | "simulated"
  | "deterministic"
  | "model"
  | "read-only"
  | "text-perception";

const PROVENANCE: Record<ProvenanceKind, { label: string; title: string; style: string }> = {
  stored: { label: "Stored", title: "Read from the AEGIS database", style: "text-ink-2 border-line-strong" },
  session: {
    label: "Session",
    title: "Held in this browser session only; never written to the database",
    style: "text-ink-2 border-line-strong border-dashed",
  },
  recorded: { label: "Recorded", title: "Recorded mission data", style: "text-ink-2 border-line-strong" },
  simulated: {
    label: "Simulated",
    title: "Generated mission data, not a real flight",
    style: "text-simulated border-simulated/45 bg-simulated-wash",
  },
  deterministic: {
    label: "Deterministic",
    title: "Produced by the deterministic rules pipeline; no language model",
    style: "text-ink-2 border-line-strong",
  },
  model: {
    label: "Model output",
    title: "Written by a language model: interpretation, checked against cited evidence",
    style: "text-model border-model/45 bg-model-wash",
  },
  "read-only": { label: "Read only", title: "Nothing here can change stored records", style: "text-ink-3 border-line" },
  "text-perception": {
    label: "Text perception",
    title: "Detections were read from stored frame TEXT descriptions, not from images",
    style: "text-simulated border-simulated/35",
  },
};

export function ProvenanceTag({ kind }: { kind: ProvenanceKind }) {
  const p = PROVENANCE[kind];
  return (
    <span
      title={p.title}
      className={cn(
        "inline-flex items-center rounded-[4px] border px-1.5 py-px text-[0.625rem] font-semibold tracking-[0.12em] uppercase",
        p.style,
      )}
    >
      {p.label}
    </span>
  );
}

export function ProvenanceTags({ kinds, className }: { kinds: ProvenanceKind[]; className?: string }) {
  return (
    <span className={cn("inline-flex flex-wrap items-center gap-1.5", className)}>
      {kinds.map((k) => (
        <ProvenanceTag key={k} kind={k} />
      ))}
    </span>
  );
}

export type StateTone = "ok" | "attention" | "danger" | "offline" | "neutral";

const TONE: Record<StateTone, string> = {
  ok: "bg-ok",
  attention: "bg-attention",
  danger: "bg-danger",
  offline: "border border-offline bg-transparent",
  neutral: "bg-ink-3",
};

/** A static state dot. It never pulses: nothing in AEGIS is live. */
export function StateDot({ tone, className }: { tone: StateTone; className?: string }) {
  return <span aria-hidden="true" className={cn("inline-block size-1.5 shrink-0 rounded-full", TONE[tone], className)} />;
}

/** A stored ID, verbatim and selectable. `kind` is announced to screen readers. */
export function IdRef({ id, kind, className }: { id: string; kind?: string; className?: string }) {
  return (
    <span className={cn("id-ref", className)} title={kind ? `${kind} ${id}` : id}>
      {kind ? <span className="sr-only">{kind} </span> : null}
      {id}
    </span>
  );
}

/** A mission's stored lifecycle status. `PROCESSING` is a stored state (started, not ended), not a live link. */
export const MISSION_STATUS: Record<
  "CREATED" | "PROCESSING" | "COMPLETED" | "FAILED",
  { label: string; tone: Exclude<StateTone, "neutral"> }
> = {
  COMPLETED: { label: "Completed", tone: "ok" },
  PROCESSING: { label: "Running", tone: "attention" },
  FAILED: { label: "Failed", tone: "danger" },
  CREATED: { label: "Not started", tone: "offline" },
};

/** Frame-to-telemetry correlation quality: exact is healthy, approximate needs care, missing has none. */
export const CORRELATION_TONE: Record<"EXACT" | "APPROXIMATE" | "MISSING", StateTone> = {
  EXACT: "ok",
  APPROXIMATE: "attention",
  MISSING: "offline",
};
