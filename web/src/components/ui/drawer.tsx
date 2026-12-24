"use client";

import * as Dialog from "@radix-ui/react-dialog";
import { X } from "lucide-react";
import { type ReactNode, useRef } from "react";

/**
 * A contextual inspector that slides in from the right (Radix dialog: focus is trapped, Escape closes).
 * It is opened from code rather than a Radix trigger, so it returns focus itself to the control that
 * had it when it opened (Radix would otherwise drop focus to the page).
 */
export function Drawer({
  open,
  onOpenChange,
  eyebrow,
  title,
  description,
  children,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  eyebrow: string;
  title: ReactNode;
  description?: ReactNode;
  children: ReactNode;
}) {
  const opener = useRef<HTMLElement | null>(null);
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="drawer-overlay fixed inset-0 z-40 bg-obsidian/60 backdrop-blur-[2px]" />
        <Dialog.Content
          onOpenAutoFocus={() => {
            // runs before focus moves into the drawer: the active element is still the opener
            opener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
          }}
          onCloseAutoFocus={(event) => {
            const target = opener.current;
            opener.current = null;
            if (target?.isConnected) {
              event.preventDefault();
              target.focus();
            }
          }}
          className="drawer fixed inset-y-0 right-0 z-50 flex w-full max-w-[40rem] flex-col border-l border-line bg-surface-1/95 shadow-[var(--shadow-drawer)] backdrop-blur-xl focus-visible:outline-none"
        >
          <div className="flex items-start justify-between gap-6 border-b border-line px-8 pt-7 pb-6">
            <div className="min-w-0">
              <p className="eyebrow">{eyebrow}</p>
              <Dialog.Title className="mt-2 text-xl font-semibold text-ink">{title}</Dialog.Title>
              {description ? (
                <Dialog.Description className="mt-1 text-sm text-ink-2">{description}</Dialog.Description>
              ) : (
                <Dialog.Description className="sr-only">Evidence details</Dialog.Description>
              )}
            </div>
            <Dialog.Close
              className="rounded-[var(--radius-control)] p-1.5 text-ink-3 transition-colors hover:bg-surface-3 hover:text-ink"
              aria-label="Close inspector"
            >
              <X className="size-5" aria-hidden="true" />
            </Dialog.Close>
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto px-8 py-7">{children}</div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
