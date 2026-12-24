"use client";

import { ChevronRight } from "lucide-react";
import { motion } from "motion/react";
import { useMemo } from "react";

import { LevelMark } from "@/components/ui/level-mark";
import { LEVEL_HEX, LEVEL_TEXT } from "@/components/ui/severity";
import { cn } from "@/lib/cn";
import { type CommandData, ruleSummaries } from "@/lib/command";

/** Which deterministic rules matched, how often, at what level and where. Counted from the stored hits. */
export function RulesFired({ data, onShowHits }: { data: CommandData; onShowHits: () => void }) {
  const rules = useMemo(() => ruleSummaries(data.hits), [data.hits]);
  const top = Math.max(1, ...rules.map((r) => r.hits));

  return (
    <section aria-label="Rules that fired" className="flex min-w-0 flex-col p-5 sm:p-6">
      <h3 className="text-base font-semibold text-ink">Rules that fired</h3>
      <p className="mt-0.5 text-xs text-ink-3">Deterministic security rules, counted from the stored hits</p>
      {rules.length ? (
        <ol className="mt-6 mb-6 space-y-5">
          {rules.map((rule, i) => (
            <li key={rule.ruleId}>
              <div className="flex items-baseline justify-between gap-3">
                <p className="min-w-0 text-sm text-ink">
                  <span className="mr-2 font-mono text-[0.6875rem] text-ink-4">R{rule.ruleId}</span>
                  {rule.name}
                </p>
                <span className="shrink-0 text-sm font-medium text-ink tabular-nums">
                  {rule.hits}
                  <span className="ml-1 text-[0.6875rem] text-ink-4">hit{rule.hits === 1 ? "" : "s"}</span>
                </span>
              </div>
              <div className="mt-2 flex items-center gap-3">
                <LevelMark level={rule.level} size={10} />
                <div className="h-1 flex-1 overflow-hidden rounded-full bg-white/[0.05]">
                  <motion.div
                    className="h-full rounded-full"
                    style={{ background: LEVEL_HEX[rule.level] }}
                    initial={{ width: 0 }}
                    whileInView={{ width: `${(rule.hits / top) * 100}%` }}
                    viewport={{ once: true }}
                    transition={{ duration: 0.9, delay: 0.15 + i * 0.08, ease: [0.22, 1, 0.36, 1] }}
                  />
                </div>
              </div>
              <p className="mt-1.5 text-[0.6875rem] text-ink-3">
                <span className={cn("font-semibold tracking-[0.06em]", LEVEL_TEXT[rule.level])}>{rule.level}</span> at most ·{" "}
                {rule.frames} frame{rule.frames === 1 ? "" : "s"} · {rule.zones.join(", ")}
              </p>
            </li>
          ))}
        </ol>
      ) : (
        <p className="mt-6 text-sm text-ink-3">No rule matched any frame of this mission.</p>
      )}
      {rules.length ? (
        <button type="button" onClick={onShowHits} className="btn btn-secondary mt-auto !h-8 self-start text-xs">
          Every rule hit in Focus
          <ChevronRight aria-hidden="true" className="size-3.5" />
        </button>
      ) : null}
    </section>
  );
}
