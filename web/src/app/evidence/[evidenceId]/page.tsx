import { ArrowLeft, ArrowUpRight } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";
import { type ReactNode, Suspense } from "react";

import { Block } from "@/components/command/block";
import { IntegrityLadder, IntegrityMark, KindTag, RecordTree } from "@/components/evidence/evidence-marks";
import { MotionScope } from "@/components/evidence/motion-scope";
import { Reveal, RevealFallback, Workspace } from "@/components/motion";
import { type Fact, FactList } from "@/components/ui/layout";
import { MISSION_STATUS, ProvenanceTags, ReviewBadge, SeverityMarker, StateDot } from "@/components/ui/marks";
import { ApiFailureState, EmptyState, Skeleton, TextLink } from "@/components/ui/states";
import { cn } from "@/lib/cn";
import {
  ambiguousCandidates,
  type EvidenceKindName,
  evidenceHref,
  type FingerprintScopeName,
  frameHref,
  imageReferenceOf,
  incidentHref,
  INTEGRITY,
  integritySteps,
  isEvidenceIdForm,
  KIND_LABEL,
  KIND_NOTE,
  kindFromIdForm,
  missionHref,
  recordTree,
  registryHref,
  EMPTY_EVIDENCE_SEARCH,
} from "@/lib/evidence";
import { formatSiteTime, formatUtc } from "@/lib/time";
import { getEvidenceEntry, getEvidencePage, getIncidentReview, getMissionDetail, resolveEvidence } from "@/server/api/aegis";
import type { ApiResult } from "@/server/api/client";
import type { EvidenceEntry, EvidenceItem, MissionDetail, Review } from "@/server/api/schemas";

export const metadata: Metadata = { title: "Evidence examination" };

type Params = PageProps<"/evidence/[evidenceId]">;

export default function ExaminationPage({ params }: Params) {
  return (
    <Workspace>
      <Link
        href="/evidence"
        transitionTypes={["nav-back"]}
        className="group mb-10 inline-flex items-center gap-2 text-sm text-ink-3 transition-colors hover:text-ink"
      >
        <ArrowLeft className="size-4 transition-transform group-hover:-translate-x-0.5" aria-hidden="true" />
        Evidence registry
      </Link>
      <Suspense
        fallback={
          <RevealFallback>
            <ExaminationSkeleton />
          </RevealFallback>
        }
      >
        <Reveal>
          <Examination params={params} />
        </Reveal>
      </Suspense>
    </Workspace>
  );
}

const BACK = <TextLink href="/evidence">Back to the evidence registry</TextLink>;

