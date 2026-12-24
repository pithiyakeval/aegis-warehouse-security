"use client";

import { ArrowUpRight, CircleAlert, Copy, RotateCcw, ScanSearch } from "lucide-react";
import { type ReactNode, useEffect, useState } from "react";

import type { AnalystFailureView } from "@/app/analyst/actions";
import { Drawer } from "@/components/ui/drawer";
import { ProvenanceTag, SeverityMarker } from "@/components/ui/marks";
import {
  CONFIDENCE_LABEL,
  type EvidenceFact,
  formatElapsed,
  formatMs,
  ORIGIN_LABEL,
  percent,
  RECOMMENDATIONS_SCOPE,
  recordHref,
  type Severity,
  SEVERITY_BASIS,
  splitCitations,
  STATUS_LABEL,
  modelLine,
} from "@/lib/analyst";
import { cn } from "@/lib/cn";
import { formatSiteTime } from "@/lib/time";
import { LEVELS, type Level } from "@/lib/vocabulary";
import type { AgentResponse } from "@/server/api/schemas";

// ------------------------------------------------------------------ marks

export function AnalystSeverity({ severity }: { severity: Severity }) {
  if ((LEVELS as readonly string[]).includes(severity)) return <SeverityMarker level={severity as Level} />;
  return (
    <span className="inline-flex items-center gap-1.5 text-[0.6875rem] font-semibold tracking-[0.08em] text-ink-3 uppercase">
      <span aria-hidden="true">·</span>
      {severity}
    </span>
  );
}

const CONFIDENCE_TONE = { NONE: "text-ink-3", LOW: "text-attention", MODERATE: "text-ink-2", HIGH: "text-ink" } as const;

export function ConfidenceMark({ response }: { response: AgentResponse }) {
  return (
    <span className="inline-flex items-baseline gap-2" title={response.confidence_basis.join(" ") || undefined}>
      <span className={cn("text-sm font-medium", CONFIDENCE_TONE[response.confidence_label])}>
        {CONFIDENCE_LABEL[response.confidence_label]}
      </span>
      <span className="font-mono text-xs text-ink-3">{percent(response.confidence)}</span>
    </span>
  );
}

/** Text with each verified evidence ID turned into a button that opens its stored record. */
export function CitationText({
  text,
  known,
  onOpen,
  className,
}: {
  text: string;
  known: ReadonlySet<string>;
  onOpen: (id: string) => void;
  className?: string;
}) {
  return (
    <p className={cn("whitespace-pre-line", className)}>
      {splitCitations(text, known).map((part, i) =>
        "id" in part ? (
          <button
            key={`${part.id}-${i}`}
            type="button"
            onClick={() => onOpen(part.id)}
            className="mx-0.5 inline rounded-[4px] border border-accent/30 bg-accent-wash px-1 py-px align-baseline font-mono text-[0.75em] text-accent-ink transition-colors hover:border-accent/60 hover:text-ink"
            aria-label={`Open cited evidence ${part.id}`}
          >
            {part.id}
          </button>
        ) : (
          <span key={i}>{part.text}</span>
        ),
      )}
    </p>
  );
}

export function EvidenceChip({ fact, onOpen }: { fact: EvidenceFact; onOpen: (id: string) => void }) {
  return (
    <button
      type="button"
      onClick={() => onOpen(fact.evidence_id)}
      title={fact.summary}
      className="inline-flex max-w-full items-center gap-1.5 rounded-[4px] border border-line-strong px-1.5 py-0.5 text-left transition-colors hover:border-accent/50 hover:bg-surface-2"
      aria-label={`Open evidence ${fact.evidence_id}`}
    >
      <span className="text-[0.625rem] tracking-[0.1em] text-ink-4 uppercase">{fact.kind.replace(/_/g, " ")}</span>
      <span className="truncate font-mono text-[0.6875rem] text-ink-2">{fact.evidence_id}</span>
    </button>
  );
}

// ------------------------------------------------------------------ the stored record behind a citation

function value(v: unknown): string {
  if (v === null || v === undefined) return "not recorded";
  if (typeof v === "string") return v;
  if (typeof v === "number" || typeof v === "boolean") return String(v);
  return JSON.stringify(v);
}

