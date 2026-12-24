"use client";

import { ChevronRight, RotateCw } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState, useTransition } from "react";

import { Drawer } from "@/components/ui/drawer";
import { StateDot } from "@/components/ui/marks";
import { cn } from "@/lib/cn";
import { type CheckView, checkTone, formatDuration, OUTCOME_LABEL } from "@/lib/system";
import { formatUtc } from "@/lib/time";

/** Asks the server to run every check again. Nothing is polled in the background. */
export function RunChecks() {
  const router = useRouter();
  const [pending, startTransition] = useTransition();
  return (
    <button
      type="button"
      className="btn btn-secondary"
      disabled={pending}
      aria-busy={pending}
      onClick={() => startTransition(() => router.refresh())}
    >
      <RotateCw aria-hidden="true" className={cn("size-4", pending && "animate-spin motion-reduce:animate-none")} />
      {pending ? "Checking…" : "Run checks again"}
    </button>
  );
}

/** Every check of this visit, each opening an inspector with what was observed. */
export function CheckLedger({ checks }: { checks: CheckView[] }) {
  const [open, setOpen] = useState<string | null>(null);
  const inspected = checks.find((c) => c.key === open) ?? null;
  return (
    <>
      <div className="panel overflow-hidden">
        <table className="w-full table-fixed border-collapse text-left text-sm">
          <caption className="sr-only">Checks run on this visit</caption>
          <thead className="max-md:hidden">
            <tr className="border-b border-line text-[0.6875rem] tracking-[0.12em] text-ink-3 uppercase">
              <th scope="col" className="px-5 py-3.5 font-medium">
                Check
              </th>
              <th scope="col" className="w-[9rem] px-5 py-3.5 font-medium">
                Outcome
              </th>
              <th scope="col" className="w-[6.5rem] px-5 py-3.5 text-right font-medium">
                Time
              </th>
              <th scope="col" className="hidden w-[18rem] px-5 py-3.5 font-medium xl:table-cell">
                Request ID
              </th>
              <th scope="col" className="w-12 px-3 py-3.5">
                <span className="sr-only">Inspect</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {checks.map((c) => (
              <tr
                key={c.key}
                className="border-b border-line/70 transition-colors duration-150 last:border-0 hover:bg-white/[0.025] max-md:grid max-md:grid-cols-[minmax(0,1fr)_auto] max-md:gap-x-4 max-md:px-4 max-md:py-3.5"
              >
                <td className="px-5 py-4 align-top max-md:p-0">
                  <button
                    type="button"
                    onClick={() => setOpen(c.key)}
                    className="text-left font-medium text-ink transition-colors hover:text-accent-ink"
                    aria-label={`Inspect the ${c.label.toLowerCase()} check`}
                  >
                    {c.label}
                  </button>
                  <div className="mt-1 font-mono text-[0.6875rem] [overflow-wrap:anywhere] text-ink-3">
                    GET /api/v1{c.path} · {c.credential === "none" ? "no key" : c.credential}
                  </div>
                </td>
                <td className="px-5 py-4 align-top max-md:col-start-1 max-md:mt-2 max-md:p-0">
                  <span className="flex items-center gap-2 text-xs text-ink-2">
                    <StateDot tone={checkTone(c)} />
                    {OUTCOME_LABEL[c.outcome]}
                    {c.status !== null ? <span className="font-mono text-ink-3">{c.status}</span> : null}
                  </span>
                  {c.code ? <span className="mt-1 block font-mono text-[0.6875rem] text-ink-3">{c.code}</span> : null}
                </td>
                <td className="px-5 py-4 text-right align-top font-mono text-xs text-ink-2 tabular-nums max-md:col-start-2 max-md:row-start-1 max-md:p-0">
                  {formatDuration(c.durationMs)}
                </td>
                <td className="hidden px-5 py-4 align-top font-mono text-[0.6875rem] [overflow-wrap:anywhere] text-ink-3 xl:table-cell">
                  {c.requestId ?? "—"}
                </td>
                <td className="px-3 py-4 align-top max-md:hidden">
                  <button
                    type="button"
                    onClick={() => setOpen(c.key)}
                    className="rounded-[var(--radius-control)] p-1 text-ink-4 transition-colors hover:bg-surface-3 hover:text-ink"
                    aria-label={`Open the ${c.label.toLowerCase()} inspector`}
                  >
                    <ChevronRight aria-hidden="true" className="size-4" />
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <Drawer
        open={inspected !== null}
        onOpenChange={(next) => (next ? null : setOpen(null))}
        eyebrow="Check inspector"
        title={inspected?.label ?? ""}
        description={inspected ? `GET /api/v1${inspected.path}` : undefined}
      >
        {inspected ? <CheckDetail check={inspected} /> : null}
      </Drawer>
    </>
  );
}

function CheckDetail({ check: c }: { check: CheckView }) {
  const rows: [string, string][] = [
    ["Outcome", OUTCOME_LABEL[c.outcome]],
    ["HTTP status", c.status === null ? "no answer" : String(c.status)],
    ["Measured time", `${formatDuration(c.durationMs)} (from this frontend server, network included)`],
    ["Request ID", c.requestId ?? "none returned"],
    [
      "Credential sent",
      c.credential === "none"
        ? "none (public endpoint)"
        : c.credential === "operator key"
          ? "this frontend's operator key, held for the AI analyst only (never shown)"
          : "this frontend's read key (never shown)",
    ],
    ["Checked at", formatUtc(c.checkedAt)],
  ];
  if (c.code) rows.push(["Error code", c.code]);
  if (c.retryAfterSeconds) rows.push(["Retry after", `${c.retryAfterSeconds} s`]);
  const headers = Object.entries(c.headers);
  return (
    <div className="flex flex-col gap-8">
      {c.skippedBecause ? (
        <p className="rounded-[var(--radius-panel)] border border-dashed border-line-strong px-4 py-3 text-sm text-ink-2">{c.skippedBecause}</p>
      ) : null}
      {c.message ? (
        <div>
          <p className="label mb-2">The API&apos;s message</p>
          <p className="verbatim text-sm">{c.message}</p>
        </div>
      ) : null}
      {c.contractProblem ? <p className="text-sm text-attention">{c.contractProblem}</p> : null}
      <dl className="grid grid-cols-[minmax(7.5rem,max-content)_minmax(0,1fr)] gap-x-6 gap-y-3 text-sm">
        {rows.map(([label, value]) => (
          <div key={label} className="contents">
            <dt className="label pt-0.5">{label}</dt>
            <dd className={cn("min-w-0 [overflow-wrap:anywhere] text-ink", /ID|status|code/.test(label) && "font-mono text-xs")}>{value}</dd>
          </div>
        ))}
      </dl>
      <div>
        <p className="label mb-3">Security and cache headers seen</p>
        {headers.length ? (
          <dl className="space-y-2.5 font-mono text-[0.6875rem]">
            {headers.map(([name, value]) => (
              <div key={name}>
                <dt className="text-ink-3">{name}</dt>
                <dd className="mt-0.5 [overflow-wrap:anywhere] text-ink-2">{value}</dd>
              </div>
            ))}
          </dl>
        ) : (
          <p className="text-sm text-ink-3">
            {c.status === null
              ? "No answer, so no headers."
              : c.credential === "operator key"
                ? "Not recorded for this check: it goes through the AI analyst's own client."
                : "None of the expected headers were present."}
          </p>
        )}
      </div>
      <p className="text-xs leading-relaxed text-ink-4">
        Only headers that carry policy are shown. The request&apos;s own headers, the API address and the key are never shown.
      </p>
    </div>
  );
}
