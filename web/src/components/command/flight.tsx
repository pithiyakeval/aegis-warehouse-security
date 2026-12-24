"use client";

import { motion } from "motion/react";
import { type PointerEvent, useMemo, useState } from "react";

import { Block } from "@/components/command/block";
import { LevelMark } from "@/components/ui/level-mark";
import { LEVEL_TEXT } from "@/components/ui/severity";
import { cn } from "@/lib/cn";
import { type CommandData, nearestPoint, type TelemetryPoint, telemetrySeries } from "@/lib/command";
import { formatSiteSeconds, formatSiteTime, siteAxis, siteSeconds, siteTickLabels } from "@/lib/time";
import { LEVEL_GLYPH } from "@/lib/vocabulary";
import type { IncidentListItem } from "@/server/api/schemas";

const W = 1000; // SVG user units across; lines use non-scaling strokes, marks are HTML
const H = 120;
const PAD_X = 0.02; // a little room at both ends, as a share of the width

interface SeriesSpec {
  key: "battery" | "altitude";
  title: string;
  unit: string;
  colour: string;
  domain: (points: TelemetryPoint[]) => [number, number];
}

const SERIES: SeriesSpec[] = [
  { key: "battery", title: "Battery", unit: "%", colour: "#ddd5c4", domain: () => [0, 100] },
  {
    key: "altitude",
    title: "Altitude",
    unit: "m",
    colour: "#b8996a",
    domain: (points) => {
      const values = points.map((p) => p.altitude).filter((v): v is number => v !== null);
      const top = values.length ? Math.max(...values) : 10;
      return [0, Math.max(10, Math.ceil((top * 1.15) / 10) * 10)];
    },
  },
];

/**
 * Flight telemetry as logged: battery and altitude, two charts on one time axis (never one chart
 * with two scales), with the times incidents were opened. A gap in the record is a gap in the line.
 * Hover (or move along) to read every logged field at that moment; a table view lists them all.
 */
export function FlightTelemetry({ data, index = "05" }: { data: CommandData; index?: string | null }) {
  const [hoverT, setHoverT] = useState<number | null>(null);
  const [table, setTable] = useState(false);
  const series = useMemo(() => telemetrySeries(data.telemetry), [data.telemetry]);
  const axis = useMemo(() => siteAxis(series.map((p) => p.t)), [series]);
  const openings = useMemo(
    () =>
      data.incidents
        .map((i) => ({ incident: i, t: siteSeconds(i.opened_at) }))
        .filter((o): o is { incident: IncidentListItem; t: number } => o.t !== null),
    [data.incidents],
  );

  if (!axis || series.length === 0) {
    return (
      <Block id="flight" index={index ?? undefined} title="Flight telemetry" subtitle="Battery and altitude as logged">
        <p className="sheet px-8 py-14 text-center text-sm text-ink-3">No telemetry with a readable time is stored for this mission.</p>
      </Block>
    );
  }

  const { t0, t1, ticks } = axis;
  const xShare = (t: number) => PAD_X + ((t - t0) / (t1 - t0)) * (1 - PAD_X * 2);
  const point = hoverT === null ? null : nearestPoint(series, hoverT);
  const onMove = (e: PointerEvent<HTMLDivElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const share = (e.clientX - r.left) / r.width;
    setHoverT(t0 + ((share - PAD_X) / (1 - PAD_X * 2)) * (t1 - t0));
  };
  const labels = siteTickLabels(ticks);

  const battery = series.map((p) => p.battery).filter((v): v is number => v !== null);
  const altitude = series.map((p) => p.altitude).filter((v): v is number => v !== null);
  const speeds = series.map((p) => p.speed).filter((v): v is number => v !== null);
  const gaps = data.telemetry.filter((r) => r.missing_fields.length > 0).length;

  return (
    <Block
      id="flight"
      title="Flight telemetry"
      index={index ?? undefined}
      subtitle="Battery and altitude as the drone logged them, on one time axis, with the moments incidents opened"
      aside={
        <button type="button" onClick={() => setTable((v) => !v)} className="btn btn-secondary !h-8 text-xs" aria-pressed={table}>
          {table ? "Show charts" : "Show as table"}
        </button>
      }
    >
      <div className="sheet min-w-0 overflow-hidden">
        <dl className="grid grid-cols-2 gap-px border-b border-line bg-line sm:grid-cols-4">
          <Figure label="Battery, first → last" value={battery.length ? `${fmt(battery[0]!)} → ${fmt(battery.at(-1)!)} %` : "not recorded"} />
          <Figure label="Altitude range" value={altitude.length ? `${fmt(Math.min(...altitude))}–${fmt(Math.max(...altitude))} m` : "not recorded"} />
          <Figure label="Top logged speed" value={speeds.length ? `${fmt(Math.max(...speeds))} m/s` : "not recorded"} />
          <Figure label="Records" value={`${series.length}${gaps ? ` · ${gaps} with missing fields` : ""}`} />
        </dl>

        {table ? (
          <TelemetryTable series={series} />
        ) : (
          <div className="p-5 sm:p-7">
            <div className="relative" onPointerMove={onMove} onPointerLeave={() => setHoverT(null)}>
              {SERIES.map((spec, n) => (
                <Chart key={spec.key} spec={spec} series={series} xShare={xShare} hover={point} first={n === 0} />
              ))}

              {/* incident openings span both charts */}
              <div className="pointer-events-none absolute inset-y-0 right-0 left-14" aria-hidden="true">
                {openings.map(({ incident, t }) => (
                  <span
                    key={incident.incident_id}
                    className="absolute top-0 bottom-7 w-px border-l border-dashed"
                    style={{ left: `${xShare(t) * 100}%`, borderColor: "rgb(255 255 255 / 0.16)" }}
                  >
                    <LevelMark level={incident.level} size={10} className="absolute -top-1 -translate-x-1/2" style={{ left: 0 }} />
                  </span>
                ))}
                {point ? (
                  <span className="absolute top-0 bottom-7 w-px bg-ink-3/60" style={{ left: `${xShare(point.t) * 100}%` }} />
                ) : null}
              </div>

              {/* the time axis, shared */}
              <div className="relative ml-14 h-7" aria-hidden="true">
                {ticks.map((t, i) => (
                  <span key={t} className={cn("absolute top-2 -translate-x-1/2 font-mono text-[0.6875rem] whitespace-nowrap text-ink-4", i % 2 === 1 && "max-sm:hidden")} style={{ left: `${xShare(t) * 100}%` }}>
                    {labels[i]}
                  </span>
                ))}
              </div>

              {point ? <HoverCard point={point} share={xShare(point.t)} openings={openings} /> : null}
            </div>

            <ul className="mt-5 flex flex-wrap items-center gap-x-5 gap-y-2 border-t border-line pt-4 text-[0.6875rem] text-ink-3">
              <li className="flex items-center gap-2">
                <span className="h-px w-5 border-t border-dashed border-white/40" /> an incident opened (its mark shows the level)
              </li>
              <li className="text-ink-4">Gaps in a line are records without that value</li>
              <li className="ml-auto text-ink-4">Stored telemetry · site time · recorded, not live</li>
            </ul>
          </div>
        )}
      </div>
    </Block>
  );
}

