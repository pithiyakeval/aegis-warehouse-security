"use client";

import { MotionConfig } from "motion/react";
import type { ReactNode } from "react";

/** Section entrances follow the operator's reduced-motion setting: fades stay, movement goes. */
export function MotionScope({ children }: { children: ReactNode }) {
  return <MotionConfig reducedMotion="user">{children}</MotionConfig>;
}
