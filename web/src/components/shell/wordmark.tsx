/**
 * The AEGIS mark: an original hexagonal frame around an open "A" with a bronze crossbar (the same
 * mark as the Streamlit shell). `rail` is the large lock-up at the head of the navigation rail.
 */
export function Wordmark({ compact = false, size = "default" }: { compact?: boolean; size?: "default" | "rail" }) {
  const rail = size === "rail";
  const mark = rail ? 36 : 28;
  return (
    <span className={rail ? "flex items-center gap-3.5" : "flex items-center gap-3"} role="img" aria-label="AEGIS">
      <svg width={mark} height={mark} viewBox="0 0 26 26" aria-hidden="true" focusable="false" className="shrink-0">
        <path d="M13 1.8 23.2 7.4v11.2L13 24.2 2.8 18.6V7.4Z" fill="none" stroke="#EDE6D8" strokeWidth="1.25" />
        <path d="M8 17.2 13 7.6l5 9.6" fill="none" stroke="#EDE6D8" strokeWidth="1.25" strokeLinejoin="round" />
        <path d="M10.1 13.6h5.8" stroke="#B0925F" strokeWidth="1.35" />
      </svg>
      {compact ? null : (
        <span className="leading-none" aria-hidden="true">
          <span
            className={
              rail
                ? "block text-[1.1875rem] font-semibold tracking-[0.34em] text-ink"
                : "block text-[0.9375rem] font-semibold tracking-[0.32em] text-ink"
            }
          >
            AEGIS
          </span>
          <span className={rail ? "mt-2 block text-xs whitespace-nowrap text-ink-3" : "mt-1 block text-[0.6875rem] whitespace-nowrap text-ink-3"}>
            Intelligence workstation
          </span>
        </span>
      )}
    </span>
  );
}
