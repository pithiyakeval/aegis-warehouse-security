import type { ReactNode } from "react";

import { cn } from "@/lib/cn";

/** The top of every workspace: where the operator is, what this place is for, and what kind of data it shows. */
export function WorkspaceHeader({
  eyebrow,
  title,
  description,
  aside,
  children,
}: {
  eyebrow: string;
  title: ReactNode;
  description?: ReactNode;
  aside?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <header className="flex flex-col gap-5 pb-8 lg:flex-row lg:items-end lg:justify-between lg:pb-10">
      <div className="max-w-3xl">
        <p className="eyebrow">{eyebrow}</p>
        <h1 className="mt-2.5 text-display font-semibold text-ink">{title}</h1>
        {description ? <p className="mt-3 max-w-2xl text-[0.9375rem] text-ink-3">{description}</p> : null}
        {children}
      </div>
      {aside ? <div className="shrink-0">{aside}</div> : null}
    </header>
  );
}

export function Section({
  title,
  meta,
  children,
  className,
}: {
  title: string;
  meta?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={cn("py-6", className)}>
      <div className="mb-4 flex items-baseline justify-between gap-4">
        <h2 className="eyebrow">{title}</h2>
        {meta ? <div className="text-xs text-ink-3">{meta}</div> : null}
      </div>
      {children}
    </section>
  );
}

export interface Fact {
  label: string;
  value: ReactNode;
  hint?: string;
}

/** Label/value pairs, aligned on a two-column grid. */
/** Label beside value; `stacked` puts the label above, for narrow columns. */
export function FactList({
  facts,
  className,
  layout = "columns",
}: {
  facts: Fact[];
  className?: string;
  layout?: "columns" | "stacked";
}) {
  const stacked = layout === "stacked";
  return (
    <dl
      className={cn(
        "grid text-sm",
        stacked ? "grid-cols-1 gap-y-4" : "grid-cols-[minmax(7.5rem,max-content)_1fr] gap-x-6 gap-y-3",
        className,
      )}
    >
      {facts.map((f) => (
        <div key={f.label} className={stacked ? "min-w-0" : "contents"}>
          <dt
            className={cn("label", stacked ? "mb-1" : "pt-0.5")}
            title={f.hint}
          >
            {f.label}
          </dt>
          <dd className="min-w-0 break-words text-ink">{f.value}</dd>
        </div>
      ))}
    </dl>
  );
}

/** A large figure with its label: for the few numbers that deserve emphasis. */
export function Figure({ value, label, tone }: { value: ReactNode; label: string; tone?: string }) {
  return (
    <div className="min-w-0">
      <div className={cn("figure text-3xl", tone ?? "text-ink")}>{value}</div>
      <div className="mt-1 text-xs text-ink-3">{label}</div>
    </div>
  );
}
