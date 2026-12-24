"use client";

import { Search } from "lucide-react";
import { motion } from "motion/react";
import { useEffect, useRef, useState } from "react";

import { usePalette } from "@/components/command/palette";
import { cn } from "@/lib/cn";
import type { CommandFilter } from "@/lib/command";
import { SECTION_EVENT, scrollToSection } from "@/lib/scroll";

export const SECTIONS = [
  { id: "overview", index: "01", label: "Overview" },
  { id: "filters", index: "02", label: "Filters" },
  { id: "focus", index: "03", label: "Focus" },
  { id: "patrol", index: "04", label: "Patrol" },
  { id: "flight", index: "05", label: "Flight" },
  { id: "attention", index: "06", label: "Attention" },
  { id: "mission-log", index: "07", label: "Log" },
  { id: "provenance", index: "08", label: "Provenance" },
] as const;

/** How far below a section's landing line its top may sit and still count as the one being read. */
const READING_SLACK = 32;
/** Keys that scroll the page when focus is not in a field or a dialog. */
const SCROLL_KEYS = new Set(["ArrowUp", "ArrowDown", "PageUp", "PageDown", "Home", "End", " "]);

/**
 * Which section is being read. A section is current once its top has reached its own landing line
 * (its scroll-margin, the same line a jump to it lands on); before the first section, none is.
 * At the very end of the page the last section is current, even if it is too short to reach the
 * line. A jump to a section (from this bar, the palette or a figure) pins that section until the
 * reader scrolls by hand, so the marker does not flicker through the sections passed on the way,
 * and a short section near the end stays marked once it has been chosen.
 */
function useCurrentSection() {
  const [current, setCurrent] = useState<string | null>(null);
  const pinned = useRef<string | null>(null);

  useEffect(() => {
    let frame = 0;
    const update = () => {
      frame = 0;
      if (pinned.current) {
        setCurrent(pinned.current);
        return;
      }
      const doc = document.documentElement;
      const atEnd = window.innerHeight + window.scrollY >= doc.scrollHeight - 4;
      let next: string | null = null;
      for (const s of SECTIONS) {
        const el = document.getElementById(s.id);
        if (!el) continue;
        const landing = Number.parseFloat(getComputedStyle(el).scrollMarginTop) || 0;
        if (el.getBoundingClientRect().top <= landing + READING_SLACK) next = s.id;
      }
      if (atEnd && next) next = SECTIONS[SECTIONS.length - 1]!.id;
      setCurrent(next);
    };
    const schedule = () => {
      if (!frame) frame = requestAnimationFrame(update);
    };
    const pin = (event: Event) => {
      pinned.current = (event as CustomEvent<string>).detail;
      schedule();
    };
    // any scrolling gesture of the reader's own hands the marker back to the scroll position
    const release = () => {
      if (!pinned.current) return;
      pinned.current = null;
      schedule();
    };

    const onKey = (event: KeyboardEvent) => {
      const target = event.target instanceof Element ? event.target : null;
      if (!SCROLL_KEYS.has(event.key) || target?.closest("input, textarea, select, [contenteditable], [role='dialog']")) return;
      release();
    };

    schedule();
    window.addEventListener("scroll", schedule, { passive: true });
    window.addEventListener("resize", schedule);
    window.addEventListener(SECTION_EVENT, pin);
    window.addEventListener("wheel", release, { passive: true });
    window.addEventListener("touchstart", release, { passive: true });
    window.addEventListener("pointerdown", release, { passive: true });
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("scroll", schedule);
      window.removeEventListener("resize", schedule);
      window.removeEventListener(SECTION_EVENT, pin);
      window.removeEventListener("wheel", release);
      window.removeEventListener("touchstart", release);
      window.removeEventListener("pointerdown", release);
      window.removeEventListener("keydown", onKey);
      if (frame) cancelAnimationFrame(frame);
    };
  }, []);

  return current;
}

/**
 * The Command Centre's contextual navigation: section links that follow the reader, the filters in
 * force and the palette. On wide screens it floats over the work as glass; on phones it is a flush
 * strip under the phone header. Either way it rests at `--context-top`, pinned at every width.
 */