export function EvidenceDrawer({
  fact,
  citedBy,
  onClose,
}: {
  fact: EvidenceFact | null;
  citedBy: string[];
  onClose: () => void;
}) {
  const details = fact ? Object.entries(fact.details) : [];
  return (
    <Drawer
      open={fact !== null}
      onOpenChange={(open) => (open ? null : onClose())}
      eyebrow="Cited evidence"
      title={<span className="font-mono text-lg [overflow-wrap:anywhere]">{fact?.evidence_id ?? ""}</span>}
      description={fact ? `${fact.kind.replace(/_/g, " ").toLowerCase()} · ${ORIGIN_LABEL[fact.origin].label.toLowerCase()}` : undefined}
    >
      {fact ? (
        <div className="flex flex-col gap-8">
          <div className="flex flex-wrap items-center gap-2">
            <span
              title={ORIGIN_LABEL[fact.origin].title}
              className="inline-flex items-center rounded-[4px] border border-line-strong px-1.5 py-px text-[0.625rem] font-semibold tracking-[0.12em] text-ink-2 uppercase"
            >
              {ORIGIN_LABEL[fact.origin].label}
            </span>
            <ProvenanceTag kind="stored" />
          </div>
          <div>
            <p className="label mb-2">As a tool retrieved it</p>
            <p className="verbatim text-sm">{fact.summary}</p>
          </div>
          <dl className="grid grid-cols-[minmax(7rem,max-content)_minmax(0,1fr)] gap-x-6 gap-y-3 text-sm">
            <dt className="label pt-0.5">Site time</dt>
            <dd className="font-mono text-xs text-ink">{fact.occurred_at ? formatSiteTime(fact.occurred_at, { year: true }) : "not recorded"}</dd>
            {details.map(([k, v]) => (
              <div key={k} className="contents">
                <dt className="label pt-0.5">{k.replace(/_/g, " ")}</dt>
                <dd className="min-w-0 font-mono text-xs [overflow-wrap:anywhere] text-ink-2">{value(v)}</dd>
              </div>
            ))}
          </dl>
          {citedBy.length ? (
            <div>
              <p className="label mb-2">Cited by</p>
              <ul className="space-y-1 text-sm text-ink-2">
                {citedBy.map((t) => (
                  <li key={t}>{t}</li>
                ))}
              </ul>
            </div>
          ) : null}
          <a
            href={recordHref(fact.evidence_id, fact.kind)}
            target="_blank"
            rel="noopener"
            className="btn btn-secondary self-start"
          >
            Open the stored record
            <ArrowUpRight aria-hidden="true" className="size-4" />
            <span className="sr-only">(opens in a new tab, so this investigation stays open)</span>
          </a>
          <p className="text-xs leading-relaxed text-ink-4">
            The record opens in a new tab so your investigation stays open.
          </p>
        </div>
      ) : null}
    </Drawer>
  );
}

// ------------------------------------------------------------------ waiting for an answer

/**
 * The wait for a real request. Nothing here is a stage of the investigation: the API returns its
 * trace with the answer, so the only live facts are the elapsed time and this frontend's wait limit.
 */
