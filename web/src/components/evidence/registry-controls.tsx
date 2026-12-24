"use client";

import { ChevronLeft, ChevronRight, CornerDownLeft, Search, TriangleAlert, X } from "lucide-react";
import { useRouter } from "next/navigation";
import { type FormEvent, type ReactNode, useId, useState, useTransition } from "react";

import { cn } from "@/lib/cn";
import {
  EMPTY_EVIDENCE_SEARCH,
  EVIDENCE_KINDS,
  type EvidenceKindName,
  type EvidenceSearch,
  evidenceHref,
  isEvidenceIdForm,
  isEvidenceSearchFiltered,
  KIND_PLURAL,
  registryHref,
} from "@/lib/evidence";

/**
 * The registry's controls. The search lives in the URL; every change asks the server for the new
 * page, which reads it from GET /evidence. Nothing is filtered in the browser.
 */

export interface MissionOption {
  id: string;
  name: string;
}

export interface PageMeta {
  page: number;
  totalPages: number;
}

export function RegistryWorkbench({
  search,
  ignored,
  missions,
  pages,
  children,
}: {
  search: EvidenceSearch;
  ignored: string[];
  missions: MissionOption[];
  /** The page position of the current answer, or null when the API read failed. */
  pages: PageMeta | null;
  /** The results, rendered on the server. */
  children: ReactNode;
}) {
  const router = useRouter();
  const [pending, startTransition] = useTransition();
  const go = (next: EvidenceSearch) => startTransition(() => router.replace(registryHref(next), { scroll: false }));
  const goPage = (page: number) => {
    startTransition(() => router.push(registryHref({ ...search, page }), { scroll: false }));
    document.getElementById("evidence-results")?.scrollIntoView?.({ block: "start", behavior: "instant" });
  };

  return (
    <div>
      <FilterBar key={JSON.stringify(search)} search={search} missions={missions} onSearch={go} />
      {ignored.length ? (
        <p role="status" className="mb-6 flex gap-2 text-sm text-attention">
          <TriangleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
          Part of the address was not used: {ignored.join("; ")}.
        </p>
      ) : null}
      <div
        id="evidence-results"
        aria-busy={pending}
        className={cn("scroll-mt-24 transition-opacity duration-200", pending && "opacity-60")}
      >
        {children}
        {pages && pages.totalPages > 1 ? (
          <nav className="mt-5 flex items-center justify-between gap-4" aria-label="Registry pages">
            <button
              type="button"
              className="btn btn-secondary !h-9 text-xs"
              disabled={pages.page <= 1 || pending}
              onClick={() => goPage(pages.page - 1)}
            >
              <ChevronLeft aria-hidden="true" className="size-4" /> Newer
            </button>
            <span className="font-mono text-xs text-ink-3">
              page {pages.page} / {pages.totalPages}
            </span>
            <button
              type="button"
              className="btn btn-secondary !h-9 text-xs"
              disabled={pages.page >= pages.totalPages || pending}
              onClick={() => goPage(pages.page + 1)}
            >
              Older <ChevronRight aria-hidden="true" className="size-4" />
            </button>
          </nav>
        ) : null}
      </div>
    </div>
  );
}

