"use client";

import * as RadixTabs from "@radix-ui/react-tabs";
import { Check, X } from "lucide-react";
import type { ReactNode } from "react";

import { AegisNoticeTag, AnalystSeverity, Bullets, CitationText, ConfidenceMark, EvidenceChip } from "@/components/analyst/answer";
import { ProvenanceTag } from "@/components/ui/marks";
import {
  CONFIDENCE_LABEL,
  type EvidenceFact,
  formatMs,
  ORIGIN_LABEL,
  percent,
  RECOMMENDATIONS_SCOPE,
  SEVERITY_BASIS,
  STATUS_LABEL,
  toolWords,
  traceRounds,
  modelLine,
} from "@/lib/analyst";
import { cn } from "@/lib/cn";
import { formatSiteTime } from "@/lib/time";
import type { AgentResponse } from "@/server/api/schemas";

export type InspectorTab = "findings" | "evidence" | "trace" | "report";

/**
 * The selected answer, examined: its findings with their stored evidence, every record the tools
 * retrieved, the trace the API returned (rounds, model calls, tool executions, timings) and a report.
 */
export function Inspector({
  response,
  index,
  missionName,
  requestId,
  known,
  facts,
  tab,
  onTab,
  onOpenEvidence,
}: {
  response: AgentResponse | null;
  index: number;
  missionName: string;
  requestId: string | null;
  known: ReadonlySet<string>;
  facts: Map<string, EvidenceFact>;
  tab: InspectorTab;
  onTab: (tab: InspectorTab) => void;
  onOpenEvidence: (id: string) => void;
}) {
  if (!response) {
    return (
      <div className="flex min-h-[16rem] flex-col justify-center px-6 py-10 text-center">
        <p className="text-sm text-ink-2">Nothing to inspect yet.</p>
        <p className="mx-auto mt-2 max-w-[18rem] text-xs leading-relaxed text-ink-4">
          Ask a question. Its findings, the stored evidence behind them and the trace of every tool the model called appear here.
        </p>
      </div>
    );
  }
  const cited = new Set(response.evidence_ids);
  const items: { value: InspectorTab; label: string; count?: number; content: ReactNode }[] = [
    {
      value: "findings",
      label: "Findings",
      count: response.findings.length,
      content: <Findings response={response} facts={facts} known={known} onOpenEvidence={onOpenEvidence} />,
    },
    {
      value: "evidence",
      label: "Evidence",
      count: response.retrieved_evidence.length,
      content: <Evidence response={response} cited={cited} onOpenEvidence={onOpenEvidence} />,
    },
    { value: "trace", label: "Trace", count: response.tool_trace.length, content: <Trace response={response} /> },
    {
      value: "report",
      label: "Report",
      content: <Report response={response} index={index} missionName={missionName} requestId={requestId} />,
    },
  ];
  return (
    <RadixTabs.Root value={tab} onValueChange={(v) => onTab(v as InspectorTab)} className="flex min-h-0 flex-col">
      <div className="border-b border-line px-5 pt-4">
        <p className="label">Inspector · question {index}</p>
        <p className="mt-1 line-clamp-2 text-sm text-ink-2" title={response.question}>
          {response.question}
        </p>
        <RadixTabs.List aria-label="Inspect the answer" className="-mx-1 mt-3 flex gap-0.5 overflow-x-auto px-1 [scrollbar-width:none]">
          {items.map((item) => (
            <RadixTabs.Trigger
              key={item.value}
              value={item.value}
              className={cn(
                "group relative shrink-0 cursor-pointer px-2 pt-1.5 pb-2.5 text-sm text-ink-3 transition-colors duration-150",
                "hover:text-ink data-[state=active]:text-ink",
                "after:absolute after:inset-x-2 after:-bottom-px after:h-px after:origin-left after:scale-x-0 after:bg-accent",
                "after:transition-transform after:duration-300 after:ease-[var(--ease-out-quint)] data-[state=active]:after:scale-x-100",
              )}
            >
              {item.label}
              {item.count !== undefined ? (
                <span className="ml-1.5 font-mono text-[0.6875rem] text-ink-4 group-data-[state=active]:text-ink-3">{item.count}</span>
              ) : null}
            </RadixTabs.Trigger>
          ))}
        </RadixTabs.List>
      </div>
      {items.map((item) => (
        <RadixTabs.Content key={item.value} value={item.value} className="tab-panel min-h-0 px-5 py-5 focus-visible:outline-none">
          {item.content}
        </RadixTabs.Content>
      ))}
    </RadixTabs.Root>
  );
}

