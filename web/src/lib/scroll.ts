/** Fired on window whenever the page is taken to a section, so section navigation can follow it. */
export const SECTION_EVENT = "aegis:section";

/**
 * Bring a section to the top of the view: smoothly, unless the reader asked for reduced motion.
 * The section's own scroll-margin keeps it clear of anything pinned above it. The target is taken
 * from the section's layout position, not its painted box: a section that has not yet faded in is
 * still shifted by its entrance offset, and aiming at that would land it short.
 */
export function scrollToSection(id: string) {
  const el = document.getElementById(id);
  if (!el) return;
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const style = getComputedStyle(el);
  const shift = style.transform && style.transform !== "none" ? new DOMMatrixReadOnly(style.transform).m42 : 0;
  const margin = Number.parseFloat(style.scrollMarginTop) || 0;
  const top = el.getBoundingClientRect().top - shift + window.scrollY - margin;
  window.dispatchEvent(new CustomEvent<string>(SECTION_EVENT, { detail: id }));
  window.scrollTo({ top: Math.max(0, top), behavior: reduce ? "auto" : "smooth" });
}