function FilterBar({
  search,
  missions,
  onSearch,
}: {
  search: EvidenceSearch;
  missions: MissionOption[];
  onSearch: (s: EvidenceSearch) => void;
}) {
  const [draft, setDraft] = useState<EvidenceSearch>(search);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    onSearch({ ...draft, q: draft.q.trim(), location: draft.location.trim(), page: 1 });
  };
  const toggleKind = (kind: EvidenceKindName | null) => {
    const kinds =
      kind === null ? [] : draft.kinds.includes(kind) ? draft.kinds.filter((k) => k !== kind) : [...draft.kinds, kind];
    kinds.sort((a, b) => EVIDENCE_KINDS.indexOf(a) - EVIDENCE_KINDS.indexOf(b));
    const next = { ...draft, q: draft.q.trim(), location: draft.location.trim(), kinds, page: 1 };
    setDraft(next);
    onSearch(next);
  };
  const missionKnown = !draft.mission || missions.some((m) => m.id === draft.mission);

  return (
    <form role="search" aria-label="Search the evidence registry" onSubmit={submit} className="mb-8">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <label className="flex flex-col gap-1 sm:col-span-2">
          <span className="label">Evidence ID or summary text</span>
          <span className="relative">
            <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-ink-3" aria-hidden="true" />
            <input
              type="search"
              name="q"
              value={draft.q}
              maxLength={200}
              onChange={(e) => setDraft({ ...draft, q: e.target.value })}
              placeholder="e.g. smoke, F005461, Rule 3"
              className="field w-full pl-9"
            />
          </span>
        </label>
        <label className="flex flex-col gap-1">
          <span className="label">Mission</span>
          <select className="field w-full min-w-0" value={draft.mission} onChange={(e) => setDraft({ ...draft, mission: e.target.value })}>
            <option value="">Every mission</option>
            {missions.map((m) => (
              <option key={m.id} value={m.id}>
                {m.id} · {m.name}
              </option>
            ))}
            {!missionKnown ? <option value={draft.mission}>{draft.mission}</option> : null}
          </select>
        </label>
        <label className="flex flex-col gap-1">
          <span className="label">Place (exact)</span>
          <input
            type="text"
            name="place"
            value={draft.location}
            maxLength={64}
            onChange={(e) => setDraft({ ...draft, location: e.target.value })}
            placeholder="Zone C"
            className="field w-full"
          />
        </label>
        <label className="flex flex-col gap-1">
          <span className="label">From (site time)</span>
          <input
            type="datetime-local"
            step={1}
            value={draft.from}
            onChange={(e) => setDraft({ ...draft, from: e.target.value })}
            className="field w-full font-mono text-xs"
          />
        </label>
        <label className="flex flex-col gap-1">
          <span className="label">To (site time)</span>
          <input
            type="datetime-local"
            step={1}
            value={draft.to}
            onChange={(e) => setDraft({ ...draft, to: e.target.value })}
            className="field w-full font-mono text-xs"
          />
        </label>
        <div className="flex items-end gap-2 sm:col-span-2">
          <button type="submit" className="btn btn-primary">
            Search
          </button>
          {isEvidenceSearchFiltered(search) ? (
            <button
              type="button"
              onClick={() => onSearch(EMPTY_EVIDENCE_SEARCH)}
              className="inline-flex h-10 items-center gap-1.5 rounded-[var(--radius-control)] px-3 text-sm text-accent-ink hover:text-accent-hover"
            >
              <X className="size-4" aria-hidden="true" /> Clear
            </button>
          ) : null}
        </div>
      </div>
      <div role="group" aria-label="Kind" className="mt-4 flex flex-wrap items-center gap-2">
        <span className="label mr-1">Kind</span>
        <button type="button" className="chip !h-9" aria-pressed={draft.kinds.length === 0} onClick={() => toggleKind(null)}>
          All kinds
        </button>
        {EVIDENCE_KINDS.map((kind) => (
          <button
            key={kind}
            type="button"
            className="chip !h-9"
            aria-pressed={draft.kinds.includes(kind)}
            onClick={() => toggleKind(kind)}
          >
            {KIND_PLURAL[kind]}
          </button>
        ))}
      </div>
    </form>
  );
}

/** Opens any evidence ID in the examination view. A malformed ID is answered here and never sent. */
export function EvidenceLookup({ className }: { className?: string }) {
  const router = useRouter();
  const [value, setValue] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const [pending, startTransition] = useTransition();
  const hint = useId();
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const id = value.trim();
    if (!id) {
      setProblem("Type an evidence ID, for example AEGIS-SYN-010-F005461.");
      return;
    }
    if (!isEvidenceIdForm(id)) {
      setProblem("That is not an evidence ID: IDs use letters, digits, “-”, “_” and “.”, at most 120 characters. Nothing was sent.");
      return;
    }
    setProblem(null);
    startTransition(() => router.push(evidenceHref(id)));
  };
  return (
    <form onSubmit={submit} aria-label="Examine an evidence ID" className={cn("min-w-0", className)}>
      <label htmlFor={`${hint}-id`} className="label">
        Examine an evidence ID
      </label>
      <div className="mt-1 flex gap-2">
        <input
          id={`${hint}-id`}
          type="text"
          inputMode="text"
          autoComplete="off"
          spellCheck={false}
          value={value}
          maxLength={160}
          aria-describedby={`${hint}-problem`}
          aria-invalid={problem ? true : undefined}
          onChange={(e) => {
            setValue(e.target.value);
            if (problem) setProblem(null);
          }}
          placeholder="AEGIS-SYN-010-F005461-H01"
          className="field w-full min-w-0 font-mono text-xs"
        />
        <button type="submit" className="btn btn-secondary shrink-0" disabled={pending}>
          Examine <CornerDownLeft aria-hidden="true" className="size-3.5 opacity-60" />
        </button>
      </div>
      <p id={`${hint}-problem`} aria-live="polite" className={cn("mt-2 text-xs", problem ? "text-attention" : "sr-only")}>
        {problem ?? ""}
      </p>
    </form>
  );
}
