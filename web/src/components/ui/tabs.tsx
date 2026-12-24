"use client";

import * as RadixTabs from "@radix-ui/react-tabs";
import { type ReactNode, useState, useSyncExternalStore } from "react";

import { cn } from "@/lib/cn";

export interface TabItem {
  value: string;
  label: string;
  count?: number;
  content: ReactNode;
}

function subscribeToHash(onChange: () => void) {
  window.addEventListener("hashchange", onChange);
  return () => window.removeEventListener("hashchange", onChange);
}

/**
 * Workspace tabs (Radix: arrow keys move between tabs, Home/End jump). The selected tab is kept in the
 * URL hash so a dossier section can be linked to and survives a reload.
 */
export function Tabs({ items, label, defaultValue }: { items: TabItem[]; label: string; defaultValue?: string }) {
  const hash = useSyncExternalStore(
    subscribeToHash,
    () => window.location.hash.slice(1),
    () => "",
  );
  const [chosen, setChosen] = useState<string | null>(null);
  const fromHash = items.some((item) => item.value === hash) ? hash : null;
  const value = chosen ?? fromHash ?? defaultValue ?? items[0]?.value;
  return (
    <RadixTabs.Root
      value={value}
      onValueChange={(next) => {
        setChosen(next);
        window.history.replaceState(window.history.state, "", `#${next}`);
      }}
      className="min-w-0"
    >
      <RadixTabs.List
        aria-label={label}
        className="edge-fade -mx-1 flex gap-0.5 overflow-x-auto border-b border-line px-1 [scrollbar-width:none]"
      >
        {items.map((item) => (
          <RadixTabs.Trigger
            key={item.value}
            value={item.value}
            className={cn(
              "group relative shrink-0 cursor-pointer px-2.5 pt-2 pb-3 text-sm text-ink-3 transition-colors duration-150",
              "hover:text-ink data-[state=active]:text-ink",
              "after:absolute after:inset-x-2.5 after:-bottom-px after:h-px after:origin-left after:scale-x-0 after:bg-accent",
              "after:transition-transform after:duration-300 after:ease-[var(--ease-out-quint)] data-[state=active]:after:scale-x-100",
            )}
          >
            {item.label}
            {item.count !== undefined ? (
              <span className="ml-1.5 font-mono text-[0.6875rem] text-ink-4 group-data-[state=active]:text-ink-3">
                {item.count}
              </span>
            ) : null}
          </RadixTabs.Trigger>
        ))}
      </RadixTabs.List>
      {items.map((item) => (
        <RadixTabs.Content key={item.value} value={item.value} className="pt-8 focus-visible:outline-none">
          {item.content}
        </RadixTabs.Content>
      ))}
    </RadixTabs.Root>
  );
}
