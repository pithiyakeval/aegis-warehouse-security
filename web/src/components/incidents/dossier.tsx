"use client";

import { ChevronRight } from "lucide-react";
import { useMemo, useState } from "react";

import { FrameButton, FrameInspector, Limitations } from "@/components/evidence/frame-inspector";
import { Drawer } from "@/components/ui/drawer";
import { FactList, Section } from "@/components/ui/layout";
import { CORRELATION_TONE, IdRef, ReviewBadge, SeverityMarker, StateDot } from "@/components/ui/marks";
import { LEVEL_TEXT } from "@/components/ui/severity";
import { Tabs } from "@/components/ui/tabs";
import { cn } from "@/lib/cn";
import { dossierTimeline, type TimelineEntry, type TimelineKind } from "@/lib/incidents";
import { formatSiteTime, formatUtc } from "@/lib/time";
import { REVIEW_LABEL } from "@/lib/vocabulary";
import type { HitBasis, IncidentDossier, RuleHit } from "@/server/api/schemas";

/**
 * The case dossier: everything AEGIS stored about one incident, from GET /api/v1/incidents/{id}.
 * Sections only arrange what the API served; stored text is shown verbatim and every record keeps
 * its evidence ID. Frames open in a side inspector so the operator never loses their place.
 */
export function DossierWorkspace({ dossier }: { dossier: IncidentDossier }) {
  const [frameId, setFrameId] = useState<string | null>(null);
  const frame = dossier.frames.find((f) => f.frame_id === frameId) ?? null;
  const timeline = useMemo(() => dossierTimeline(dossier), [dossier]);

  return (
    <>
      <Tabs
        label="Dossier sections"
        items={[
          { value: "overview", label: "Overview", content: <Overview d={dossier} /> },
          { value: "timeline", label: "Timeline", count: timeline.length, content: <Timeline entries={timeline} onFrame={setFrameId} /> },
          { value: "evidence", label: "Evidence chain", count: dossier.hits.length, content: <EvidenceChain d={dossier} onFrame={setFrameId} /> },
          { value: "frames", label: "Frames", count: dossier.frames.length, content: <Frames d={dossier} onFrame={setFrameId} /> },
          { value: "notifications", label: "Notifications", count: dossier.notifications.length, content: <Notifications d={dossier} onFrame={setFrameId} /> },
          { value: "review", label: "Review", content: <ReviewSection d={dossier} /> },
          { value: "provenance", label: "Provenance", content: <ProvenanceSection d={dossier} /> },
        ]}
      />
      <Drawer
        open={frame !== null}
        onOpenChange={(open) => !open && setFrameId(null)}
        eyebrow="Frame evidence"
        title={frame ? <span className="font-mono text-lg">{frame.frame_id}</span> : ""}
        description={frame ? `${formatSiteTime(frame.timestamp, { year: true })} site time · ${frame.location_id ?? "location not reported"}` : undefined}
      >
        {frame ? <FrameInspector frame={frame} hits={dossier.hits} /> : null}
      </Drawer>
    </>
  );
}

// ---------------------------------------------------------------- overview

function Overview({ d }: { d: IncidentDossier }) {
  const i = d.incident;
  return (
    <div className="max-w-3xl">
      <Section title="Reason · stored">
        <p className="verbatim text-lg leading-relaxed">{i.reason}</p>
      </Section>
      <Section title="Recommended action · stored rule text">
        <p className="verbatim text-base leading-relaxed text-ink-2">{i.recommendation}</p>
      </Section>
      <Section title="Evidence held">
        <dl className="grid grid-cols-2 gap-8 sm:grid-cols-4">
          {[
            [d.hits.length, "rule hits"],
            [d.frames.length, "frames"],
            [d.basis.length, "basis records"],
            [d.notifications.length, "notifications"],
          ].map(([value, label]) => (
            <div key={label}>
              <dd className="text-3xl font-semibold tabular-nums">{value}</dd>
              <dt className="mt-1 text-xs text-ink-3">{label}</dt>
            </div>
          ))}
        </dl>
      </Section>
      {d.truncated ? (
        <p role="status" className="mt-2 rounded-[var(--radius-control)] border border-attention/30 px-4 py-3 text-sm text-ink-2">
          This dossier is truncated: the API returned fewer frames than the incident references. See Provenance.
        </p>
      ) : null}
      <Limitations items={d.limitations} />
    </div>
  );
}

