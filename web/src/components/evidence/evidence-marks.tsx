import { cn } from "@/lib/cn";
import {
  type EvidenceKindName,
  type FingerprintScopeName,
  INTEGRITY,
  type IntegrityStep,
  KIND_LABEL,
  type RecordValue,
} from "@/lib/evidence";

/**
 * Marks of the Digital Evidence Laboratory. Integrity is drawn in bronze (recorded) or as a hollow
 * mark (unavailable), never in emerald: nothing on the read side verifies a fingerprint.
 */

/** A record's kind, as a quiet engraved tag. */
export function KindTag({ kind, className }: { kind: EvidenceKindName; className?: string }) {
  return (
    <span
      className={cn(
        "inline-flex items-center rounded-[4px] border border-line-strong px-1.5 py-px text-[0.625rem] font-semibold tracking-[0.12em] whitespace-nowrap text-ink-2 uppercase",
        kind === "AUDIT" && "border-dashed",
        className,
      )}
    >
      {KIND_LABEL[kind]}
    </span>
  );
}

/** The fingerprint coverage of one record, in words and a mark. Its title says what it means. */
export function IntegrityMark({ scope, className }: { scope: FingerprintScopeName; className?: string }) {
  const view = INTEGRITY[scope];
  return (
    <span className={cn("inline-flex items-center gap-2 text-xs", className)} title={view.detail}>
      <span
        aria-hidden="true"
        className={cn(
          "inline-block size-2 shrink-0 rotate-45 rounded-[1px]",
          view.tone === "recorded" ? "border border-accent bg-accent/25" : "border border-dashed border-offline",
        )}
      />
      <span className={view.tone === "recorded" ? "text-ink-2" : "text-ink-3"}>{view.label}</span>
    </span>
  );
}

const STEP_MARK: Record<IntegrityStep["state"], { word: string; style: string }> = {
  yes: { word: "Yes", style: "border-accent/60 text-accent-ink" },
  no: { word: "No", style: "border-line-strong text-ink-3" },
  never: { word: "Not claimed", style: "border-line-strong border-dashed text-ink-3" },
};

/** The four integrity states, each answered from what is stored. */
export function IntegrityLadder({ steps, className }: { steps: IntegrityStep[]; className?: string }) {
  return (
    <ol aria-label="Integrity states" className={cn("divide-y divide-line/70", className)}>
      {steps.map((step) => {
        const mark = STEP_MARK[step.state];
        return (
          <li key={step.key} className="grid grid-cols-[minmax(0,1fr)_auto] items-start gap-x-4 gap-y-1 py-3.5">
            <span className="text-sm font-medium text-ink">{step.label}</span>
            <span
              className={cn(
                "inline-flex items-center rounded-[4px] border px-1.5 py-px text-[0.625rem] font-semibold tracking-[0.12em] uppercase",
                mark.style,
              )}
            >
              {mark.word}
            </span>
            <span className="col-span-2 text-xs leading-relaxed text-ink-3">{step.reason}</span>
          </li>
        );
      })}
    </ol>
  );
}

/** A stored record as the API serves it, field by field, verbatim. Server-rendered. */
export function RecordTree({ value, label }: { value: RecordValue; label: string }) {
  return (
    <div aria-label={label} role="group" className="min-w-0 font-mono text-xs">
      <ValueView value={value} />
    </div>
  );
}

function ValueView({ value }: { value: RecordValue }) {
  switch (value.type) {
    case "null":
      return <span className="text-ink-4">null</span>;
    case "text":
      return <span className="[overflow-wrap:anywhere] whitespace-pre-wrap text-ink">{value.value}</span>;
    case "number":
    case "boolean":
      return <span className="text-accent-ink">{value.value}</span>;
    case "list":
      if (value.items.length === 0) return <span className="text-ink-4">[ ] empty</span>;
      return (
        <ol className="space-y-2">
          {value.items.map((item, i) => (
            <li key={i} className="grid grid-cols-[1.75rem_minmax(0,1fr)] gap-2">
              <span className="text-ink-4">[{i}]</span>
              <ValueView value={item} />
            </li>
          ))}
        </ol>
      );
    case "object":
      if (value.fields.length === 0) return <span className="text-ink-4">{"{ } empty"}</span>;
      return (
        <dl className="grid min-w-0 grid-cols-1 gap-x-5 gap-y-2 sm:grid-cols-[minmax(8rem,max-content)_minmax(0,1fr)]">
          {value.fields.map((f) => (
            <div key={f.key} className="contents">
              <dt className="pt-px text-ink-3 [overflow-wrap:anywhere]">{f.key}</dt>
              <dd className={cn("min-w-0", (f.value.type === "object" || f.value.type === "list") && "border-l border-line pl-3")}>
                <ValueView value={f.value} />
              </dd>
            </div>
          ))}
        </dl>
      );
  }
}
