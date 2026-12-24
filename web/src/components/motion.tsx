import { type ReactNode, ViewTransition } from "react";

/**
 * Restrained motion, through React's <ViewTransition> (CSS in globals.css; reduced motion removes it).
 *
 * - `Workspace` wraps a page: links tagged `nav-forward` / `nav-back` slide the content a short
 *   distance in that direction; other navigations do not animate. The rail and status strip stay put.
 * - `Reveal` hands a Suspense skeleton over to the loaded content: the skeleton fades out, the
 *   content fades in and rises 8px.
 */
export function Workspace({ children }: { children: ReactNode }) {
  return (
    <ViewTransition
      enter={{ "nav-forward": "nav-forward", "nav-back": "nav-back", default: "none" }}
      exit={{ "nav-forward": "nav-forward", "nav-back": "nav-back", default: "none" }}
      default="none"
    >
      <div>{children}</div>
    </ViewTransition>
  );
}

export function RevealFallback({ children }: { children: ReactNode }) {
  return (
    <ViewTransition exit="reveal-out" default="none">
      <div>{children}</div>
    </ViewTransition>
  );
}

export function Reveal({ children }: { children: ReactNode }) {
  return (
    <ViewTransition enter="reveal-in" default="none">
      <div>{children}</div>
    </ViewTransition>
  );
}