// ---------------------------------------------------------------- timeline

const KIND_LABEL: Record<TimelineKind, string> = {
  OPENED: "Opened",
  RULE_HIT: "Rule hit",
  NOTIFICATION: "Notification",
  LAST_SEEN: "Last seen",
  CLOSED: "Closed",
};
const KIND_MARK: Record<TimelineKind, string> = {
  OPENED: "▸",
  RULE_HIT: "●",
  NOTIFICATION: "■",
  LAST_SEEN: "◂",
  CLOSED: "✕",
};
function Timeline({ entries, onFrame }: { entries: TimelineEntry[]; onFrame: (id: string) => void }) {
  return (
    <div className="max-w-4xl">
      <p className="mb-8 text-sm text-ink-3">
        Stored events in site-local time, as recorded. Review actions are system time (UTC) and are listed under Review.
      </p>
      <ol className="relative">
        {entries.map((e, index) => (
          <li key={`${e.kind}-${e.subjectId}-${index}`} className="grid grid-cols-[6.5rem_1.5rem_minmax(0,1fr)] gap-x-4 sm:grid-cols-[9rem_1.5rem_minmax(0,1fr)]">
            <div className="pt-0.5 text-right font-mono text-xs leading-5 text-ink-2">{formatSiteTime(e.at)}</div>
            <div className="relative flex justify-center">
              <span aria-hidden="true" className={cn("absolute top-6 bottom-0 w-px bg-line", index === entries.length - 1 && "hidden")} />
              <span
                aria-hidden="true"
                className={cn("relative z-10 mt-0.5 text-sm leading-5", e.level ? LEVEL_TEXT[e.level] : "text-ink-3")}
              >
                {KIND_MARK[e.kind]}
              </span>
            </div>
            <div className="pb-9">
              <p className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                <span className="text-[0.6875rem] font-semibold tracking-[0.12em] text-ink-3 uppercase">{KIND_LABEL[e.kind]}</span>
                {e.level ? <SeverityMarker level={e.level} /> : null}
              </p>
              <p className="mt-1.5 font-medium text-ink">{e.title}</p>
              <p className="mt-1 text-sm text-ink-2">{e.detail}</p>
              <p className="mt-2 flex flex-wrap items-center gap-2 text-xs">
                <IdRef id={e.subjectId} />
                {e.frameId ? <FrameButton id={e.frameId} onFrame={onFrame} /> : null}
              </p>
            </div>
          </li>
        ))}
      </ol>
    </div>
  );
}

// ---------------------------------------------------------------- evidence chain

function BasisRow({ b }: { b: HitBasis }) {
  const facts = Object.entries(b.facts);
  return (
    <li className="grid gap-2 py-3 sm:grid-cols-[7rem_minmax(0,1fr)]">
      <span className="text-[0.6875rem] font-semibold tracking-[0.12em] text-ink-3 uppercase">{b.kind}</span>
      <div className="min-w-0">
        <IdRef id={b.evidence_id} kind={`${b.kind.toLowerCase()} evidence`} />
        {facts.length ? (
          <dl className="mt-2 grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4 gap-y-1 font-mono text-xs">
            {facts.map(([key, value]) => (
              <div key={key} className="contents">
                <dt className="text-ink-3">{key}</dt>
                <dd className="break-words text-ink-2">{value === null ? "null" : typeof value === "object" ? JSON.stringify(value) : String(value)}</dd>
              </div>
            ))}
          </dl>
        ) : null}
      </div>
    </li>
  );
}

