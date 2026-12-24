import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";

import { IntegrityMark, KindTag } from "@/components/evidence/evidence-marks";
import { EvidenceLookup, type MissionOption, RegistryWorkbench } from "@/components/evidence/registry-controls";
import { Reveal, RevealFallback, Workspace } from "@/components/motion";
import { WorkspaceHeader } from "@/components/ui/layout";
import { ProvenanceTags, SeverityMarker } from "@/components/ui/marks";
import { ApiFailureState, EmptyState, Skeleton, TextLink } from "@/components/ui/states";
import {
  EMPTY_EVIDENCE_SEARCH,
  type EvidenceSearch,
  evidenceHref,
  evidenceSearchFromParams,
  frameHref,
  incidentHref,
  isEvidenceSearchFiltered,
  KIND_LABEL,
  missionHref,
  registryHref,
} from "@/lib/evidence";
import { formatSiteTime, formatUtc } from "@/lib/time";
import { getEvidencePage, getEvidenceTotal, getMissions } from "@/server/api/aegis";
import type { EvidenceEntry } from "@/server/api/schemas";

export const metadata: Metadata = { title: "Evidence Laboratory" };

export default function EvidencePage({ searchParams }: PageProps<"/evidence">) {
  return (
    <Workspace>
      <WorkspaceHeader
        eyebrow="Intelligence · Evidence Laboratory"
        title="Evidence registry"
        description="Every record AEGIS has stored, across every mission: missions, frames, telemetry, detections, rule hits, incidents, notifications and review actions. Open one to examine its stored record, relationships, fingerprints and recorded handling."
        aside={<ProvenanceTags kinds={["stored", "deterministic", "read-only"]} />}
      />
      <Suspense
        fallback={
          <RevealFallback>
            <RegistrySkeleton />
          </RevealFallback>
        }
      >
        <Reveal>
          <Registry searchParams={searchParams} />
        </Reveal>
      </Suspense>
    </Workspace>
  );
}

async function Registry({ searchParams }: { searchParams: PageProps<"/evidence">["searchParams"] }) {
  const { search, ignored } = evidenceSearchFromParams(await searchParams);
  const [page, total, missions] = await Promise.all([getEvidencePage(search), getEvidenceTotal(), getMissions()]);

  const options: MissionOption[] = missions.ok ? missions.data.map((m) => ({ id: m.mission_id, name: m.mission_name })) : [];
  const filtered = isEvidenceSearchFiltered(search);

  return (
    <>
      <div className="grid grid-cols-3 gap-x-6 gap-y-8 border-y border-line py-8 sm:gap-x-12 lg:grid-cols-[repeat(3,max-content)_minmax(0,1fr)]">
        <Figure value={total.ok ? total.data.pagination.total_items.toLocaleString("en-GB") : "—"} label="stored records" />
        <Figure
          value={page.ok ? page.data.pagination.total_items.toLocaleString("en-GB") : "—"}
          label={filtered ? "match this search" : "listed below, newest first"}
        />
        <Figure value={missions.ok ? String(missions.data.length) : "—"} label="missions" />
        <EvidenceLookup className="col-span-3 lg:col-span-1 lg:max-w-md lg:justify-self-end lg:self-end" />
      </div>

      <div className="pt-8">
        <RegistryWorkbench
          search={search}
          ignored={ignored}
          missions={options}
          pages={page.ok ? { page: page.data.pagination.page, totalPages: page.data.pagination.total_pages } : null}
        >
          <Results search={search} result={page} storedTotal={total.ok ? total.data.pagination.total_items : null} />
        </RegistryWorkbench>
      </div>

      <p className="mt-10 text-center text-[0.6875rem] leading-relaxed text-ink-4">
        AEGIS · stored records only · listed, filtered and ordered by the API (GET /evidence) · a recorded fingerprint is not a
        verification · nothing here changes a record
      </p>
    </>
  );
}