export function ContextBar({ filter, missionId }: { filter: CommandFilter; missionId: string }) {
  const { open } = usePalette();
  const current = useCurrentSection();
  const list = useRef<HTMLOListElement>(null);

  // when the links overflow (narrow screens), keep the current one in view; above the first
  // section, return to the start of the list
  useEffect(() => {
    const box = list.current;
    if (!box || box.scrollWidth <= box.clientWidth) return;
    const link = box.querySelector<HTMLElement>('[aria-current="location"]');
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const left = link ? link.offsetLeft - box.clientWidth / 2 + link.clientWidth / 2 : 0;
    box.scrollTo({ left, behavior: reduce ? "auto" : "smooth" });
  }, [current]);

  const narrowed = [...filter.levels, ...filter.zones];

  return (
    <div className="sticky top-(--context-top) z-20 max-lg:-mx-4 max-lg:border-b max-lg:border-line/80 max-lg:bg-obsidian/85 max-lg:px-3 max-lg:py-2 max-lg:backdrop-blur-xl sm:max-lg:-mx-6 sm:max-lg:px-5 lg:-mx-1">
      <nav
        aria-label="Command Centre sections"
        className="glass flex items-center gap-2 p-1 max-lg:!rounded-lg max-lg:!border-line max-lg:!bg-surface-1/70 max-lg:!shadow-none max-lg:!backdrop-blur-none lg:p-1.5"
      >
        <ol ref={list} className="edge-fade relative flex min-w-0 flex-1 items-center gap-0.5 overflow-x-auto [scrollbar-width:none]">
          {SECTIONS.map((s) => {
            const on = current === s.id;
            return (
              <li key={s.id} className="shrink-0">
                <a
                  href={`#${s.id}`}
                  aria-current={on ? "location" : undefined}
                  onClick={(e) => {
                    e.preventDefault();
                    scrollToSection(s.id);
                  }}
                  className={cn(
                    "relative flex h-8 items-center gap-1.5 rounded-md px-2.5 text-xs transition-colors",
                    on ? "text-ink" : "text-ink-3 hover:bg-white/[0.04] hover:text-ink",
                  )}
                >
                  {on ? (
                    <motion.span
                      layoutId={`context-${missionId}`}
                      aria-hidden="true"
                      className="absolute inset-0 rounded-md border border-line-strong bg-surface-3"
                      transition={{ type: "spring", stiffness: 500, damping: 40 }}
                    />
                  ) : null}
                  <span className={cn("relative font-mono text-[0.6875rem]", on ? "text-accent-ink" : "text-ink-4")}>{s.index}</span>
                  <span className={cn("relative", on && "font-medium")}>{s.label}</span>
                </a>
              </li>
            );
          })}
        </ol>
        <span className="hidden h-5 w-px bg-line-strong md:block" aria-hidden="true" />
        <a
          href="#filters"
          onClick={(e) => {
            e.preventDefault();
            scrollToSection("filters");
          }}
          className="hidden max-w-[16rem] shrink-0 truncate rounded-md px-2 text-xs text-ink-3 hover:text-ink md:block"
          title={narrowed.length ? `Filtered by ${narrowed.join(", ")}` : "No filter: every severity and place"}
        >
          {narrowed.length ? (
            <>
              <span className="mr-1.5 inline-block size-1.5 -translate-y-px rounded-full bg-accent" aria-hidden="true" />
              {narrowed.join(" · ")}
            </>
          ) : (
            "Unfiltered"
          )}
        </a>
        <button
          type="button"
          onClick={() => open()}
          aria-label="Search everything (Ctrl or ⌘ K)"
          className="flex h-8 shrink-0 items-center gap-2 rounded-md border border-line-strong bg-obsidian/60 px-2.5 text-xs text-ink-3 transition-colors hover:border-accent/50 hover:text-ink"
        >
          <Search aria-hidden="true" className="size-3.5" />
          <span className="hidden sm:inline">Search</span>
          <kbd className="kbd max-sm:hidden">⌘K</kbd>
        </button>
      </nav>
    </div>
  );
}