function HitCard({ hit, basis, d, onFrame }: { hit: RuleHit; basis: HitBasis[]; d: IncidentDossier; onFrame: (id: string) => void }) {
  const notifications = d.notifications.filter((n) => n.hit_id === hit.hit_id);
  return (
    <article className="panel px-6 py-6 sm:px-7">
      <header className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <SeverityMarker level={hit.level} />
        <IdRef id={hit.hit_id} kind="rule hit" />
        <span className="font-mono text-xs text-ink-3">{formatSiteTime(hit.timestamp)} site</span>
      </header>
      <h3 className="mt-4 text-lg font-medium text-ink">{hit.title}</h3>
      <p className="mt-1 text-sm text-ink-2">{hit.reason}</p>
      <div className="mt-5 grid gap-x-8 gap-y-3 text-sm sm:grid-cols-2">
        <p className="text-ink-3">
          Frame <FrameButton id={hit.frame_id} onFrame={onFrame} className="ml-1" />
        </p>
        <p className="text-ink-3">
          Location <span className="text-ink">{hit.location}</span>
        </p>
      </div>
      {basis.length ? (
        <div className="mt-6 border-t border-line pt-3">
          <p className="eyebrow pt-2">Basis</p>
          <ul className="divide-y divide-line/70">
            {basis.map((b) => (
              <BasisRow key={`${b.hit_id}-${b.ordinal}`} b={b} />
            ))}
          </ul>
        </div>
      ) : null}
      {notifications.length ? (
        <div className="mt-4 border-t border-line pt-4 text-sm">
          <p className="eyebrow">Raised</p>
          <ul className="mt-2 space-y-1.5">
            {notifications.map((n) => (
              <li key={n.notification_id} className="flex flex-wrap items-center gap-2 text-ink-2">
                <IdRef id={n.notification_id} kind="notification" />
                <span>
                  {n.kind} · {n.title}
                </span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </article>
  );
}

function EvidenceChain({ d, onFrame }: { d: IncidentDossier; onFrame: (id: string) => void }) {
  const byRule = useMemo(() => {
    const groups = new Map<number, RuleHit[]>();
    for (const hit of d.hits) groups.set(hit.rule_id, [...(groups.get(hit.rule_id) ?? []), hit]);
    return [...groups.entries()].sort(([a], [b]) => a - b);
  }, [d.hits]);
  const basisFor = (hitId: string) => d.basis.filter((b) => b.hit_id === hitId);
  return (
    <div className="max-w-4xl">
      <p className="mb-8 text-sm text-ink-3">
        Rule → rule hit → basis (detection, telemetry, history) → frame → notification. Every step is a stored record
        with its own ID.
      </p>
      <div className="space-y-12">
        {byRule.map(([ruleId, hits]) => (
          <section key={ruleId}>
            <h2 className="flex items-baseline gap-3">
              <span className="eyebrow">Rule {ruleId}</span>
              <span className="text-xl font-medium text-ink">{hits[0]?.rule_name}</span>
              <span className="text-sm text-ink-3">
                {hits.length} hit{hits.length === 1 ? "" : "s"}
              </span>
            </h2>
            <div className="mt-5 space-y-4">
              {hits.map((hit) => (
                <HitCard key={hit.hit_id} hit={hit} basis={basisFor(hit.hit_id)} d={d} onFrame={onFrame} />
              ))}
            </div>
          </section>
        ))}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- frames

function Frames({ d, onFrame }: { d: IncidentDossier; onFrame: (id: string) => void }) {
  return (
    <div>
      <p className="mb-6 text-sm text-ink-3">
        Frames referenced by this incident&apos;s rule hits. Select one to inspect its stored description, telemetry and
        detections.
      </p>
      <ul className="panel divide-y divide-line/70 overflow-hidden">
        {d.frames.map((f) => {
          const hits = d.hits.filter((h) => h.frame_id === f.frame_id).length;
          const quality = f.telemetry_link?.quality ?? "MISSING";
          return (
            <li key={f.frame_id}>
              <button
                type="button"
                onClick={() => onFrame(f.frame_id)}
                className="group grid w-full gap-x-8 gap-y-2 px-6 py-5 text-left transition-colors hover:bg-white/[0.025] 2xl:grid-cols-[minmax(0,14rem)_minmax(0,1fr)_max-content]"
              >
                <span>
                  <span className="block font-mono text-sm text-ink group-hover:text-accent-ink">{f.frame_id}</span>
                  <span className="mt-1 block font-mono text-xs text-ink-3">
                    {formatSiteTime(f.timestamp)} · {f.location_id ?? "location not reported"}
                  </span>
                </span>
                <span className="line-clamp-2 text-sm text-ink-2">{f.description}</span>
                <span className="flex items-center gap-4 text-xs text-ink-3">
                  <span>
                    {f.detections.length} detection{f.detections.length === 1 ? "" : "s"}
                  </span>
                  <span>
                    {hits} hit{hits === 1 ? "" : "s"}
                  </span>
                  <span className="flex items-center gap-1.5">
                    <StateDot tone={CORRELATION_TONE[quality]} /> telemetry {quality.toLowerCase()}
                  </span>
                  <ChevronRight className="size-4 text-ink-4 transition-transform group-hover:translate-x-0.5 group-hover:text-accent" aria-hidden="true" />
                </span>
              </button>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

// ---------------------------------------------------------------- notifications

function Notifications({ d, onFrame }: { d: IncidentDossier; onFrame: (id: string) => void }) {
  if (!d.notifications.length) {
    return <p className="text-sm text-ink-3">The analysis raised no notification for this incident.</p>;
  }
  return (
    <div className="max-w-4xl">
      <p className="mb-6 text-sm text-ink-3">
        Notifications recorded by the analysis. They are stored records: no SMS, e-mail or pager message is sent by this
        build.
      </p>
      <ul className="space-y-4">
        {d.notifications.map((n) => (
          <li key={n.notification_id} className="panel px-6 py-5">
            <p className="flex flex-wrap items-center gap-x-4 gap-y-2">
              <span className="text-[0.6875rem] font-semibold tracking-[0.12em] text-ink-2 uppercase">{n.kind}</span>
              <SeverityMarker level={n.level} />
              <IdRef id={n.notification_id} kind="notification" />
              <span className="font-mono text-xs text-ink-3">{formatSiteTime(n.timestamp)} site</span>
            </p>
            <p className="mt-3 font-medium text-ink">{n.title}</p>
            <p className="mt-1 text-sm text-ink-2">{n.reason}</p>
            <p className="mt-3 flex flex-wrap items-center gap-2 text-xs text-ink-3">
              From rule hit <IdRef id={n.hit_id} kind="rule hit" /> on frame <FrameButton id={n.frame_id} onFrame={onFrame} />
            </p>
          </li>
        ))}
      </ul>
    </div>
  );
}

// ---------------------------------------------------------------- review

function ReviewSection({ d }: { d: IncidentDossier }) {
  const r = d.review;
  return (
    <div className="max-w-3xl">
      <div role="note" className="mb-8 rounded-[var(--radius-control)] border border-line px-5 py-4 text-sm text-ink-2">
        Review is read only here. The AEGIS API exposes no review action, so this workspace cannot change a stored review.
      </div>
      <FactList
        facts={[
          { label: "Status", value: <ReviewBadge status={r.status} /> },
          { label: "Assignee", value: r.assignee ?? <span className="text-ink-3">unassigned</span> },
          { label: "Version", value: <span className="font-mono">{r.version}</span> },
          { label: "Updated", value: r.updated_at ? formatUtc(r.updated_at) : <span className="text-ink-3">never reviewed</span> },
        ]}
      />
      <Section title={`Notes · ${r.notes.length}`}>
        {r.notes.length ? (
          <ul className="space-y-4">
            {r.notes.map((n, i) => (
              <li key={`${n.created_at}-${i}`} className="border-l border-line-strong pl-4">
                <p className="text-sm text-ink">{n.text}</p>
                <p className="mt-1 text-xs text-ink-3">
                  {n.author} (self-declared) · {formatUtc(n.created_at)}
                </p>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-ink-3">No note is stored.</p>
        )}
      </Section>
      <Section title={`Audit trail · ${r.audit.length}`}>
        {r.audit.length ? (
          <ol className="space-y-3 text-sm">
            {r.audit.map((a) => (
              <li key={a.audit_id} className="grid gap-1 sm:grid-cols-[12rem_minmax(0,1fr)]">
                <span className="font-mono text-xs text-ink-3">{formatUtc(a.created_at)}</span>
                <span className="text-ink-2">
                  <span className="text-ink">{a.actor}</span> ·{" "}
                  {a.action === "STATUS_CHANGED" && a.to_status
                    ? `${a.from_status ? REVIEW_LABEL[a.from_status] : "—"} → ${REVIEW_LABEL[a.to_status]}`
                    : a.detail}
                </span>
              </li>
            ))}
          </ol>
        ) : (
          <p className="text-sm text-ink-3">No review action is recorded.</p>
        )}
      </Section>
    </div>
  );
}

// ---------------------------------------------------------------- provenance

function ProvenanceSection({ d }: { d: IncidentDossier }) {
  const p = d.provenance;
  const a = d.analysis;
  return (
    <div className="grid max-w-5xl gap-12 lg:grid-cols-2">
      <div>
        <Section title="Origin">
          <FactList
            facts={[
              { label: "Source", value: p.source },
              { label: "Producer", value: <span className="font-mono text-sm">{p.producer}</span> },
              { label: "Perception", value: [p.perception_method, p.perception_modality].filter(Boolean).join(" · ") || "—" },
              {
                label: "Simulated perception",
                value: p.simulated_perception ? "Yes: detections were read from text descriptions" : "No",
              },
            ]}
          />
        </Section>
        <Section title="Analysis">
          <FactList
            facts={[
              { label: "Version", value: <span className="font-mono">{a.analysis_version}</span> },
              { label: "Analysed", value: formatUtc(a.analysed_at) },
              { label: "Reader", value: <span className="font-mono text-sm">{a.reader}</span> },
              {
                label: "Counts",
                value: `${a.frame_count} frames · ${a.detection_count} detections · ${a.hit_count} hits · ${a.incident_count} incidents · ${a.notification_count} notifications`,
              },
            ]}
          />
        </Section>
      </div>
      <div>
        <Section title="Fingerprints">
          <FactList
            facts={[
              { label: "Settings", value: <span className="font-mono text-xs break-all text-ink-2">{a.config_fingerprint}</span> },
              { label: "Evidence", value: <span className="font-mono text-xs break-all text-ink-2">{a.evidence_fingerprint}</span> },
              { label: "Dossier", value: <span className="font-mono text-xs break-all text-ink-2">{d.fingerprint}</span> },
            ]}
          />
        </Section>
        <Section title={`Evidence IDs in this dossier · ${d.allowed_ids.length}`}>
          <details className="group text-sm">
            <summary className="cursor-pointer text-accent-ink hover:text-accent-hover">Show every ID</summary>
            <ul className="mt-4 flex flex-wrap gap-2">
              {d.allowed_ids.map((id) => (
                <li key={id}>
                  <IdRef id={id} />
                </li>
              ))}
            </ul>
          </details>
          <p className="mt-3 text-xs text-ink-3">
            Complete: {d.truncated ? "no, the dossier is truncated" : "yes"}.
          </p>
        </Section>
      </div>
    </div>
  );
}