async function Examination({ params }: { params: Params["params"] }) {
  const { evidenceId: raw } = await params;
  let id = raw;
  try {
    id = decodeURIComponent(raw); // tolerate a still-encoded segment; never throw on a stray "%"
  } catch {
    id = raw;
  }
  id = id.trim();
  if (!isEvidenceIdForm(id)) {
    return (
      <EmptyState title="That is not an evidence ID." action={BACK}>
        Evidence IDs use letters, digits, “-”, “_” and “.”, at most 120 characters, for example{" "}
        <span className="font-mono">AEGIS-SYN-010-F005461</span>. The address was not sent to the API.
      </EmptyState>
    );
  }

  const item = await resolveEvidence(id);
  if (!item.ok) {
    if (item.code === "SESSION_SCOPED_EVIDENCE") {
      return (
        <EmptyState title={`${id} is a session reference, not stored evidence.`} action={BACK}>
          <p>{item.message}</p>
          <p className="mt-2">
            Session observations (OBS-n) and session incidents (INC-n) existed only in the dashboard session that produced them.
            They were never written to the database, so they cannot be examined, fingerprinted or cited.
          </p>
        </EmptyState>
      );
    }
    if (item.code === "AMBIGUOUS_EVIDENCE_ID") {
      const candidates = ambiguousCandidates(item.details);
      return (
        <EmptyState title={`${id} names more than one stored record.`} action={BACK}>
          <p>The API does not guess which one is meant, so neither does this page. The stored readings are:</p>
          <ul className="mt-3 space-y-1.5" aria-label="Candidate records">
            {candidates.map((c) => (
              <li key={`${c.kind}-${c.mission_id}`} className="flex flex-wrap items-center gap-2">
                <span className="font-mono text-xs text-ink">{c.kind}</span>
                {c.mission_id ? (
                  <>
                    in
                    <TextLink href={missionHref(c.mission_id)} className="font-mono text-xs">
                      {c.mission_id}
                    </TextLink>
                  </>
                ) : null}
              </li>
            ))}
          </ul>
        </EmptyState>
      );
    }
    if (item.kind === "not_found") {
      return (
        <EmptyState title={`${id} is not stored.`} action={BACK}>
          The AEGIS API resolves every persisted evidence ID and has no record with this one. Search the registry for part of
          it instead.
        </EmptyState>
      );
    }
    if (item.kind === "invalid_request") {
      return (
        <EmptyState title="The API rejected this evidence ID." action={BACK}>
          {item.message}
        </EmptyState>
      );
    }
    return <ApiFailureState failure={item} />;
  }

  const ev = item.data;
  const [entry, mission] = await Promise.all([
    getEvidenceEntry(ev.evidence_id, ev.kind, ev.mission_id),
    ev.mission_id ? getMissionDetail(ev.mission_id) : null,
  ]);
  const row = entry.ok ? entry.data : null;
  const incidentId =
    row?.incident_id ??
    text(ev.record.incident_id) ??
    (ev.kind === "AUDIT" ? text(auditEvent(ev).incident_reference) : null) ??
    (ev.kind === "INCIDENT" ? ev.evidence_id : null);
  const [review, derived] = await Promise.all([
    incidentId ? getIncidentReview(incidentId) : null,
    ev.kind === "FRAME" || ev.kind === "INCIDENT" ? getDerived(ev) : null,
  ]);
  const scope: FingerprintScopeName | null = row ? row.fingerprint_scope : null;

  return (
    <>
      <Header ev={ev} row={row} />
      {!entry.ok ? (
        <p role="status" className="mb-8 rounded-[var(--radius-panel)] border border-attention/30 px-6 py-4 text-sm text-ink">
          The registry row of this record could not be read ({entry.message}). Its stored times and fingerprint coverage are not
          shown; the record itself is.
        </p>
      ) : null}
      <MotionScope>
      <div className="motion-steady grid gap-x-12 gap-y-(--space-section) lg:grid-cols-[minmax(0,1fr)_17rem] xl:grid-cols-[minmax(0,1fr)_19rem]">
        <div className="flex min-w-0 flex-col gap-(--space-section)">
          <StoredRecord ev={ev} />
          <Relationships ev={ev} row={row} mission={mission} incidentId={incidentId} derived={derived} />
          <Integrity ev={ev} row={row} scope={scope} />
          <Handling ev={ev} row={row} review={review} incidentId={incidentId} />
          <Media ev={ev} />
          <ProvenanceSection ev={ev} />
        </div>
        <ExaminationIndex ev={ev} scope={scope} />
      </div>
      </MotionScope>
      <p className="mt-12 text-center text-[0.6875rem] leading-relaxed text-ink-4">
        AEGIS · stored record, read through GET /evidence/{"{id}"} · a recorded fingerprint is not a verification · no chain of
        custody is modelled · nothing here changes a record
      </p>
    </>
  );
}

const text = (v: unknown): string | null => (typeof v === "string" && v ? v : null);

/** The stored review action of an AUDIT record (`{audit_id, event: {...}}`). */
function auditEvent(ev: EvidenceItem): Record<string, unknown> {
  const event = ev.record.event;
  return event && typeof event === "object" ? (event as Record<string, unknown>) : {};
}

/** Records the API lists as belonging to this frame or incident (their stored frame or incident column). */
async function getDerived(ev: EvidenceItem): Promise<ApiResult<EvidenceEntry[]>> {
  const result = await getEvidencePage({
    ...EMPTY_EVIDENCE_SEARCH,
    kinds: ["DETECTION", "RULE_HIT", "NOTIFICATION"],
    mission: ev.mission_id ?? "",
    q: ev.evidence_id,
  });
  if (!result.ok) return result;
  const items = result.data.items.filter(
    (e) => e.evidence_id !== ev.evidence_id && (e.frame_id === ev.evidence_id || e.incident_id === ev.evidence_id),
  );
  return { ok: true, data: items, requestId: result.requestId };
}

// ------------------------------------------------------------------ header