function fmt(v: number) {
  return Number.isInteger(v) ? String(v) : v.toFixed(1);
}

function Figure({ label, value }: { label: string; value: string }) {
  return (
    <div className="bg-surface-1 px-5 py-4">
      <dt className="label">{label}</dt>
      <dd className="mt-1.5 text-sm font-medium text-ink tabular-nums">{value}</dd>
    </div>
  );
}

function Chart({
  spec,
  series,
  xShare,
  hover,
  first,
}: {
  spec: SeriesSpec;
  series: TelemetryPoint[];
  xShare: (t: number) => number;
  hover: TelemetryPoint | null;
  first: boolean;
}) {
  const [lo, hi] = spec.domain(series);
  const y = (v: number) => H - ((v - lo) / (hi - lo)) * H;
  // break the line wherever a value is missing
  const runs: TelemetryPoint[][] = [];
  let run: TelemetryPoint[] = [];
  for (const p of series) {
    if (p[spec.key] === null) {
      if (run.length) runs.push(run);
      run = [];
    } else run.push(p);
  }
  if (run.length) runs.push(run);
  const line = (r: TelemetryPoint[]) => r.map((p, i) => `${i ? "L" : "M"}${(xShare(p.t) * W).toFixed(2)} ${y(p[spec.key]!).toFixed(2)}`).join("");
  const area = (r: TelemetryPoint[]) =>
    `${line(r)}L${(xShare(r.at(-1)!.t) * W).toFixed(2)} ${H}L${(xShare(r[0]!.t) * W).toFixed(2)} ${H}Z`;
  const grid = [lo, (lo + hi) / 2, hi];
  const value = hover?.[spec.key] ?? null;
  const gradient = `fill-${spec.key}`;

  return (
    <div className={first ? "pt-1" : "mt-6"}>
      <p className="label mb-3 ml-14 flex items-baseline gap-2 !text-ink-2">
        <span aria-hidden="true" className="h-0.5 w-4 self-center rounded-full" style={{ background: spec.colour }} />
        {spec.title}
        <span className="font-normal tracking-normal text-ink-4 normal-case">{spec.unit}</span>
        {hover && value !== null ? <span className="ml-auto font-mono text-xs tracking-normal text-ink normal-case">{fmt(value)} {spec.unit}</span> : null}
      </p>
      <div className="flex">
      <div className="relative w-14 shrink-0" aria-hidden="true">
        {grid.map((g) => (
          <span key={g} className="absolute right-3 -translate-y-1/2 font-mono text-[0.6875rem] text-ink-4" style={{ top: `${(y(g) / H) * 100}%` }}>
            {fmt(g)}
          </span>
        ))}
      </div>
      <div className="relative min-w-0 flex-1" style={{ height: 132 }}>
        <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" className="absolute inset-0 size-full overflow-visible" role="img" aria-label={`${spec.title} over time`}>
          <defs>
            <linearGradient id={gradient} x1="0" x2="0" y1="0" y2="1">
              <stop offset="0%" stopColor={spec.colour} stopOpacity="0.12" />
              <stop offset="100%" stopColor={spec.colour} stopOpacity="0" />
            </linearGradient>
          </defs>
          {grid.map((g) => (
            <line key={g} x1="0" x2={W} y1={y(g)} y2={y(g)} stroke="rgb(255 255 255 / 0.06)" strokeWidth="1" vectorEffect="non-scaling-stroke" />
          ))}
          {runs.map((r, i) => (
            <motion.path
              key={`a${i}`}
              d={area(r)}
              fill={`url(#${gradient})`}
              initial={{ opacity: 0 }}
              whileInView={{ opacity: 1 }}
              viewport={{ once: true }}
              transition={{ duration: 1.2, delay: 0.5 }}
            />
          ))}
          {runs.map((r, i) => (
            <motion.path
              key={`l${i}`}
              d={line(r)}
              fill="none"
              stroke={spec.colour}
              strokeWidth="2"
              strokeLinejoin="round"
              strokeLinecap="round"
              vectorEffect="non-scaling-stroke"
              initial={{ pathLength: 0 }}
              whileInView={{ pathLength: 1 }}
              viewport={{ once: true }}
              transition={{ duration: 1.6, ease: [0.22, 1, 0.36, 1] }}
            />
          ))}
        </svg>
        {hover && value !== null ? (
          <span
            className="pointer-events-none absolute size-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full border-2"
            style={{
              left: `${xShare(hover.t) * 100}%`,
              top: `${(y(value) / H) * 100}%`,
              borderColor: spec.colour,
              background: "#141413",
            }}
          />
        ) : null}
      </div>
      </div>
    </div>
  );
}

