"use client";

import { ChevronLeft, ChevronRight, Search, TriangleAlert, X } from "lucide-react";
import { MotionConfig } from "motion/react";
import { usePathname, useRouter } from "next/navigation";
import { type FormEvent, type ReactNode, useMemo, useState, useTransition } from "react";

import { FlightTelemetry } from "@/components/command/flight";
import { MissionLog } from "@/components/command/mission-log";
import { PatrolPicture } from "@/components/command/patrol";
import { Provenance } from "@/components/command/provenance";
import { FrameButton, FrameInspector } from "@/components/evidence/frame-inspector";
import { Drawer } from "@/components/ui/drawer";
import { CORRELATION_TONE, IdRef, StateDot } from "@/components/ui/marks";
import { Tabs } from "@/components/ui/tabs";
import { cn } from "@/lib/cn";
import { type CommandData, type CommandFilter, DEFAULT_FILTER, frameLevels, zoneSummaries } from "@/lib/command";
import { EMPTY_FRAME_SEARCH, type FrameSearch, frameSearchToParams, isFrameSearchFiltered } from "@/lib/missions";
import { compareSiteTime, formatSiteTime } from "@/lib/time";
import type { ApiFailureKind } from "@/server/api/client";
import type { CorrelatedFrame, FrameEvidence, MissionAnalysis } from "@/server/api/schemas";

/**
 * A failed read as the browser sees it: the kind and the API's own message and code, and the full
 * failure state already rendered on the server (its copy names server settings, which never ship
 * in browser code).
 */
export interface BrowserFailure {
  ok: false;
  kind: ApiFailureKind;
  message: string;
  code: string | null;
  view: ReactNode;
}

export type FramesResult = { ok: true; items: CorrelatedFrame[]; page: number; totalPages: number; totalItems: number } | BrowserFailure;
export type EvidenceResult = { id: string; result: { ok: true; data: FrameEvidence } | BrowserFailure };

function Skeleton({ className }: { className?: string }) {
  return <div aria-hidden="true" className={cn("skeleton h-4", className)} />;
}

/**
 * One stored mission as a record: overview, patrol and flight, frames (searched by the API),
 * telemetry, events and analysis provenance, in tabs kept in the URL hash. Any frame opens the
 * inspector, addressed by `?frame=` so it can be linked to; its evidence is read on the server from
 * GET /frames/{id}/evidence. Nothing here writes: starting, closing or correlating a mission are
 * operator-only API calls.
 */
export function MissionRecord({
  missionId,
  simulated,
  data,
  analysis,
  overview,
  frames,
  search,
  ignored,
  places,
  frameId,
  evidence,
}: {
  missionId: string;
  simulated: boolean;
  data: CommandData;
  analysis: MissionAnalysis | null;
  /** The overview tab, rendered on the server. */
  overview: ReactNode;
  frames: FramesResult;
  search: FrameSearch;
  ignored: string[];
  places: string[];
  frameId: string | null;
  evidence: EvidenceResult | null;
}) {
  const router = useRouter();
  const pathname = usePathname();
  const [pending, startTransition] = useTransition();

  /** Replaces the query (and keeps or sets the tab) without scrolling; the server reads the new view. */
  const navigate = (params: URLSearchParams, hash = window.location.hash) => {
    const query = params.toString();
    startTransition(() => router.replace(`${pathname}${query ? `?${query}` : ""}${hash}`, { scroll: false }));
  };

  // The inspector opens at once; its evidence arrives with the server's answer for `?frame=`.
  const [shown, setShown] = useState<string | null>(frameId);
  const [seen, setSeen] = useState<string | null>(frameId);
  if (frameId !== seen) {
    setSeen(frameId);
    setShown(frameId);
  }
  const openFrame = (id: string) => {
    setShown(id);
    const params = new URLSearchParams(window.location.search);
    params.set("frame", id);
    navigate(params);
  };
  const closeFrame = () => {
    setShown(null);
    const params = new URLSearchParams(window.location.search);
    params.delete("frame");
    navigate(params);
  };

  const [filter, setFilter] = useState<CommandFilter>(DEFAULT_FILTER);
  const levels = useMemo(() => frameLevels(data.hits), [data.hits]);
  const zones = useMemo(() => zoneSummaries(data), [data]);
  const toggleZone = (zone: string) =>
    setFilter((f) => ({ ...f, zones: f.zones.includes(zone) ? f.zones.filter((z) => z !== zone) : [...f.zones, zone] }));

  const items = [
    { value: "overview", label: "Overview", content: overview },
    {
      value: "patrol-flight",
      label: "Patrol & flight",
      content: (
        <div className="flex flex-col gap-(--space-section)">
          <PatrolPicture
            data={data}
            filter={filter}
            levels={levels}
            zones={zones}
            missionId={missionId}
            onFrame={openFrame}
            onToggleZone={toggleZone}
            index={null}
          />
          <FlightTelemetry data={data} index={null} />
        </div>
      ),
    },
    {
      value: "frames",
      label: "Frames",
      count: data.frames.length,
      content: (
        <FrameLedger
          frames={frames}
          search={search}
          ignored={ignored}
          places={places}
          pending={pending}
          onFrame={openFrame}
          onSearch={(next) => navigate(frameSearchToParams(next, new URLSearchParams(window.location.search)), "#frames")}
        />
      ),
    },
    { value: "telemetry", label: "Telemetry", count: data.telemetry.length, content: <TelemetryLedger data={data} /> },
    { value: "events", label: "Events", count: data.events.length, content: <MissionLog data={data} onFrame={openFrame} index={null} /> },
    { value: "analysis", label: "Analysis", content: <Provenance analysis={analysis} simulated={simulated} index={null} /> },
  ];

  return (
    <MotionConfig reducedMotion="user">
      <Tabs items={items} label="Mission record" />
      <FrameDrawer data={data} shown={shown} evidence={evidence} onClose={closeFrame} onFrame={openFrame} />
    </MotionConfig>
  );
}

