"use client";

import { motion } from "motion/react";
import type { ReactNode } from "react";

import { cn } from "@/lib/cn";

/**
 * Every major Command Centre section shares this shell, so the page keeps one rhythm: the same
 * landing offset under the sticky context bar (`--section-offset`), the same entrance and the same
 * heading. The gap between sections belongs to the parent (`--space-section`).
 */
export const SECTION_CLASS = "scroll-mt-(--section-offset)";

/** A short fade up as a section first scrolls into view; with reduced motion only the fade remains. */
export const SECTION_MOTION = {
  initial: { opacity: 0, y: 10 },
  whileInView: { opacity: 1, y: 0 },
  viewport: { once: true, amount: 0.04 },
  transition: { duration: 0.45, ease: [0.22, 1, 0.36, 1] },
} as const;

export function Block({
  id,
  index,
  title,
  subtitle,
  aside,
  className,
  children,
}: {
  id?: string;
  index?: string;
  title: string;
  subtitle?: string;
  aside?: ReactNode;
  className?: string;
  children: ReactNode;
}) {
  return (
    <motion.section id={id} aria-label={title} className={cn(SECTION_CLASS, className)} {...SECTION_MOTION}>
      <SectionHeading index={index} title={title} subtitle={subtitle} aside={aside} />
      {children}
    </motion.section>
  );
}

/**
 * The section heading: a rule carrying the section's index, then the title in the section size,
 * a one-line note and, on the right, the section's own control (if any).
 */
export function SectionHeading({
  index,
  title,
  subtitle,
  aside,
  as: Tag = "h2",
}: {
  index?: string;
  title: ReactNode;
  subtitle?: string;
  aside?: ReactNode;
  as?: "h2" | "h3";
}) {
  return (
    <header className="mb-6 sm:mb-7">
      <div aria-hidden="true" className="flex items-center gap-3">
        {index ? <span className="font-mono text-xs text-ink-3 tabular-nums">{index}</span> : null}
        <span className="h-px flex-1 bg-line" />
      </div>
      <div className="mt-4 flex flex-wrap items-end justify-between gap-x-8 gap-y-4">
        <div className="min-w-0">
          <Tag className="text-section font-semibold text-ink">{title}</Tag>
          {subtitle ? <p className="mt-2 max-w-[68ch] text-sm leading-relaxed text-ink-3">{subtitle}</p> : null}
        </div>
        {aside}
      </div>
    </header>
  );
}