function HoverCard({
  point,
  share,
  openings,
}: {
  point: TelemetryPoint;
  share: number;
  openings: { incident: IncidentListItem; t: number }[];
}) {
  const near = openings.filter((o) => Math.abs(o.t - point.t) <= 30);
  return (
    <div
      className="glass pointer-events-none absolute top-6 z-20 w-60 px-4 py-3 text-xs"
      style={{ left: `clamp(3.5rem, calc(3.5rem + ${share} * (100% - 3.5rem) + 1rem), calc(100% - 15rem))` }}
    >
      <p className="font-mono text-[0.6875rem] text-ink-2">{formatSiteTime(point.at)}</p>
      <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1">
        <dt className="text-ink-3">Battery</dt>
        <dd className="text-right font-mono text-ink">{point.battery !== null ? `${fmt(point.battery)} %` : "—"}</dd>
        <dt className="text-ink-3">Altitude</dt>
        <dd className="text-right font-mono text-ink">{point.altitude !== null ? `${fmt(point.altitude)} m` : "—"}</dd>
        <dt className="text-ink-3">Speed</dt>
        <dd className="text-right font-mono text-ink">{point.speed !== null ? `${fmt(point.speed)} m/s` : "—"}</dd>
        <dt className="text-ink-3">Heading</dt>
        <dd className="text-right font-mono text-ink">{point.heading !== null ? `${fmt(point.heading)}°` : "—"}</dd>
        <dt className="text-ink-3">Place</dt>
        <dd className="text-right text-ink">{point.zone ?? "not recorded"}</dd>
      </dl>
      {near.map(({ incident }) => (
        <p key={incident.incident_id} className="mt-2 border-t border-line pt-2 text-ink">
          <span className={cn("font-semibold", LEVEL_TEXT[incident.level])}>
            {LEVEL_GLYPH[incident.level]} {incident.level}
          </span>{" "}
          {incident.title}
        </p>
      ))}
    </div>
  );
}

function TelemetryTable({ series }: { series: TelemetryPoint[] }) {
  return (
    <div className="max-h-[28rem] overflow-auto">
      <table className="w-full text-left text-xs">
        <caption className="sr-only">Stored telemetry of this mission, in time order</caption>
        <thead className="sticky top-0 bg-surface-2 text-[0.6875rem] tracking-[0.08em] text-ink-3 uppercase">
          <tr>
            {["Site time", "Place", "Battery %", "Altitude m", "Speed m/s", "Heading °", "Record"].map((h) => (
              <th key={h} scope="col" className="px-5 py-3 font-medium">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-line font-mono text-ink-2">
          {series.map((p) => (
            <tr key={p.id} className="hover:bg-white/[0.02]">
              <td className="px-5 py-2.5 text-ink">{formatSiteSeconds(p.t, { withDay: true })}</td>
              <td className="px-5 py-2.5 font-sans">{p.zone ?? "—"}</td>
              <td className="px-5 py-2.5">{p.battery ?? "—"}</td>
              <td className="px-5 py-2.5">{p.altitude ?? "—"}</td>
              <td className="px-5 py-2.5">{p.speed ?? "—"}</td>
              <td className="px-5 py-2.5">{p.heading ?? "—"}</td>
              <td className="px-5 py-2.5 text-ink-4">{p.id}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