// ------------------------------------------------------------------ frames

function FrameLedger({
  frames,
  search,
  ignored,
  places,
  pending,
  onFrame,
  onSearch,
}: {
  frames: FramesResult;
  search: FrameSearch;
  ignored: string[];
  places: string[];
  pending: boolean;
  onFrame: (id: string) => void;
  onSearch: (search: FrameSearch) => void;
}) {
  return (
    <div>
      <FrameSearchForm key={JSON.stringify(search)} search={search} places={places} onSearch={onSearch} />
      {ignored.length ? (
        <p role="status" className="mb-6 flex gap-2 text-sm text-attention">
          <TriangleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
          Part of the address was not used: {ignored.join("; ")}.
        </p>
      ) : null}

      {!frames.ok ? (
        frames.kind === "invalid_request" ? (
          <div role="alert" className="rounded-[var(--radius-panel)] border border-attention/30 px-6 py-5 text-sm">
            <p className="font-medium text-ink">The API did not accept this search.</p>
            <p className="mt-1 text-ink-2">{frames.message}</p>
            {frames.code ? <p className="mt-2 font-mono text-xs text-ink-3">code {frames.code}</p> : null}
          </div>
        ) : (
          frames.view
        )
      ) : (
        <div aria-busy={pending} className={cn("transition-opacity duration-200", pending && "opacity-60")}>
          <p className="pb-4 text-xs text-ink-3" aria-live="polite">
            {frames.totalItems} frame{frames.totalItems === 1 ? "" : "s"}
            {isFrameSearchFiltered(search) ? " match" : ""} · in time order · page {frames.totalPages ? frames.page : 0} of{" "}
            {frames.totalPages}
          </p>
          {frames.items.length === 0 ? (
            <div className="rounded-[var(--radius-panel)] border border-dashed border-line-strong px-8 py-12">
              <p className="text-lg font-medium text-ink">
                {isFrameSearchFiltered(search) ? "No stored frame matches this search." : "No frames are stored for this mission."}
              </p>
              {isFrameSearchFiltered(search) ? (
                <p className="mt-2 text-sm text-ink-2">Search matches stored description text; widen the time range or clear the place.</p>
              ) : null}
            </div>
          ) : (
            <ol className="panel divide-y divide-line/70 overflow-hidden" aria-label="Frames">
              {frames.items.map((f) => (
                <FrameRow key={f.frame_id} frame={f} onFrame={onFrame} />
              ))}
            </ol>
          )}
          {frames.totalPages > 1 ? (
            <nav className="mt-5 flex items-center justify-between gap-4" aria-label="Frame pages">
              <button
                type="button"
                className="btn btn-secondary !h-9 text-xs"
                disabled={frames.page <= 1 || pending}
                onClick={() => onSearch({ ...search, page: frames.page - 1 })}
              >
                <ChevronLeft aria-hidden="true" className="size-4" /> Earlier
              </button>
              <span className="font-mono text-xs text-ink-3">
                {frames.page} / {frames.totalPages}
              </span>
              <button
                type="button"
                className="btn btn-secondary !h-9 text-xs"
                disabled={frames.page >= frames.totalPages || pending}
                onClick={() => onSearch({ ...search, page: frames.page + 1 })}
              >
                Later <ChevronRight aria-hidden="true" className="size-4" />
              </button>
            </nav>
          ) : null}
        </div>
      )}
      <p className="mt-6 text-xs leading-relaxed text-ink-4">
        Search is a plain-text match over each frame&apos;s stored description, applied by the API. It is not object detection or
        semantic search. Correlation is the stored match between a frame and the telemetry record nearest in time.
      </p>
    </div>
  );
}