export function Processing({
  startedAt,
  waitLimitMs,
  bounds,
  onStop,
  resuming = false,
}: {
  startedAt: number;
  waitLimitMs: number | null;
  bounds: string | null;
  onStop: () => void;
  /** Writing the answer of a kept investigation: no tool runs, only the final model call. */
  resuming?: boolean;
}) {
  const [now, setNow] = useState(startedAt);
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, []);
  const elapsed = Math.max(0, now - startedAt);
  const share = waitLimitMs ? Math.min(1, elapsed / waitLimitMs) : null;
  return (
    <div
      role="status"
      aria-label={resuming ? "Answer being written" : "Investigation in progress"}
      className="analyst-processing relative overflow-hidden rounded-[var(--radius-panel)] border border-accent/25 bg-surface-1 px-6 py-6">
      <span aria-hidden="true" className="analyst-ambient pointer-events-none absolute inset-0" />
      <div className="relative flex items-start gap-5">
        <span aria-hidden="true" className="analyst-orbit relative mt-1 grid size-9 shrink-0 place-items-center">
          <span className="absolute inset-0 rounded-full border border-dashed border-accent/45" />
          <span className="size-2 rounded-full bg-accent" />
        </span>
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium text-ink">{resuming ? "Writing the answer" : "Investigating"}</p>
          <p className="mt-1 max-w-xl text-sm leading-relaxed text-ink-3">
            {resuming
              ? "The model is writing the answer from the evidence this investigation kept. No tool runs again. Citations may be rechecked."
              : "The model is choosing evidence tools and AEGIS is running them. The API returns its trace with the answer, so no step is shown until then."}
          </p>
          <div className="mt-5 flex flex-wrap items-end justify-between gap-x-8 gap-y-3">
            <p className="font-mono text-2xl text-ink tabular-nums" aria-hidden="true">
              {formatElapsed(elapsed)}
            </p>
            <p className="text-xs text-ink-4">
              {bounds}
              {waitLimitMs ? `${bounds ? " · " : ""}this desk waits up to ${formatElapsed(waitLimitMs)}` : ""}
            </p>
          </div>
          <div
            className="mt-3 h-px w-full overflow-hidden bg-line"
            role="progressbar"
            aria-label="Time waited, of this desk's limit"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={share === null ? undefined : Math.round(share * 100)}
          >
            {share === null ? (
              <span className="analyst-sweep block h-full w-1/3 bg-accent/70" />
            ) : (
              <span className="block h-full bg-accent/70 transition-[width] duration-1000 ease-linear" style={{ width: `${share * 100}%` }} />
            )}
          </div>
          <button type="button" onClick={onStop} className="mt-5 text-xs text-ink-3 underline-offset-4 transition-colors hover:text-ink hover:underline">
            Stop waiting
          </button>
        </div>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ an answer

export function AnswerCard({
  response,
  requestId,
  known,
  facts,
  onOpenEvidence,
  onInspect,
  onCopy,
  onResume,
  resuming,
  selected,
}: {
  response: AgentResponse;
  requestId: string | null;
  known: ReadonlySet<string>;
  facts: Map<string, EvidenceFact>;
  onOpenEvidence: (id: string) => void;
  onInspect: () => void;
  onCopy: () => void;
  onResume: (() => void) | null;
  resuming: boolean;
  selected: boolean;
}) {
  const complete = response.status === "COMPLETE";
  return (
    <article
      aria-label="Answer"
      className={cn(
        "rounded-[var(--radius-panel)] border bg-surface-1 transition-colors duration-200",
        selected ? "border-accent/35" : "border-line",
      )}
    >
      <header className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-line px-6 py-3.5">
        {complete ? <ProvenanceTag kind="model" /> : <AegisNoticeTag />}
        {complete ? <ConfidenceMark response={response} /> : (
          <span className="inline-flex items-center gap-1.5 text-sm font-medium text-attention">
            <CircleAlert aria-hidden="true" className="size-4" />
            {STATUS_LABEL[response.status]}
          </span>
        )}
        <span className="ml-auto font-mono text-[0.6875rem] text-ink-4">
          {modelLine(response)} · {formatMs(response.duration_ms)}
        </span>
      </header>
      <div className="flex flex-col gap-6 px-6 py-6">
        {response.notices.length ? (
          <ul className="space-y-1 text-xs text-attention">
            {response.notices.map((n) => (
              <li key={n}>{n}</li>
            ))}
          </ul>
        ) : null}
        {complete ? (
          <>
            {response.claims && <p className="label">Model interpretation. Check each claim below.</p>}
            {response.summary ? <p className="text-[1.0625rem] leading-relaxed font-medium text-ink">{response.summary}</p> : null}
            {response.answer ? (
              <CitationText text={response.answer} known={known} onOpen={onOpenEvidence} className="text-sm leading-relaxed text-ink-2" />
            ) : null}
          </>
        ) : (
          <div>
            <p className="text-[1.0625rem] font-medium text-ink">No interpretation was written</p>
            {/* The API's own explanation (AEGIS's text, not the model's). */}
            <p className="mt-2 text-sm leading-relaxed text-ink-2">{response.answer}</p>
            <p className="mt-3 text-xs text-ink-3">
              Work done before it stopped: {response.tool_trace.length} tool execution(s) over {response.rounds} round(s),{" "}
              {response.retrieved_evidence.length} stored record(s) retrieved. They are facts, listed in the inspector.
            </p>
          </div>
        )}
        {response.claims?.length ? (
          <section aria-label="Claim verification" className="space-y-3">
            <h3 className="label">Claim verification</h3>
            {response.claims.map((claim) => (
              <div key={claim.claim_id} className="min-w-0 text-sm [overflow-wrap:anywhere]">
                <strong className={claim.status === "SUPPORTED" ? "text-ink" : "text-attention"}>
                  {{ SUPPORTED: "Supported", PARTIALLY_SUPPORTED: "Partially supported", CONTRADICTED: "Contradicted", INCONCLUSIVE: "Unresolved" }[claim.status]}
                </strong>
                <p>{claim.statement}</p>
                {claim.review_required && <p className="label">Human review required</p>}
                {claim.review_decision && <p>Review decision - {claim.review_decision}</p>}
                {claim.components?.length ? (
                  <details>
                    <summary>Check individual assertions ({claim.components.length})</summary>
                    <ul>
                      {claim.components.map((part, index) => (
                        <li key={index} className="mt-2">
                          <strong>{part.status.replaceAll("_", " ")}</strong> {part.statement}
                          <p>{part.explanation} {part.evidence_ids.join(", ")}</p>
                        </li>
                      ))}
                    </ul>
                  </details>
                ) : null}
                <p className="text-xs text-ink-2">{claim.explanation}</p>
                {claim.supporting_ids.length > 0 && <p>Supporting records - {claim.supporting_ids.join(", ")}</p>}
                {claim.contradicting_ids.length > 0 && <p>Conflicting records - {claim.contradicting_ids.join(", ")}</p>}
              </div>
            ))}
          </section>
        ) : null}
        {response.budget?.stop_reasons?.length ? (
          <p className="text-sm text-attention">Execution stopped - {response.budget.stop_reasons.join(", ")}</p>
        ) : null}
        {response.findings.length ? (
          <section aria-label="Findings">
            <p className="label mb-3">Findings · interpretation, each tied to stored evidence</p>
            <ol className="divide-y divide-line/70 border-y border-line/70">
              {response.findings.map((f, i) => (
                <li key={`${f.title}-${i}`} className="grid gap-x-4 gap-y-1.5 py-3 sm:grid-cols-[6.5rem_minmax(0,1fr)]">
                  <span className="pt-0.5">
                    <AnalystSeverity severity={f.severity} />
                  </span>
                  <div className="min-w-0">
                    {f.verification && <p className="label">{f.verification.replaceAll("_", " ")}</p>}
                    <p className="text-sm font-medium text-ink">{f.title}</p>
                    <p className="mt-1 text-xs text-ink-4" title={SEVERITY_BASIS[f.severity_basis].title}>
                      {SEVERITY_BASIS[f.severity_basis].label}
                      {f.occurred_at ? ` · ${formatSiteTime(f.occurred_at)}` : ""} · {f.evidence_ids.length} cited
                    </p>
                    {f.evidence_ids.length ? (
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        {f.evidence_ids.slice(0, 4).map((id) => {
                          const fact = facts.get(id);
                          return fact ? <EvidenceChip key={id} fact={fact} onOpen={onOpenEvidence} /> : null;
                        })}
                        {f.evidence_ids.length > 4 ? (
                          <span className="self-center text-[0.6875rem] text-ink-4">+{f.evidence_ids.length - 4} in the inspector</span>
                        ) : null}
                      </div>
                    ) : null}
                  </div>
                </li>
              ))}
            </ol>
          </section>
        ) : null}
        {response.recommendations.length || response.limitations.length ? (
          <div className={cn("grid gap-6", response.recommendations.length > 0 && response.limitations.length > 0 && "md:grid-cols-2")}>
            {response.recommendations.length ? (
              <section aria-label="Recommendations">
                <p className="label mb-2">Recommendations</p>
                {RECOMMENDATIONS_SCOPE[response.recommendations_scope] ? (
                  <p className="mb-2 text-[0.6875rem] text-ink-4">{RECOMMENDATIONS_SCOPE[response.recommendations_scope]}</p>
                ) : null}
                <Bullets items={response.recommendations} />
              </section>
            ) : null}
            {response.limitations.length ? (
              <section aria-label="Limitations">
                <p className="label mb-2">Limitations</p>
                <Bullets items={response.limitations} />
              </section>
            ) : null}
          </div>
        ) : null}
        {response.removed_citations.length ? (
          <p className="text-xs text-ink-3">
            Removed before display (cited by the model, not in the retrieved evidence):{" "}
            <span className="font-mono">{response.removed_citations.join(", ")}</span>
          </p>
        ) : null}
      </div>
      <footer className="flex flex-wrap items-center gap-2 border-t border-line px-4 py-2.5">
        <ActionButton onClick={onInspect} icon={<ScanSearch aria-hidden="true" className="size-4" />}>
          {selected ? "In the inspector" : "Inspect"}
        </ActionButton>
        <ActionButton onClick={onCopy} icon={<Copy aria-hidden="true" className="size-4" />}>
          Copy report
        </ActionButton>
        {onResume ? (
          <ActionButton onClick={onResume} disabled={resuming} icon={<RotateCcw aria-hidden="true" className="size-4" />}>
            {resuming ? "Writing the answer…" : "Write the answer from this evidence"}
          </ActionButton>
        ) : null}
        <span className="ml-auto px-2 font-mono text-[0.625rem] text-ink-4">{requestId ? `request ${requestId}` : ""}</span>
      </footer>
    </article>
  );
}

/** Text written by AEGIS itself (no model output), e.g. when no valid answer was produced. */
export function AegisNoticeTag() {
  return (
    <span
      title="Written by AEGIS, not by a language model"
      className="inline-flex items-center rounded-[4px] border border-line-strong px-1.5 py-px text-[0.625rem] font-semibold tracking-[0.12em] text-ink-2 uppercase"
    >
      AEGIS notice
    </span>
  );
}

export function FailureCard({
  failure,
  onResume,
  resuming,
  onRetry,
}: {
  failure: AnalystFailureView;
  onResume: (() => void) | null;
  resuming: boolean;
  onRetry: (() => void) | null;
}) {
  const wait = failure.retryAfterSeconds;
  return (
    <article aria-label="Investigation failed" role="alert" className="rounded-[var(--radius-panel)] border border-danger/30 bg-danger/[0.035] px-6 py-5">
      <p className="flex items-center gap-2 text-sm font-medium text-ink">
        <CircleAlert aria-hidden="true" className="size-4 text-danger" />
        {failure.kind === "rate_limited"
          ? "Too many questions for now"
          : failure.kind === "unavailable"
            ? "No model could answer"
            : failure.kind === "unreachable"
              ? "No answer from the API"
              : "The question was not answered"}
      </p>
      <p className="mt-2 text-sm leading-relaxed text-ink-2">{failure.message}</p>
      <p className="mt-3 font-mono text-[0.6875rem] text-ink-3">
        {failure.status !== null ? `HTTP ${failure.status}` : failure.kind}
        {failure.code ? ` · ${failure.code}` : ""}
        {failure.requestId ? ` · request ${failure.requestId}` : ""}
        {wait ? ` · retry after ${wait} s` : ""}
      </p>
      {failure.partial ? (
        <p className="mt-3 text-xs text-ink-3">
          The work so far was returned: {failure.partial.tool_trace.length} tool execution(s), {failure.partial.retrieved_evidence.length}{" "}
          stored record(s), no interpretation. It is in the inspector.
        </p>
      ) : null}
      {onResume || onRetry ? (
        <div className="mt-4 flex flex-wrap gap-2">
          {onResume ? (
            <ActionButton onClick={onResume} disabled={resuming} icon={<RotateCcw aria-hidden="true" className="size-4" />}>
              {resuming ? "Writing the answer…" : "Write the answer from the evidence kept"}
            </ActionButton>
          ) : null}
          {onRetry ? (
            <ActionButton onClick={onRetry} icon={<RotateCcw aria-hidden="true" className="size-4" />}>
              Put the question back in the composer
            </ActionButton>
          ) : null}
        </div>
      ) : null}
    </article>
  );
}

function ActionButton({
  onClick,
  icon,
  children,
  disabled,
}: {
  onClick: () => void;
  icon: ReactNode;
  children: ReactNode;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] px-2.5 py-1.5 text-xs text-ink-2 transition-colors hover:bg-surface-3 hover:text-ink disabled:pointer-events-none disabled:opacity-40"
    >
      {icon}
      {children}
    </button>
  );
}

export function Bullets({ items, className }: { items: readonly string[]; className?: string }) {
  return (
    <ul className={cn("space-y-1.5 text-sm text-ink-2", className)}>
      {items.map((item, i) => (
        <li key={`${item}-${i}`} className="flex gap-2.5">
          <span aria-hidden="true" className="mt-2 size-1 shrink-0 rounded-full bg-ink-4" />
          <span className="min-w-0">{item}</span>
        </li>
      ))}
    </ul>
  );
}