function Header({ ev, row }: { ev: EvidenceItem; row: EvidenceEntry | null }) {
  const facts: Fact[] = [
    { label: "Kind", value: KIND_LABEL[ev.kind] },
    {
      label: "Mission",
      value: ev.mission_id ? (
        <Link href={missionHref(ev.mission_id)} className="font-mono text-xs text-accent-ink hover:text-accent-hover">
          {ev.mission_id}
        </Link>
      ) : (
        "—"
      ),
    },
    {
      label: "Occurred (site)",
      value: <span className="font-mono text-xs">{row?.occurred_at ? formatSiteTime(row.occurred_at, { year: true }) : "no site time"}</span>,
    },
    { label: "Recorded (UTC)", value: <span className="font-mono text-xs">{row ? formatUtc(row.recorded_at) : "not available"}</span> },
    { label: "Place", value: row?.location ?? "not reported" },
    { label: "Level", value: row?.level ? <SeverityMarker level={row.level} /> : "—" },
  ];
  return (
    <header className="pb-10">
      <p className="eyebrow">Evidence Laboratory · {KIND_LABEL[ev.kind]}</p>
      <h1 className="mt-3 font-mono text-2xl font-medium tracking-tight [overflow-wrap:anywhere] text-ink md:text-3xl">{ev.evidence_id}</h1>
      {row?.summary ? <p className="mt-3 max-w-3xl text-[0.9375rem] text-ink-2">{row.summary}</p> : null}
      <div className="mt-4 flex flex-wrap items-center gap-2">
        <KindTag kind={ev.kind} />
        <ProvenanceTags
          kinds={[
            "stored",
            ...(ev.provenance?.source === "SIMULATED" ? (["simulated"] as const) : []),
            ...(ev.provenance?.source === "RECORDED" ? (["recorded"] as const) : []),
            ...(ev.kind === "DETECTION" ? (["text-perception"] as const) : []),
            "read-only",
          ]}
        />
      </div>
      <div className="mt-8 border-y border-line py-5">
        <FactList
          facts={facts}
          layout="stacked"
          className="grid-cols-2 gap-x-8 sm:grid-cols-3 2xl:grid-cols-6 [&_dd]:[overflow-wrap:anywhere]"
        />
      </div>
    </header>
  );
}

// ------------------------------------------------------------------ 01 stored record

function StoredRecord({ ev }: { ev: EvidenceItem }) {
  const description = ev.kind === "FRAME" ? text((ev.record.frame as Record<string, unknown> | undefined)?.description) : null;
  return (
    <Block id="record" index="01" title="Stored record" subtitle={KIND_NOTE[ev.kind]}>
      {description ? (
        <figure className="mb-6">
          <figcaption className="label mb-2">Frame description, verbatim</figcaption>
          <blockquote className="verbatim text-[0.9375rem]">{description}</blockquote>
        </figure>
      ) : null}
      <div className="panel p-5 sm:p-6">
        <p className="label mb-4">As served by the API · field names and values unchanged</p>
        <RecordTree value={recordTree(ev.record)} label={`Stored record of ${ev.evidence_id}`} />
      </div>
      {"level" in ev.record && typeof ev.record.level === "number" ? (
        <p className="mt-3 text-xs text-ink-4">
          <span className="font-mono">level</span> is stored as a number: 1 LOW, 2 MEDIUM, 3 HIGH, 4 CRITICAL.
        </p>
      ) : null}
    </Block>
  );
}

// ------------------------------------------------------------------ 02 relationships