function FrameSearchForm({ search, places, onSearch }: { search: FrameSearch; places: string[]; onSearch: (s: FrameSearch) => void }) {
  const [draft, setDraft] = useState<FrameSearch>(search);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    onSearch({ ...draft, q: draft.q.trim(), page: 1 });
  };
  return (
    <form role="search" aria-label="Search frames" onSubmit={submit} className="mb-8 grid gap-3 sm:grid-cols-2 xl:grid-cols-[minmax(0,1fr)_12rem_13rem_13rem_auto]">
      <label className="flex flex-col gap-1 sm:col-span-2 xl:col-span-1">
        <span className="label">Description text</span>
        <span className="relative">
          <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-ink-3" aria-hidden="true" />
          <input
          type="search"
          name="q"
          value={draft.q}
          maxLength={200}
          onChange={(e) => setDraft({ ...draft, q: e.target.value })}
          placeholder="Text in the description"
          className="field w-full pl-9"
          />
        </span>
      </label>
      <label className="flex flex-col gap-1 sm:col-span-2 xl:col-span-1">
        <span className="label">Place</span>
        <select className="field w-full" value={draft.location} onChange={(e) => setDraft({ ...draft, location: e.target.value })}>
          <option value="">Every place</option>
          {places.map((p) => (
            <option key={p} value={p}>
              {p}
            </option>
          ))}
          {draft.location && !places.includes(draft.location) ? <option value={draft.location}>{draft.location}</option> : null}
        </select>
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
      <div className="flex items-end gap-2 sm:col-span-2 xl:col-span-1">
        <button type="submit" className="btn btn-primary">
          Search
        </button>
        {isFrameSearchFiltered(search) ? (
          <button
            type="button"
            onClick={() => onSearch(EMPTY_FRAME_SEARCH)}
            className="inline-flex h-10 items-center gap-1.5 rounded-[var(--radius-control)] px-3 text-sm text-accent-ink hover:text-accent-hover"
          >
            <X className="size-4" aria-hidden="true" /> Clear
          </button>
        ) : null}
      </div>
    </form>
  );
}

function FrameRow({ frame: f, onFrame }: { frame: CorrelatedFrame; onFrame: (id: string) => void }) {
  const c = f.correlation;
  return (
    <li className="grid gap-x-6 gap-y-2 px-5 py-4 md:grid-cols-[13rem_minmax(0,1fr)_12rem]">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 md:flex-col md:items-start">
        <FrameButton id={f.frame_id} onFrame={onFrame} className="text-xs" />
        <span className="font-mono text-xs text-ink-3">
          {formatSiteTime(f.timestamp)} · #{f.frame_number}
        </span>
      </div>
      <div className="min-w-0">
        <p className="text-xs text-ink-3">{f.location_id ?? "place not reported"}</p>
        <p className="mt-1 line-clamp-2 text-sm text-ink-2">{f.description}</p>
      </div>
      <div className="text-xs">
        {c ? (
          <>
            <span className="flex items-center gap-2 text-ink-2">
              <StateDot tone={CORRELATION_TONE[c.quality]} />
              <span className="font-medium text-ink">{c.quality.toLowerCase()}</span>
              {c.time_difference_seconds !== null ? <span className="font-mono text-ink-3">Δ {c.time_difference_seconds} s</span> : null}
            </span>
            {c.location_conflict ? <span className="mt-1 block text-attention">place conflicts with telemetry</span> : null}
          </>
        ) : (
          <span className="flex items-center gap-2 text-ink-3">
            <StateDot tone="offline" />
            not correlated
          </span>
        )}
      </div>
    </li>
  );
}

