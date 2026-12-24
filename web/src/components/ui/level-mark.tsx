import type { CSSProperties } from "react";

import { LEVEL_HEX, NORMAL_HEX } from "@/components/ui/severity";
import type { Level } from "@/lib/vocabulary";

/**
 * A plotted severity mark that differs by shape as well as colour, matching LEVEL_GLYPH:
 * CRITICAL ◆ diamond, HIGH ▲ triangle, MEDIUM ● disc, LOW ○ ring, no alert · small dot.
 * Colour-blind readers and print still tell the levels apart.
 */
export function LevelMark({
  level,
  size = 12,
  dim = false,
  glow = false,
  className,
  style,
}: {
  level: Level | null;
  size?: number;
  dim?: boolean;
  glow?: boolean;
  className?: string;
  style?: CSSProperties;
}) {
  const hex = level ? LEVEL_HEX[level] : NORMAL_HEX;
  const ring = "#141413"; // the surface: a 2px ring keeps overlapping marks apart
  return (
    <svg
      viewBox="0 0 12 12"
      width={level ? size : Math.round(size * 0.6)}
      height={level ? size : Math.round(size * 0.6)}
      aria-hidden="true"
      className={className}
      style={{
        overflow: "visible",
        opacity: dim ? 0.18 : 1,
        filter: level && glow && !dim ? `drop-shadow(0 0 5px ${hex}aa)` : undefined,
        ...style,
      }}
    >
      {level === "CRITICAL" ? (
        <path d="M6 0.2 11.8 6 6 11.8 0.2 6Z" fill={hex} stroke={ring} strokeWidth="1" />
      ) : level === "HIGH" ? (
        <path d="M6 0.6 11.6 10.9H0.4Z" fill={hex} stroke={ring} strokeWidth="1" strokeLinejoin="round" />
      ) : level === "MEDIUM" ? (
        <circle cx="6" cy="6" r="5.4" fill={hex} stroke={ring} strokeWidth="1" />
      ) : level === "LOW" ? (
        <circle cx="6" cy="6" r="4.6" fill={ring} stroke={hex} strokeWidth="2.2" />
      ) : (
        <circle cx="6" cy="6" r="5" fill={hex} />
      )}
    </svg>
  );
}