// ------------------------------------------------------------------ findings

function Findings({
  response,
  facts,
  known,
  onOpenEvidence,
}: {
  response: AgentResponse;
  facts: Map<string, EvidenceFact>;
  known: ReadonlySet<string>;
  onOpenEvidence: (id: string) => void;
}) {
  if (!response.findings.length) {
    return <p className="text-sm text-ink-3">No findings: {response.status === "COMPLETE" ? "the answer names none." : "no interpretation was written."}</p>;
  }
  return (
    <ol className="flex flex-col gap-6">
      {response.findings.map((f, i) => (
        <li key={`${f.title}-${i}`} className="min-w-0">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <AnalystSeverity severity={f.severity} />
            <span className="text-[0.6875rem] text-ink-4" title={SEVERITY_BASIS[f.severity_basis].title}>
              {SEVERITY_BASIS[f.severity_basis].label}
              {f.model_severity && f.model_severity !== f.severity ? ` · model said ${f.model_severity}` : ""}
            </span>
          </div>
          <p className="mt-2 text-sm font-medium text-ink">{f.title}</p>
          {f.occurred_at ? <p className="mt-0.5 font-mono text-[0.6875rem] text-ink-3">{formatSiteTime(f.occurred_at, { year: true })}</p> : null}
          <CitationText text={f.explanation} known={known} onOpen={onOpenEvidence} className="mt-2 text-sm leading-relaxed text-ink-2" />
          {f.evidence_ids.length ? (
            <div className="mt-3 flex flex-wrap gap-1.5">
              {f.evidence_ids.map((id) => {
                const fact = facts.get(id);
                return fact ? <EvidenceChip key={id} fact={fact} onOpen={onOpenEvidence} /> : null;
              })}
            </div>
          ) : (
            <p className="mt-2 text-xs text-ink-4">No evidence is cited for this finding.</p>
          )}
          {f.incident_ids.length ? (
            <p className="mt-2 text-xs text-ink-3">
              About stored incident{f.incident_ids.length > 1 ? "s" : ""} <span className="font-mono">{f.incident_ids.join(", ")}</span>
            </p>
          ) : null}
        </li>
      ))}
    </ol>
  );
}

// ------------------------------------------------------------------ evidence