function Results({
  search,
  result,
  storedTotal,
}: {
  search: EvidenceSearch;
  result: Awaited<ReturnType<typeof getEvidencePage>>;
  storedTotal: number | null;
}) {
  if (!result.ok) {
    if (result.code === "MISSION_NOT_FOUND") {
      return (
        <EmptyState
          title={`Mission ${search.mission} is not stored.`}
          action={<TextLink href={registryHref({ ...search, mission: "", page: 1 })}>Search every mission instead</TextLink>}
        >
          The AEGIS API has no mission with this ID, so it has no evidence to list for it.
        </EmptyState>
      );
    }
    if (result.kind === "invalid_request") {
      return (
        <div role="alert" className="rounded-[var(--radius-panel)] border border-attention/30 px-6 py-5 text-sm">
          <p className="font-medium text-ink">The API did not accept this search.</p>
          <p className="mt-1 text-ink-2">
            {result.code === "INVALID_TIME_RANGE" ? "The end of the time range is before its start." : result.message}
          </p>
          {result.code ? <p className="mt-2 font-mono text-xs text-ink-3">code {result.code}</p> : null}
        </div>
      );
    }
    return <ApiFailureState failure={result} />;
  }

  const { items, pagination } = result.data;
  if (items.length === 0) {
    if (pagination.total_items > 0) {
      return (
        <EmptyState
          title={`There is no page ${pagination.page}.`}
          action={<TextLink href={registryHref({ ...search, page: 1 })}>Go to the first page</TextLink>}
        >
          This search has {pagination.total_pages} page{pagination.total_pages === 1 ? "" : "s"}.
        </EmptyState>
      );
    }
    if (!isEvidenceSearchFiltered(search) && storedTotal === 0) {
      return (
        <EmptyState title="No evidence is stored yet." action={<TextLink href="/system">Check the platform</TextLink>}>
          Evidence appears when a mission is imported and analysed through the AEGIS API with the operator key. Nothing can be
          created here.
        </EmptyState>
      );
    }
    return (
      <EmptyState
        title="No stored record matches this search."
        action={<TextLink href={registryHref(EMPTY_EVIDENCE_SEARCH)}>Clear the search</TextLink>}
      >
        Text matches the evidence ID or the API&apos;s summary of a record; the place must match exactly. Review actions have no
        site time, so a time range leaves them out.
      </EmptyState>
    );
  }

  const first = (pagination.page - 1) * pagination.page_size + 1;
  return (
    <>
      <p className="pb-4 text-xs text-ink-3" aria-live="polite">
        {first}–{first + items.length - 1} of {pagination.total_items.toLocaleString("en-GB")} · most recent site time first ·
        review actions last
      </p>
      <div className="panel overflow-hidden">
        <table className="w-full table-fixed border-collapse text-left text-sm">
          <caption className="sr-only">Evidence registry</caption>
          <thead className="max-md:hidden">
            <tr className="border-b border-line text-[0.6875rem] tracking-[0.12em] text-ink-3 uppercase">
              <th scope="col" className="w-[15rem] px-5 py-3.5 font-medium lg:w-[17rem]">
                Evidence
              </th>
              <th scope="col" className="px-5 py-3.5 font-medium">
                Record
              </th>
              <th scope="col" className="hidden w-[13rem] px-5 py-3.5 font-medium xl:table-cell">
                Occurred · recorded
              </th>
              <th scope="col" className="w-[12rem] px-5 py-3.5 font-medium">
                Integrity
              </th>
            </tr>
          </thead>
          <tbody>
            {items.map((e) => (
              <EntryRow key={e.evidence_id} entry={e} />
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

function EntryRow({ entry: e }: { entry: EvidenceEntry }) {
  return (
    <tr className="border-b border-line/70 transition-colors duration-150 last:border-0 hover:bg-white/[0.025] focus-within:bg-white/[0.03] max-md:block max-md:px-4 max-md:py-4">
      <td className="px-5 py-4 align-top max-md:block max-md:p-0">
        <Link
          href={evidenceHref(e.evidence_id)}
          transitionTypes={["nav-forward"]}
          className="font-mono text-xs font-medium [overflow-wrap:anywhere] text-accent-ink transition-colors hover:text-accent-hover"
          aria-label={`Examine ${KIND_LABEL[e.kind].toLowerCase()} ${e.evidence_id}`}
        >
          {e.evidence_id}
        </Link>
        <div className="mt-1.5 flex flex-wrap items-center gap-2">
          <KindTag kind={e.kind} />
          {e.source === "SIMULATED" ? <span className="text-[0.6875rem] text-simulated">Simulated</span> : null}
          {e.source === "RECORDED" ? <span className="text-[0.6875rem] text-ink-3">Recorded</span> : null}
        </div>
      </td>
      <td className="min-w-0 px-5 py-4 align-top max-md:mt-3 max-md:block max-md:p-0">
        <p className="line-clamp-2 text-sm text-ink [overflow-wrap:anywhere]">{e.summary}</p>
        <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-ink-3">
          {e.level ? <SeverityMarker level={e.level} /> : null}
          <span>{e.location ?? "place not reported"}</span>
          <span className="font-mono xl:hidden">
            {e.occurred_at ? `${formatSiteTime(e.occurred_at, { year: true })} site` : `${formatUtc(e.recorded_at)} recorded`}
          </span>
        </div>
        <Relations entry={e} />
      </td>
      <td className="hidden px-5 py-4 align-top xl:table-cell">
        <div className="font-mono text-xs whitespace-nowrap text-ink-2">
          {e.occurred_at ? formatSiteTime(e.occurred_at, { year: true }) : <span className="text-ink-4">no site time</span>}
        </div>
        <div className="mt-1 font-mono text-[0.6875rem] whitespace-nowrap text-ink-4" title="When AEGIS stored the record (UTC)">
          {formatUtc(e.recorded_at)}
        </div>
      </td>
      <td className="px-5 py-4 align-top max-md:mt-3 max-md:block max-md:p-0">
        <IntegrityMark scope={e.fingerprint_scope} />
        <div className="mt-1 text-[0.6875rem] text-ink-4">
          {e.analysis_version !== null ? `analysis v${e.analysis_version}` : "mission not analysed"}
        </div>
      </td>
    </tr>
  );
}

/** Links from a row to the records it belongs to, in other workspaces. */
function Relations({ entry: e }: { entry: EvidenceEntry }) {
  const links: { href: string; label: string; id: string }[] = [];
  if (e.mission_id && e.kind !== "MISSION") links.push({ href: missionHref(e.mission_id), label: "Mission", id: e.mission_id });
  if (e.frame_id && e.mission_id && e.kind !== "FRAME") links.push({ href: frameHref(e.mission_id, e.frame_id), label: "Frame", id: e.frame_id });
  if (e.incident_id) links.push({ href: incidentHref(e.incident_id), label: e.kind === "INCIDENT" ? "Case file" : "Incident", id: e.incident_id });
  if (e.kind === "MISSION") links.push({ href: missionHref(e.evidence_id), label: "Mission record", id: "" });
  if (e.kind === "FRAME" && e.mission_id) links.push({ href: frameHref(e.mission_id, e.evidence_id), label: "Frame inspector", id: "" });
  if (!links.length) return null;
  return (
    <ul aria-label="Related records" className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs">
      {links.map((l) => (
        <li key={l.href} className="min-w-0">
          <Link href={l.href} className="text-ink-3 transition-colors hover:text-accent-ink">
            {l.label}
            {l.id ? <span className="ml-1 font-mono text-ink-4 [overflow-wrap:anywhere]">{shortId(l.id, e.mission_id)}</span> : null}
          </Link>
        </li>
      ))}
    </ul>
  );
}

/** A related ID without its mission prefix when the row already names the mission. */
function shortId(id: string, missionId: string | null): string {
  return missionId && id !== missionId && id.startsWith(`${missionId}-`) ? id.slice(missionId.length + 1) : id;
}

function Figure({ value, label }: { value: string; label: string }) {
  return (
    <div className="min-w-0">
      <div className="text-2xl font-semibold tracking-tight tabular-nums sm:text-3xl md:text-4xl">{value}</div>
      <div className="mt-1.5 text-xs text-ink-3">{label}</div>
    </div>
  );
}

function RegistrySkeleton() {
  return (
    <div aria-busy="true" aria-label="Loading the evidence registry">
      <div className="grid grid-cols-3 gap-12 border-y border-line py-8 lg:grid-cols-4">
        {[0, 1, 2].map((i) => (
          <div key={i}>
            <Skeleton className="h-9 w-20" />
            <Skeleton className="mt-3 h-3 w-28" />
          </div>
        ))}
      </div>
      <div className="flex flex-wrap gap-3 py-8">
        <Skeleton className="h-10 w-80" />
        <Skeleton className="h-10 w-56" />
        <Skeleton className="h-10 w-40" />
      </div>
      <div className="panel overflow-hidden">
        {Array.from({ length: 10 }, (_, i) => (
          <div key={i} className="flex items-center gap-8 border-b border-line/70 px-5 py-5">
            <Skeleton className="h-3 w-40" />
            <div className="flex-1">
              <Skeleton className="h-4 w-2/3" />
              <Skeleton className="mt-2 h-3 w-48" />
            </div>
            <Skeleton className="h-3 w-28" />
          </div>
        ))}
      </div>
    </div>
  );
}