function Relationships({
  ev,
  row,
  mission,
  incidentId,
  derived,
}: {
  ev: EvidenceItem;
  row: EvidenceEntry | null;
  mission: Awaited<ReturnType<typeof getMissionDetail>> | null;
  incidentId: string | null;
  derived: ApiResult<EvidenceEntry[]> | null;
}) {
  const frameId = row?.frame_id ?? text(ev.record.frame_id) ?? null;
  const refs = ev.refs.filter((r) => r !== ev.evidence_id);
  return (
    <Block
      id="relationships"
      index="02"
      title="Relationships"
      subtitle="Where this record comes from and what it is linked to, as stored. Each link opens that record here, in Mission Control or in its case file."
    >
      <div className="grid gap-4 md:grid-cols-2">
        <SourceMission mission={mission} missionId={ev.mission_id} />
        <div className="panel flex flex-col gap-4 p-5">
          <p className="label">In other workspaces</p>
          <ul className="flex flex-col gap-2.5 text-sm">
            {ev.mission_id ? (
              <WorkspaceLink href={missionHref(ev.mission_id)} label="Mission record" detail="Mission Control" />
            ) : null}
            {ev.mission_id && (ev.kind === "FRAME" || frameId) ? (
              <WorkspaceLink
                href={frameHref(ev.mission_id, ev.kind === "FRAME" ? ev.evidence_id : (frameId ?? ""))}
                label={ev.kind === "FRAME" ? "This frame in the frame inspector" : `Frame ${frameId}`}
                detail="Mission Control · frame inspector"
              />
            ) : null}
            {incidentId ? (
              <WorkspaceLink href={incidentHref(incidentId)} label={`Case file ${incidentId}`} detail="Incident Intelligence · dossier" />
            ) : null}
          </ul>
          {!ev.mission_id && !incidentId ? <p className="text-sm text-ink-3">This record links to no mission or incident.</p> : null}
        </div>
      </div>

      <div className="mt-6">
        <h3 className="label mb-3">Linked evidence ({refs.length})</h3>
        {refs.length ? (
          <ul className="panel divide-y divide-line/70 overflow-hidden" aria-label="Linked evidence">
            {refs.map((ref) => {
              const kind = kindFromIdForm(ref) ?? (ref === ev.mission_id ? "MISSION" : null);
              return (
                <li key={ref}>
                  <Link
                    href={evidenceHref(ref)}
                    className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 px-5 py-3 transition-colors hover:bg-white/[0.025]"
                  >
                    <span className="font-mono text-xs [overflow-wrap:anywhere] text-accent-ink">{ref}</span>
                    <span className="text-xs text-ink-3">{kind ? KIND_LABEL[kind] : "Linked record"}</span>
                  </Link>
                </li>
              );
            })}
          </ul>
        ) : (
          <p className="text-sm text-ink-3">The API lists no parent or linked record for this one.</p>
        )}
        <p className="mt-2 text-xs text-ink-4">
          Links are the API&apos;s <span className="font-mono">refs</span>: parents and records this one was built from. Kinds are
          read from the documented ID form; opening a link resolves it.
        </p>
      </div>

      {derived ? (
        <div className="mt-6">
          <h3 className="label mb-3">Recorded from this {KIND_LABEL[ev.kind].toLowerCase()}</h3>
          {!derived.ok ? (
            <p role="status" className="text-sm text-attention">
              These records could not be read ({derived.message}).
            </p>
          ) : derived.data.length ? (
            <ul className="panel divide-y divide-line/70 overflow-hidden" aria-label={`Recorded from this ${KIND_LABEL[ev.kind].toLowerCase()}`}>
              {derived.data.map((e) => (
                <li key={e.evidence_id}>
                  <Link
                    href={evidenceHref(e.evidence_id)}
                    className="grid gap-x-4 gap-y-1 px-5 py-3 transition-colors hover:bg-white/[0.025] sm:grid-cols-[minmax(0,15rem)_minmax(0,1fr)]"
                  >
                    <span className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-xs [overflow-wrap:anywhere] text-accent-ink">{e.evidence_id}</span>
                      <KindTag kind={e.kind} />
                    </span>
                    <span className="line-clamp-2 text-sm text-ink-2">{e.summary}</span>
                  </Link>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-sm text-ink-3">
              No detection, rule hit or notification is stored for this {KIND_LABEL[ev.kind].toLowerCase()}.
            </p>
          )}
        </div>
      ) : null}
    </Block>
  );
}

function SourceMission({ mission, missionId }: { mission: Awaited<ReturnType<typeof getMissionDetail>> | null; missionId: string | null }) {
  if (!missionId) return <div className="panel p-5 text-sm text-ink-3">No source mission is stored for this record.</div>;
  if (!mission || !mission.ok) {
    return (
      <div className="panel p-5">
        <p className="label">Source mission</p>
        <p className="mt-3 font-mono text-xs text-ink">{missionId}</p>
        <p className="mt-2 text-sm text-attention">The mission record could not be read{mission ? ` (${mission.message})` : ""}.</p>
      </div>
    );
  }
  const m: MissionDetail = mission.data;
  const status = MISSION_STATUS[m.status];
  return (
    <Link href={missionHref(m.mission_id)} className="panel group flex flex-col gap-3 p-5 transition-colors hover:border-line-strong">
      <span className="label">Source mission</span>
      <span className="font-medium text-ink transition-colors group-hover:text-accent-ink">{m.mission_name}</span>
      <span className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-ink-3">
        <span className="font-mono">{m.mission_id}</span>
        <span className="flex items-center gap-1.5">
          <StateDot tone={status.tone} />
          {status.label}
        </span>
        <span className={m.simulated ? "text-simulated" : "text-ink-2"}>{m.simulated ? "Simulated" : "Recorded"}</span>
      </span>
      <span className="font-mono text-xs text-ink-3">
        {formatSiteTime(m.started_at, { year: true })} · {m.drone_id}
      </span>
    </Link>
  );
}

function WorkspaceLink({ href, label, detail }: { href: string; label: string; detail: string }) {
  return (
    <li>
      <Link href={href} className="group flex items-start justify-between gap-3">
        <span className="min-w-0">
          <span className="block [overflow-wrap:anywhere] text-ink transition-colors group-hover:text-accent-ink">{label}</span>
          <span className="block text-xs text-ink-4">{detail}</span>
        </span>
        <ArrowUpRight aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-ink-4 transition-colors group-hover:text-accent-ink" />
      </Link>
    </li>
  );
}

// ------------------------------------------------------------------ 03 integrity

function Integrity({ ev, row, scope }: { ev: EvidenceItem; row: EvidenceEntry | null; scope: FingerprintScopeName | null }) {
  const p = ev.provenance;
  const prints: Fact[] = [];
  if (p?.evidence_fingerprint) {
    prints.push({
      label: "Evidence fingerprint",
      hint: "SHA-256 over the mission, every frame with its correlation, and all telemetry, stored with the analysis",
      value: <Hash value={p.evidence_fingerprint} />,
    });
  }
  if (p?.config_fingerprint) {
    prints.push({ label: "Settings fingerprint", hint: "SHA-256 of the analysis settings", value: <Hash value={p.config_fingerprint} /> });
  }
  if (p?.analysis_version !== null && p?.analysis_version !== undefined) {
    prints.push({ label: "Analysis", value: `version ${p.analysis_version}` });
  }
  if (row?.analysed_at) prints.push({ label: "Fingerprints stored", value: <span className="font-mono text-xs">{formatUtc(row.analysed_at)}</span> });

  return (
    <Block
      id="integrity"
      index="03"
      title="Fingerprints and integrity"
      subtitle="What the stored fingerprints cover for this record, and what has never been done with them."
    >
      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <div className="panel p-5">
          <p className="label">Integrity states</p>
          {scope ? (
            <IntegrityLadder steps={integritySteps(scope)} className="mt-2" />
          ) : (
            <p className="mt-3 text-sm text-ink-3">Coverage is not available: the registry row of this record could not be read.</p>
          )}
        </div>
        <div className="panel min-w-0 p-5">
          <p className="label mb-4">Stored fingerprints</p>
          {prints.length ? (
            <FactList facts={prints} layout="stacked" />
          ) : (
            <p className="text-sm text-ink-3">
              {ev.kind === "AUDIT"
                ? "A review action is a person's record, not derived evidence: no fingerprint covers it."
                : "No analysis is stored for this mission, so no fingerprint covers its records."}
            </p>
          )}
          {scope ? <p className="mt-5 border-t border-line pt-4 text-xs leading-relaxed text-ink-3">{INTEGRITY[scope].detail}</p> : null}
        </div>
      </div>
      <ul className="mt-5 space-y-2 text-xs leading-relaxed text-ink-3">
        <li>No record has a fingerprint of its own. The two above belong to the mission analysis (gap G13).</li>
        <li>
          Fingerprints are compared only when an operator re-runs the analysis (identical: unchanged; different: refused). No
          read-only check exists, so nothing here is reported as checked or verified (proposed as G15).
        </li>
        {ev.kind === "INCIDENT" ? (
          <li>
            The case file shows a dossier fingerprint. It is computed from the dossier each time it is read and is never stored,
            so it cannot show that anything stayed unchanged.
          </li>
        ) : null}
      </ul>
    </Block>
  );
}

function Hash({ value }: { value: string }) {
  return (
    <span className="block font-mono text-[0.6875rem] leading-relaxed [overflow-wrap:anywhere] text-ink-2 select-all">
      <span className="text-ink-4">sha256 </span>
      {value}
    </span>
  );
}

// ------------------------------------------------------------------ 04 recorded handling

interface HandlingEvent {
  at: string | null;
  who: string;
  what: ReactNode;
  detail?: ReactNode;
  system: boolean;
}

function Handling({
  ev,
  row,
  review,
  incidentId,
}: {
  ev: EvidenceItem;
  row: EvidenceEntry | null;
  review: ApiResult<Review> | null;
  incidentId: string | null;
}) {
  const events: HandlingEvent[] = [];
  const output = row?.fingerprint_scope === "ANALYSIS_OUTPUT" || ["DETECTION", "RULE_HIT", "INCIDENT", "NOTIFICATION"].includes(ev.kind);
  if (row?.recorded_at && ev.kind !== "AUDIT") {
    events.push({
      at: row.recorded_at,
      who: "AEGIS",
      system: true,
      what: output ? `Produced by the mission analysis (version ${row.analysis_version ?? "?"})` : `Stored by AEGIS on import`,
      detail: output ? "The time the analysis was stored." : "The record's creation time in the database.",
    });
  }
  if (row?.analysed_at && !output) {
    events.push({
      at: row.analysed_at,
      who: "AEGIS",
      system: true,
      what: `Read by the mission analysis (version ${row.analysis_version ?? "?"})`,
      detail: "The analysis that fingerprinted this record's mission.",
    });
  }
  if (ev.kind === "AUDIT") {
    const a = auditEvent(ev);
    events.push({
      at: text(a.created_at),
      who: text(a.actor) ?? "an unnamed reviewer",
      system: false,
      what: `${(text(a.action) ?? "Review action").replaceAll("_", " ").toLowerCase()} on ${text(a.incident_reference) ?? "an incident"}`,
      detail: text(a.detail),
    });
  }
  if (review?.ok && ev.kind !== "AUDIT") {
    for (const a of review.data.audit) {
      events.push({
        at: a.created_at,
        who: a.actor,
        system: false,
        what: (
          <>
            {a.action.replaceAll("_", " ").toLowerCase()} on {review.data.incident_id}
            {a.from_status || a.to_status ? (
              <span className="ml-2 inline-flex items-center gap-1.5 align-middle">
                {a.from_status ? <ReviewBadge status={a.from_status} /> : null}
                {a.to_status ? (
                  <>
                    <span aria-hidden="true" className="text-ink-4">
                      →
                    </span>
                    <ReviewBadge status={a.to_status} />
                  </>
                ) : null}
              </span>
            ) : null}
          </>
        ),
        detail: (
          <>
            {a.detail ? <span className="block">{a.detail}</span> : null}
            <Link href={evidenceHref(a.audit_id)} className="font-mono text-[0.6875rem] text-accent-ink hover:text-accent-hover">
              {a.audit_id}
            </Link>
          </>
        ),
      });
    }
  }
  events.sort((a, b) => (a.at && b.at ? Date.parse(a.at) - Date.parse(b.at) : a.at ? -1 : 1));

  return (
    <Block
      id="handling"
      index="04"
      title="Recorded handling"
      subtitle="The system times and review actions AEGIS actually stored for this record, oldest first."
    >
      <div role="note" className="mb-6 rounded-[var(--radius-panel)] border border-line-strong border-dashed px-5 py-4 text-sm">
        <p className="font-medium text-ink">No chain of custody is modelled.</p>
        <p className="mt-1 text-ink-3">
          AEGIS records no importer, handler or transfer for any record (gap G14). What follows are the only stored handling
          events; they are not a custody chain and nothing between them is implied.
        </p>
      </div>
      {events.length ? (
        <ol className="relative ml-1.5 border-l border-line pl-6" aria-label="Recorded handling events">
          {events.map((e, i) => (
            <li key={i} className="relative pb-6 last:pb-0">
              <span
                aria-hidden="true"
                className={cn(
                  "absolute top-1.5 -left-[1.82rem] size-2.5 rotate-45 rounded-[1px] border",
                  e.system ? "border-line-strong bg-surface-3" : "border-accent bg-accent/30",
                )}
              />
              <p className="font-mono text-xs text-ink-3">{e.at ? formatUtc(e.at) : "time not stored"}</p>
              <p className="mt-1 text-sm text-ink">{e.what}</p>
              <p className="mt-1 text-xs text-ink-3">
                {e.system ? "System · written by AEGIS" : <>By {e.who} · a person&apos;s recorded review action</>}
              </p>
              {e.detail ? <div className="mt-1 text-xs text-ink-2">{e.detail}</div> : null}
            </li>
          ))}
        </ol>
      ) : (
        <p className="text-sm text-ink-3">No stored time is available for this record.</p>
      )}
      <div className="mt-6 text-xs text-ink-3">
        {incidentId ? (
          review === null ? null : !review.ok ? (
            <p role="status" className="text-attention">
              The review of {incidentId} could not be read ({review.message}); its review actions are not shown.
            </p>
          ) : review.data.audit.length === 0 && ev.kind !== "AUDIT" ? (
            <p className="flex flex-wrap items-center gap-2">
              No review action is recorded for incident <span className="font-mono">{incidentId}</span>; its review status is
              <ReviewBadge status={review.data.status} />
            </p>
          ) : null
        ) : ev.kind !== "AUDIT" ? (
          <p>Review actions are recorded per incident; this record belongs to none.</p>
        ) : null}
      </div>
    </Block>
  );
}

// ------------------------------------------------------------------ 05 media

function Media({ ev }: { ev: EvidenceItem }) {
  const ref = imageReferenceOf(ev.kind, ev.record);
  return (
    <Block id="media" index="05" title="Media" subtitle="Images and video stored with this record.">
      <div className="panel flex items-start gap-4 p-5 text-sm">
        <span aria-hidden="true" className="mt-1 size-2 shrink-0 rotate-45 rounded-[1px] border border-dashed border-offline" />
        <div className="min-w-0">
          {ref === undefined ? (
            <p className="text-ink-2">Records of this kind carry no media. Frames are the only records that can name an image.</p>
          ) : ref === null ? (
            <>
              <p className="font-medium text-ink">No image stored.</p>
              <p className="mt-1 text-ink-3">
                AEGIS holds this frame as its text description only (quoted in the stored record above). No camera image or video
                was imported.
              </p>
            </>
          ) : (
            <>
              <p className="font-medium text-ink">An image is named but not held.</p>
              <p className="mt-1 text-ink-3">
                The frame names <span className="font-mono [overflow-wrap:anywhere] text-ink-2">{ref}</span>. AEGIS does not store or
                serve image files, so it is not shown (gap G7).
              </p>
            </>
          )}
        </div>
      </div>
    </Block>
  );
}

// ------------------------------------------------------------------ 06 provenance

function ProvenanceSection({ ev }: { ev: EvidenceItem }) {
  const p = ev.provenance;
  const limitations = Array.isArray(ev.record.limitations) ? ev.record.limitations.filter((l): l is string => typeof l === "string") : [];
  const facts: Fact[] = p
    ? [
        { label: "Data source", value: p.source === "SIMULATED" ? <span className="text-simulated">Simulated</span> : "Recorded" },
        { label: "Producer", value: <span className="font-mono text-xs">{p.producer}</span> },
        { label: "Perception", value: p.perception_modality ? `${p.perception_modality.replaceAll("_", " ").toLowerCase()}` : "—" },
        { label: "Method", value: p.perception_method ?? "—" },
        { label: "Simulated perception", value: p.simulated_perception ? "yes" : "no" },
        { label: "Analysis version", value: p.analysis_version ?? "not analysed" },
      ]
    : [];
  return (
    <Block id="provenance" index="06" title="Provenance and limitations" subtitle="Where this record comes from and what it cannot show.">
      {p ? (
        <div className="panel p-5">
          <FactList facts={facts} layout="stacked" className="grid-cols-2 gap-x-8 sm:grid-cols-3" />
        </div>
      ) : (
        <p className="panel p-5 text-sm text-ink-2">
          No provenance is served for this record: a review action is a person&apos;s record, not derived evidence.
        </p>
      )}
      <ul className="mt-5 space-y-2 text-sm text-ink-2">
        {limitations.map((l) => (
          <li key={l} className="flex gap-3">
            <span aria-hidden="true" className="mt-2 size-1 shrink-0 rounded-full bg-ink-4" />
            {l}
          </li>
        ))}
        {LAB_LIMITATIONS[ev.kind].map((l) => (
          <li key={l} className="flex gap-3">
            <span aria-hidden="true" className="mt-2 size-1 shrink-0 rounded-full bg-ink-4" />
            {l}
          </li>
        ))}
      </ul>
    </Block>
  );
}

const COMMON = "Shown as stored; nothing is interpolated, re-scored or completed.";
const LAB_LIMITATIONS: Record<EvidenceKindName, string[]> = {
  MISSION: ["A mission record describes an import, not a live flight: no drone, camera or stream is connected.", COMMON],
  FRAME: ["A frame is stored text written by its source, not an image; detections were read from that text.", COMMON],
  TELEMETRY: ["Telemetry is as logged; a field the drone did not report is empty, never estimated.", COMMON],
  DETECTION: ["Detected by keyword reading of the frame description, not by computer vision or a language model.", COMMON],
  RULE_HIT: ["A deterministic rule fired on stored facts; the rule hit is not a confirmed event.", COMMON],
  INCIDENT: ["An incident groups rule hits; it is not a confirmed event until a person reviews it.", COMMON],
  NOTIFICATION: ["A notification was recorded by the analysis; AEGIS stores no delivery receipt.", COMMON],
  AUDIT: ["A review action records what a person did, under the name recorded with it.", COMMON],
};

// ------------------------------------------------------------------ index (aside)

const SECTIONS = [
  ["record", "Stored record"],
  ["relationships", "Relationships"],
  ["integrity", "Fingerprints and integrity"],
  ["handling", "Recorded handling"],
  ["media", "Media"],
  ["provenance", "Provenance and limitations"],
] as const;

function ExaminationIndex({ ev, scope }: { ev: EvidenceItem; scope: FingerprintScopeName | null }) {
  return (
    <aside className="max-lg:hidden" aria-label="Examination">
      <div className="sticky top-24 flex flex-col gap-6">
        <nav aria-label="Sections of this examination">
          <p className="label mb-3">Examination</p>
          <ol className="flex flex-col gap-0.5 text-sm">
            {SECTIONS.map(([id, label], i) => (
              <li key={id}>
                <a
                  href={`#${id}`}
                  className="flex items-baseline gap-3 rounded-[var(--radius-control)] px-2 py-1.5 text-ink-3 transition-colors hover:bg-white/[0.03] hover:text-ink"
                >
                  <span className="font-mono text-[0.6875rem] text-ink-4">{String(i + 1).padStart(2, "0")}</span>
                  {label}
                </a>
              </li>
            ))}
          </ol>
        </nav>
        <div className="border-t border-line pt-5">
          <p className="label mb-3">Integrity</p>
          {scope ? <IntegrityMark scope={scope} /> : <p className="text-xs text-ink-3">not available</p>}
          <p className="mt-2 text-xs leading-relaxed text-ink-4">Never shown as checked or verified: no check exists.</p>
        </div>
        <div className="border-t border-line pt-5">
          <p className="label mb-3">Find related</p>
          <ul className="flex flex-col gap-2 text-sm">
            {ev.mission_id ? (
              <li>
                <TextLink href={registryHref({ ...EMPTY_EVIDENCE_SEARCH, mission: ev.mission_id })}>All evidence of this mission</TextLink>
              </li>
            ) : null}
            <li>
              <TextLink href={registryHref({ ...EMPTY_EVIDENCE_SEARCH, kinds: [ev.kind] })}>
                Every {KIND_LABEL[ev.kind].toLowerCase()} record
              </TextLink>
            </li>
          </ul>
        </div>
      </div>
    </aside>
  );
}

function ExaminationSkeleton() {
  return (
    <div aria-busy="true" aria-label="Loading the evidence record">
      <Skeleton className="h-3 w-48" />
      <Skeleton className="mt-4 h-8 w-96 max-w-full" />
      <Skeleton className="mt-4 h-4 w-2/3" />
      <div className="mt-8 grid grid-cols-2 gap-6 border-y border-line py-6 sm:grid-cols-3">
        {[0, 1, 2, 3, 4, 5].map((i) => (
          <div key={i}>
            <Skeleton className="h-3 w-20" />
            <Skeleton className="mt-2 h-4 w-32" />
          </div>
        ))}
      </div>
      <div className="mt-10 space-y-3">
        <Skeleton className="h-6 w-56" />
        <Skeleton className="h-48 w-full" />
      </div>
    </div>
  );
}