// ------------------------------------------------------------------ telemetry

const TELEMETRY_PAGE = 60;

function TelemetryLedger({ data }: { data: CommandData }) {
  const [all, setAll] = useState(false);
  const rows = useMemo(
    () => [...data.telemetry].sort((a, b) => compareSiteTime(a.timestamp, b.timestamp) || a.sequence - b.sequence),
    [data.telemetry],
  );
  if (rows.length === 0) {
    return (
      <div className="rounded-[var(--radius-panel)] border border-dashed border-line-strong px-8 py-12">
        <p className="text-lg font-medium text-ink">No telemetry is stored for this mission.</p>
        <p className="mt-2 text-sm text-ink-2">Frames can still be read; they cannot be matched to a logged position.</p>
      </div>
    );
  }
  const missing = rows.filter((r) => r.missing_fields.length).length;
  const visible = all ? rows : rows.slice(0, TELEMETRY_PAGE);
  const num = (v: number | null, unit: string) => (v === null ? <span className="text-ink-4">—</span> : `${v}${unit}`);
  return (
    <div>
      <dl className="mb-6 grid grid-cols-2 gap-px overflow-hidden rounded-lg border border-line bg-line sm:grid-cols-4">
        {[
          { label: "Records", value: String(rows.length) },
          { label: "With missing fields", value: String(missing) },
          { label: "First (site)", value: formatSiteTime(rows[0]!.timestamp) },
          { label: "Last (site)", value: formatSiteTime(rows.at(-1)!.timestamp) },
        ].map(({ label, value }) => (
          <div key={label} className="bg-canvas px-5 py-3">
            <dt className="label">{label}</dt>
            <dd className="mt-1 truncate font-mono text-sm text-ink">{value}</dd>
          </div>
        ))}
      </dl>
      <div className="panel overflow-hidden">
        <table className="w-full border-collapse text-left text-sm max-md:hidden">
          <caption className="sr-only">Telemetry records as logged</caption>
          <thead>
            <tr className="border-b border-line text-[0.6875rem] tracking-[0.12em] text-ink-3 uppercase">
              <th scope="col" className="px-4 py-3 font-medium">Record</th>
              <th scope="col" className="px-4 py-3 font-medium">Time (site)</th>
              <th scope="col" className="px-4 py-3 font-medium">Place</th>
              <th scope="col" className="hidden px-4 py-3 font-medium xl:table-cell">Position</th>
              <th scope="col" className="px-4 py-3 text-right font-medium">Alt.</th>
              <th scope="col" className="px-4 py-3 text-right font-medium">Battery</th>
              <th scope="col" className="hidden px-4 py-3 text-right font-medium lg:table-cell">Speed</th>
              <th scope="col" className="hidden px-4 py-3 text-right font-medium lg:table-cell">Heading</th>
            </tr>
          </thead>
          <tbody className="font-mono text-xs text-ink-2">
            {visible.map((t) => (
              <tr key={t.telemetry_id} className="border-b border-line/60 last:border-0">
                <td className="px-4 py-2.5">
                  <IdRef id={t.telemetry_id} kind="telemetry" />
                  {t.missing_fields.length ? (
                    <span className="mt-1 block font-sans text-[0.6875rem] text-attention">missing {t.missing_fields.join(", ")}</span>
                  ) : null}
                </td>
                <td className="px-4 py-2.5 whitespace-nowrap">{formatSiteTime(t.timestamp)}</td>
                <td className="px-4 py-2.5 font-sans">{t.location_id ?? <span className="text-ink-4">—</span>}</td>
                <td className="hidden px-4 py-2.5 xl:table-cell">
                  {t.latitude !== null && t.longitude !== null ? `${t.latitude}, ${t.longitude}` : <span className="text-ink-4">—</span>}
                </td>
                <td className="px-4 py-2.5 text-right tabular-nums">{num(t.altitude_m, " m")}</td>
                <td className="px-4 py-2.5 text-right tabular-nums">{num(t.battery_pct, " %")}</td>
                <td className="hidden px-4 py-2.5 text-right tabular-nums lg:table-cell">{num(t.speed_mps, " m/s")}</td>
                <td className="hidden px-4 py-2.5 text-right tabular-nums lg:table-cell">{num(t.heading_deg, "°")}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <ol className="divide-y divide-line/60 md:hidden" aria-label="Telemetry records as logged">
          {visible.map((t) => (
            <li key={t.telemetry_id} className="px-4 py-3 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <IdRef id={t.telemetry_id} kind="telemetry" />
                <span className="font-mono text-ink-3">{formatSiteTime(t.timestamp)}</span>
              </div>
              <p className="mt-1.5 text-ink-2">
                {t.location_id ?? "place not logged"} · alt. {num(t.altitude_m, " m")} · battery {num(t.battery_pct, " %")}
              </p>
              {t.missing_fields.length ? <p className="mt-1 text-attention">missing {t.missing_fields.join(", ")}</p> : null}
            </li>
          ))}
        </ol>
      </div>
      {rows.length > TELEMETRY_PAGE ? (
        <button type="button" className="btn btn-secondary mt-5 !h-9 text-xs" onClick={() => setAll((v) => !v)}>
          {all ? `Show the first ${TELEMETRY_PAGE}` : `Show all ${rows.length} records`}
        </button>
      ) : null}
      <p className="mt-6 text-xs leading-relaxed text-ink-4">
        Every record as the drone logged it, read from the API. A dash is a field the record does not carry; nothing is filled in.
      </p>
    </div>
  );
}

// ------------------------------------------------------------------ the frame inspector

function FrameDrawer({
  data,
  shown,
  evidence,
  onClose,
  onFrame,
}: {
  data: CommandData;
  shown: string | null;
  evidence: EvidenceResult | null;
  onClose: () => void;
  onFrame: (id: string) => void;
}) {
  const ordered = useMemo(
    () => [...data.frames].sort((a, b) => compareSiteTime(a.timestamp, b.timestamp) || a.frame_number - b.frame_number),
    [data.frames],
  );
  const index = ordered.findIndex((f) => f.frame_id === shown);
  const listed = index >= 0 ? ordered[index]! : null;
  const prev = index > 0 ? ordered[index - 1] : undefined;
  const next = index >= 0 && index < ordered.length - 1 ? ordered[index + 1] : undefined;
  const ready = evidence && evidence.id === shown ? evidence.result : null;
  const frame = ready?.ok ? ready.data.frame : null;
  const time = frame?.timestamp ?? listed?.timestamp;
  const place = frame?.location_id ?? listed?.location_id;

  return (
    <Drawer
      open={shown !== null}
      onOpenChange={(open) => (open ? undefined : onClose())}
      eyebrow="Frame · stored evidence"
      title={<span className="font-mono text-lg break-all">{shown ?? ""}</span>}
      description={time ? `${formatSiteTime(time, { year: true })} site time · ${place ?? "place not reported"}` : undefined}
    >
      {shown ? (
        <div className="space-y-6">
          {ordered.length > 1 ? (
            <div className="flex items-center justify-between gap-3">
              <span className="font-mono text-xs text-ink-3">{index >= 0 ? `${index + 1} of ${ordered.length} in time order` : ""}</span>
              <div className="flex gap-2">
                <button type="button" className="btn btn-secondary !h-8 !px-3 text-xs" disabled={!prev} onClick={() => prev && onFrame(prev.frame_id)}>
                  ← Previous
                </button>
                <button type="button" className="btn btn-secondary !h-8 !px-3 text-xs" disabled={!next} onClick={() => next && onFrame(next.frame_id)}>
                  Next →
                </button>
              </div>
            </div>
          ) : null}
          {!ready ? (
            <div aria-busy="true" aria-label="Reading the frame's evidence" className="space-y-4">
              <Skeleton className="h-4 w-1/2" />
              <Skeleton className="h-4 w-2/3" />
              <Skeleton className="h-4 w-1/3" />
              <Skeleton className="mt-8 h-20 w-full" />
              <Skeleton className="h-4 w-1/2" />
            </div>
          ) : ready.ok ? (
            <FrameInspector
              frame={ready.data.frame}
              hits={ready.data.hits}
              hitsTitle="Rule hits on this frame"
              incidentOfHit={ready.data.incident_of_hit}
              notifications={ready.data.notifications}
            />
          ) : ready.kind === "not_found" || ready.kind === "invalid_request" ? (
            <div className="rounded-[var(--radius-panel)] border border-dashed border-line-strong px-6 py-8">
              <p className="font-medium text-ink">Frame {shown} is not stored.</p>
              <p className="mt-2 text-sm text-ink-2">{ready.message}</p>
            </div>
          ) : (
            ready.view
          )}
        </div>
      ) : null}
    </Drawer>
  );
}
