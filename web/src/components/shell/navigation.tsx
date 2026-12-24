"use client";

import * as Dialog from "@radix-ui/react-dialog";
import {
  BrainCircuit,
  FlaskConical,
  Gauge,
  type LucideIcon,
  Menu,
  Microscope,
  Plane,
  Radar,
  Server,
  ShieldAlert,
  X,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Suspense, useState } from "react";

import { Wordmark } from "@/components/shell/wordmark";
import { cn } from "@/lib/cn";
import { AVAILABILITY_LABEL, type IconName, WORKFLOW_GROUPS, workflowForPath } from "@/lib/navigation";

const ICONS: Record<IconName, LucideIcon> = {
  radar: Radar,
  shield: ShieldAlert,
  plane: Plane,
  microscope: Microscope,
  brain: BrainCircuit,
  gauge: Gauge,
  server: Server,
  flask: FlaskConical,
};

interface NavListProps {
  onNavigate?: () => void;
}

/**
 * The current path is request data. On dynamic routes the static shell carries the list with no
 * selection, and the URL-aware list streams in over it: the rail never waits on the page.
 */
function NavList(props: NavListProps) {
  return (
    <Suspense fallback={<NavItems {...props} currentSlug={null} />}>
      <CurrentNavItems {...props} />
    </Suspense>
  );
}

function CurrentNavItems(props: NavListProps) {
  const pathname = usePathname();
  return <NavItems {...props} currentSlug={workflowForPath(pathname)?.slug ?? null} />;
}

function NavItems({ onNavigate, currentSlug }: NavListProps & { currentSlug: string | null }) {
  return (
    <nav aria-label="Workspaces" className="flex flex-col gap-8">
      {WORKFLOW_GROUPS.map((group) => (
        <div key={group.label}>
          <p className="eyebrow px-3 pb-3">{group.label}</p>
          <ul className="flex flex-col gap-1">
            {group.items.map((item) => {
              const Icon = ICONS[item.icon];
              const active = currentSlug === item.slug;
              const tag = AVAILABILITY_LABEL[item.availability];
              return (
                <li key={item.slug}>
                  <Link
                    href={item.href}
                    onClick={onNavigate}
                    aria-current={active ? "page" : undefined}
                    title={item.summary}
                    className={cn(
                      "group relative flex h-10 items-center gap-3 rounded-[var(--radius-control)] px-3 text-sm transition-colors duration-150",
                      active
                        ? "bg-surface-2 text-ink shadow-[inset_0_0_0_1px_var(--color-line)]"
                        : "text-ink-2 hover:bg-white/[0.035] hover:text-ink",
                    )}
                  >
                    <span
                      aria-hidden="true"
                      className={cn(
                        "absolute inset-y-2.5 left-0 w-[2px] rounded-full bg-accent transition-opacity duration-200",
                        active ? "opacity-100" : "opacity-0",
                      )}
                    />
                    <Icon
                      aria-hidden="true"
                      strokeWidth={1.6}
                      className={cn("size-[1.0625rem] shrink-0", active ? "text-accent-ink" : "text-ink-3 group-hover:text-ink-2")}
                    />
                    <span className={cn("min-w-0 flex-1 truncate", active && "font-medium")}>{item.label}</span>
                    {tag ? (
                      <span className="shrink-0 text-[0.6875rem] text-ink-4">{tag}</span>
                    ) : null}
                  </Link>
                </li>
              );
            })}
          </ul>
        </div>
      ))}
    </nav>
  );
}

const RAIL_FOOTNOTE =
  "Stored and simulated records only. No drone, camera or video stream is connected to this build.";

/** Persistent rail on wide screens; a sheet behind a menu button on narrow ones. */
export function Navigation() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <aside
        style={{ viewTransitionName: "aegis-rail" }}
        className="sticky top-0 hidden h-dvh w-[18rem] shrink-0 flex-col border-r border-line/80 bg-canvas px-4 pt-7 pb-6 lg:flex"
      >
        <div className="mb-7 border-b border-line px-3 pb-7">
          <Link href="/incidents" className="block w-fit rounded-[var(--radius-control)]">
            <Wordmark size="rail" />
          </Link>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto pr-1">
          <NavList />
        </div>
        <p className="mt-6 border-t border-line px-3 pt-5 text-[0.6875rem] leading-relaxed text-ink-4">{RAIL_FOOTNOTE}</p>
      </aside>

      <div className="sticky top-0 z-30 flex h-(--shell-top) items-center justify-between border-b border-line/80 bg-obsidian/85 px-4 backdrop-blur-xl sm:px-5 lg:hidden">
        <Link href="/incidents" className="rounded-[var(--radius-control)]">
          <Wordmark />
        </Link>
        <Dialog.Root open={open} onOpenChange={setOpen}>
          <Dialog.Trigger
            className="rounded-[var(--radius-control)] border border-line px-2.5 py-2 text-ink-2 hover:text-ink"
            aria-label="Open navigation"
          >
            <Menu className="size-5" aria-hidden="true" />
          </Dialog.Trigger>
          <Dialog.Portal>
            <Dialog.Overlay className="drawer-overlay fixed inset-0 z-40 bg-obsidian/70 backdrop-blur-[2px]" />
            <Dialog.Content className="fixed inset-y-0 left-0 z-50 flex w-[19rem] max-w-[85vw] flex-col border-r glass !rounded-none border-y-0 border-l-0 px-4 pt-6 pb-6 focus-visible:outline-none">
              <div className="mb-8 flex items-center justify-between px-3">
                <Dialog.Title className="sr-only">Navigation</Dialog.Title>
                <Dialog.Description className="sr-only">AEGIS workspaces</Dialog.Description>
                <Wordmark />
                <Dialog.Close className="rounded-[var(--radius-control)] p-1.5 text-ink-3 hover:text-ink" aria-label="Close navigation">
                  <X className="size-5" aria-hidden="true" />
                </Dialog.Close>
              </div>
              <div className="min-h-0 flex-1 overflow-y-auto">
                <NavList onNavigate={() => setOpen(false)} />
              </div>
              <p className="mt-6 px-3 text-[0.6875rem] leading-relaxed text-ink-4">{RAIL_FOOTNOTE}</p>
            </Dialog.Content>
          </Dialog.Portal>
        </Dialog.Root>
      </div>
    </>
  );
}
