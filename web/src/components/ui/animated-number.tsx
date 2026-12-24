"use client";

import { animate, useInView, useReducedMotion } from "motion/react";
import { useEffect, useLayoutEffect, useRef } from "react";

import { cn } from "@/lib/cn";

/**
 * A whole number that counts up when it scrolls into view, and glides from the old value to the new
 * one when it changes (a filter, a new mission). The server renders the true value; screen readers
 * always get it, and with reduced motion it is simply shown.
 */
export function AnimatedNumber({ value, className, delay = 0 }: { value: number; className?: string; delay?: number }) {
  const ref = useRef<HTMLSpanElement>(null);
  const shown = useRef<number | null>(null); // what the visible text currently says
  const inView = useInView(ref, { once: true, margin: "0px 0px -8% 0px" });
  const reduce = useReducedMotion();
  const target = Math.round(value);

  // before the first paint after hydration: start from zero, unless motion is reduced
  useLayoutEffect(() => {
    if (shown.current !== null || !ref.current) return;
    shown.current = reduce ? target : 0;
    ref.current.textContent = String(shown.current);
  }, [reduce, target]);

  useEffect(() => {
    const node = ref.current;
    if (!node || shown.current === null || !inView) return;
    if (reduce) {
      node.textContent = String(target);
      shown.current = target;
      return;
    }
    const from = shown.current;
    const controls = animate(from, target, {
      duration: from === 0 ? 1.1 : 0.55,
      delay: from === 0 ? delay : 0,
      ease: [0.22, 1, 0.36, 1],
      onUpdate: (v) => {
        const n = Math.round(v);
        node.textContent = String(n);
        shown.current = n;
      },
    });
    return () => controls.stop();
  }, [target, inView, reduce, delay]);

  return (
    <span className={cn("tabular-nums", className)}>
      <span ref={ref} aria-hidden="true">
        {target}
      </span>
      <span className="sr-only">{target}</span>
    </span>
  );
}