function Evidence({
  response,
  cited,
  onOpenEvidence,
}: {
  response: AgentResponse;
  cited: Set<string>;
  onOpenEvidence: (id: string) => void;
}) {
  const facts = response.retrieved_evidence;
  if (!facts.length) return <p className="text-sm text-ink-3">No stored record was retrieved.</p>;
  const ordered = [...facts].sort((a, b) => Number(cited.has(b.evidence_id)) - Number(cited.has(a.evidence_id)));
  return (
    <div>
      <p className="mb-3 text-xs text-ink-4">
        {facts.length} stored record(s) retrieved by the tools · {cited.size} cited by the answer. Facts, not model output.
      </p>
      <ul className="divide-y divide-line/70">
        {ordered.map((e) => (
          <li key={e.evidence_id}>
            <button
              type="button"
              onClick={() => onOpenEvidence(e.evidence_id)}
              className="group grid w-full grid-cols-[minmax(0,1fr)_auto] gap-x-3 gap-y-1 py-3 text-left"
              aria-label={`Open evidence ${e.evidence_id}`}
            >
              <span className="truncate font-mono text-xs text-ink-2 group-hover:text-ink">{e.evidence_id}</span>
              <span className="text-[0.625rem] tracking-[0.1em] text-ink-4 uppercase">{cited.has(e.evidence_id) ? "cited" : ""}</span>
              <span className="col-span-2 line-clamp-2 text-xs text-ink-3">{e.summary}</span>
              <span className="col-span-2 text-[0.6875rem] text-ink-4" title={ORIGIN_LABEL[e.origin].title}>
                {e.kind.replace(/_/g, " ").toLowerCase()} · {ORIGIN_LABEL[e.origin].label.toLowerCase()}
                {e.occurred_at ? ` · ${formatSiteTime(e.occurred_at)}` : ""}
              </span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

// ------------------------------------------------------------------ trace

function args(a: Record<string, unknown>): string {
  const entries = Object.entries(a);
  if (!entries.length) return "no arguments";
  return entries.map(([k, v]) => `${k}=${typeof v === "string" ? v : JSON.stringify(v)}`).join(" · ");
}

function Trace({ response }: { response: AgentResponse }) {
  const rounds = traceRounds(response.model_calls, response.tool_trace);
  return (
    <div>
      <p className="mb-4 text-xs leading-relaxed text-ink-4">
        As the API recorded it, returned with the answer: {response.rounds} round(s), {response.tool_trace.length} tool execution(s),
        {` ${formatMs(response.duration_ms)}`} in all. Tools only read stored evidence.
      </p>
      {rounds.length ? (
        <ol className="relative flex flex-col gap-5 border-l border-line-strong pl-5">
          {rounds.map((r) => (
            <li key={r.key} className="relative">
              <span aria-hidden="true" className="absolute top-1.5 -left-[1.4rem] size-2 rounded-full border border-accent bg-surface-1" />
              <p className="text-xs font-medium tracking-[0.08em] text-ink uppercase">{r.label}</p>
              {r.calls.map((c, i) => (
                <p key={`${c.stage}-${i}`} className="mt-1.5 font-mono text-[0.6875rem] text-ink-3">
                  model · {c.provider ?? "provider not reported"} · {c.model} · {formatMs(c.duration_ms)}
                  {c.stage.toLowerCase() !== r.label.toLowerCase() ? ` · ${c.stage}` : ""}
                </p>
              ))}
              {r.tools.length ? (
                <ul className="mt-2 flex flex-col gap-2">
                  {r.tools.map((t, i) => (
                    <li key={`${t.tool}-${i}`} className="rounded-[var(--radius-control)] border border-line px-3 py-2">
                      <div className="flex items-center gap-2">
                        {t.ok ? (
                          <Check aria-label="succeeded" className="size-3.5 text-ink-2" />
                        ) : (
                          <X aria-label="failed" className="size-3.5 text-danger" />
                        )}
                        <span className="text-sm text-ink">{toolWords(t.tool)}</span>
                        {t.requested_by === "agent" ? (
                          <span className="rounded-[4px] border border-line-strong px-1 text-[0.5625rem] tracking-[0.12em] text-ink-3 uppercase" title="Run by AEGIS itself, not requested by the model">
                            agent
                          </span>
                        ) : null}
                        <span className="ml-auto font-mono text-[0.6875rem] text-ink-4">{formatMs(t.duration_ms)}</span>
                      </div>
                      <p className="mt-1 font-mono text-[0.6875rem] [overflow-wrap:anywhere] text-ink-3">{args(t.arguments)}</p>
                      <p className="mt-0.5 text-[0.6875rem] text-ink-4">
                        {t.ok ? `${t.evidence_count} record(s) returned` : (t.error ?? "failed")}
                      </p>
                    </li>
                  ))}
                </ul>
              ) : r.key !== "final" ? (
                <p className="mt-1.5 text-xs text-ink-4">No tool was called in this round.</p>
              ) : null}
            </li>
          ))}
        </ol>
      ) : (
        <p className="text-sm text-ink-3">The API returned no trace for this answer.</p>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ report

function Report({
  response,
  index,
  missionName,
  requestId,
}: {
  response: AgentResponse;
  index: number;
  missionName: string;
  requestId: string | null;
}) {
  const incidents = response.incidents
    .map((i) => ({ id: String(i.incident_id ?? ""), level: String(i.level ?? ""), title: String(i.title ?? "") }))
    .filter((i) => i.id);
  return (
    <div className="flex flex-col gap-6 text-sm">
      <div>
        <p className="label">Investigation report · question {index}</p>
        <p className="mt-2 font-medium text-ink">{missionName}</p>
        <p className="font-mono text-[0.6875rem] text-ink-3">
          {response.mission_id}
          {response.simulated ? " · simulated mission" : ""}
        </p>
        <div className="mt-2 flex flex-wrap gap-1.5">
          {response.status === "COMPLETE" ? <ProvenanceTag kind="model" /> : <AegisNoticeTag />}
          {response.simulated ? <ProvenanceTag kind="simulated" /> : null}
        </div>
      </div>
      <Row label="Status">{STATUS_LABEL[response.status]}</Row>
      <Row label="Confidence">
        <ConfidenceMark response={response} />
        <p className="mt-1 text-xs text-ink-4">
          {response.model_confidence === null
            ? "The model gave no figure."
            : `The model's own figure ${percent(response.model_confidence)} became ${CONFIDENCE_LABEL[response.confidence_label].toLowerCase()} after AEGIS's caps.`}
        </p>
        {response.confidence_basis.length ? <Bullets items={response.confidence_basis} className="mt-2 text-xs" /> : null}
      </Row>
      {incidents.length ? (
        <Row label="Stored incidents retrieved">
          <ul className="space-y-1">
            {incidents.map((i) => (
              <li key={i.id} className="text-xs text-ink-2">
                <span className="font-mono">{i.id}</span> · {i.level} · {i.title}
              </li>
            ))}
          </ul>
        </Row>
      ) : null}
      {response.recommendations.length ? (
        <Row label="Recommendations">
          {RECOMMENDATIONS_SCOPE[response.recommendations_scope] ? (
            <p className="mb-1 text-[0.6875rem] text-ink-4">{RECOMMENDATIONS_SCOPE[response.recommendations_scope]}</p>
          ) : null}
          <Bullets items={response.recommendations} className="text-xs" />
        </Row>
      ) : null}
      <Row label="Produced by">
        <p className="text-xs text-ink-2">
          {response.status === "COMPLETE" ? response.generated_by : "AEGIS: no model answer was accepted, so only stored evidence was returned"}
        </p>
        <p className="mt-1 font-mono text-[0.6875rem] text-ink-3">
          {modelLine(response)} · {response.model_calls.length} model call(s)
        </p>
      </Row>
      <dl className="grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4 gap-y-1.5 border-t border-line pt-4 font-mono text-[0.6875rem]">
        <dt className="text-ink-4">investigation</dt>
        <dd className="[overflow-wrap:anywhere] text-ink-2">{response.investigation_id || "—"}</dd>
        <dt className="text-ink-4">conversation</dt>
        <dd className="[overflow-wrap:anywhere] text-ink-2">{response.conversation_id ?? "—"}</dd>
        <dt className="text-ink-4">request</dt>
        <dd className="[overflow-wrap:anywhere] text-ink-2">{requestId ?? "—"}</dd>
      </dl>
      <p className="text-xs leading-relaxed text-ink-4">
        Only saved investigations can be reopened from server history. Copy the report before it expires.
      </p>
    </div>
  );
}

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <p className="label mb-1.5">{label}</p>
      <div>{children}</div>
    </div>
  );
}
