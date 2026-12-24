"use client";

import { BatteryMedium, Gauge, MapPin, Mountain, Navigation, Radio } from "lucide-react";
import { motion } from "motion/react";
import { type CSSProperties, type PointerEvent, useMemo, useState } from "react";

import { Block } from "@/components/command/block";
import { LevelMark } from "@/components/ui/level-mark";
import { LEVEL_TEXT } from "@/components/ui/severity";
import { cn } from "@/lib/cn";
import { type CommandData, type CommandFilter, frameTelemetry, lastLogged, type ZoneSummary } from "@/lib/command";
import { buildSitePlot, gridStep, projectPosition, segmentPath } from "@/lib/site-plot";
import { compareSiteTime, formatSiteSeconds, formatSiteShort, formatSiteTime, siteAxis, siteSeconds, siteTickLabels } from "@/lib/time";
import { LEVEL_GLYPH, LEVELS, type Level } from "@/lib/vocabulary";
import type { Frame } from "@/server/api/schemas";

type View = "timeline" | "track";
const VIEWS: { id: View; label: string }[] = [
  { id: "timeline", label: "Patrol timeline" },
  { id: "track", label: "Site track" },
];

interface Props {
  data: CommandData;
  filter: CommandFilter;
  levels: Map<string, Level>;
  zones: ZoneSummary[];
  missionId: string;
  onFrame: (frameId: string) => void;
  onToggleZone: (zone: string) => void;
  /** The section number in the Command Centre; null leaves it out (in a record tab). */
  index?: string | null;
}

const matches = (filter: CommandFilter, zone: string | null, level: Level | null) =>
  (filter.zones.length === 0 || (zone !== null && filter.zones.includes(zone))) &&
  (filter.levels.length === 0 || (level !== null && filter.levels.includes(level)));

/** The recorded patrol: every frame in time and place, coloured by the alert it raised. */
export function PatrolPicture(props: Props) {
  const [view, setView] = useState<View>("timeline");
  const index = VIEWS.findIndex((v) => v.id === view);
  return (
    <Block
      id="patrol"
      title="Patrol picture"
      index={props.index === undefined ? "04" : (props.index ?? undefined)}
      subtitle="Every stored frame in time and place, marked by the alert it raised"
      aside={
        <div className="segmented" role="tablist" aria-label="Patrol view">
          {VIEWS.map((v) => (
            <button
              key={v.id}
              type="button"
              role="tab"
              aria-selected={view === v.id}
              onClick={() => setView(v.id)}
              className={cn(
                "relative z-10 h-8 rounded-[5px] px-3.5 text-xs font-medium transition-colors duration-150",
                view === v.id ? "text-ink" : "text-ink-3 hover:text-ink",
              )}
            >
              {view === v.id ? (
                <motion.span
                  layoutId="patrol-view"
                  aria-hidden="true"
                  className="segmented-indicator absolute inset-0 -z-10 rounded-[5px]"
                  transition={{ type: "spring", stiffness: 500, damping: 40 }}
                />
              ) : null}
              {v.label}
            </button>
          ))}
        </div>
      }
    >
      <div className="sheet grid overflow-hidden xl:grid-cols-[minmax(0,1fr)_18rem]">
        <div className="min-w-0" role="tabpanel" aria-label={VIEWS[index]?.label}>
          {view === "timeline" ? <PatrolTimeline {...props} /> : <SiteTrack {...props} />}
        </div>
        <LastLoggedPanel data={props.data} />
      </div>
    </Block>
  );
}

// ------------------------------------------------------------------ timeline

const NO_PLACE = "place not recorded";

function PatrolTimeline({ data, filter, levels, zones, onFrame, onToggleZone }: Props) {
  const [hover, setHover] = useState<{ frame: Frame; x: number; lane: number } | null>(null);
  const [cursor, setCursor] = useState<number | null>(null);

  const model = useMemo(() => {
    const frames = data.frames
      .map((f) => ({ frame: f, t: siteSeconds(f.timestamp) }))
      .filter((f): f is { frame: Frame; t: number } => f.t !== null)
      .sort((a, b) => a.t - b.t);
    const axis = siteAxis(frames.map((f) => f.t));
    if (!axis) return null;
    const lanes = zones.map((z) => z.id);
    if (frames.some((f) => !f.frame.location_id)) lanes.push(NO_PLACE);
    return { frames, ...axis, lanes, labels: siteTickLabels(axis.ticks) };
  }, [data.frames, zones]);

  if (!model) return <p className="px-8 py-16 text-center text-sm text-ink-3">No frame of this mission has a readable time.</p>;

  const { frames, t0, t1, lanes, ticks, labels } = model;
  const xOf = (t: number) => 3 + ((t - t0) / (t1 - t0)) * 94; // percent of the plot width
  const laneH = 64;
  const alerts = frames.filter((f) => levels.has(f.frame.frame_id)).length;

  const onMove = (e: PointerEvent<HTMLDivElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const pct = ((e.clientX - r.left) / r.width) * 100;
    setCursor(pct >= 3 && pct <= 97 ? pct : null);
  };
  const cursorTime = cursor === null ? null : t0 + ((cursor - 3) / 94) * (t1 - t0);

  return (
    <div className="p-5 sm:p-7">
      <p className="sr-only">
        {frames.length} frames across {lanes.length} places from {formatSiteSeconds(t0, { withDay: true })} to{" "}
        {formatSiteSeconds(t1, { withDay: true })}; {alerts} raised an alert. Each frame is listed under Observations in Focus.
      </p>
      <div className="flex">
        {/* lane labels: they filter by place */}
        <div className="w-28 shrink-0 pt-8 sm:w-32">
          {lanes.map((lane) => {
            const zone = zones.find((z) => z.id === lane);
            const active = filter.zones.includes(lane);
            return (
              <div key={lane} className="flex items-center" style={{ height: laneH }}>
                {zone ? (
                  <button
                    type="button"
                    aria-pressed={active}
                    onClick={() => onToggleZone(lane)}
                    className={cn(
                      "flex items-center gap-1.5 truncate rounded-md px-2 py-1 text-left text-xs transition-colors",
                      active ? "bg-accent-wash text-ink ring-1 ring-accent/60 ring-inset" : "text-ink-2 hover:bg-white/[0.04] hover:text-ink",
                    )}
                  >
                    {zone.lastLogged ? <Navigation aria-label="last logged here" className="size-3 shrink-0 text-accent" /> : null}
                    {lane}
                  </button>
                ) : (
                  <span className="px-2 text-xs text-ink-4 italic">{lane}</span>
                )}
              </div>
            );
          })}
        </div>

        <div
          className="relative min-w-0 flex-1 cursor-crosshair"
          onPointerMove={onMove}
          onPointerLeave={() => {
            setCursor(null);
            setHover(null);
          }}
          aria-hidden="true"
        >
          {/* time axis */}
          <div className="relative h-8">
            {ticks.map((t, i) => (
              <span key={t} className={cn("absolute top-1 -translate-x-1/2 font-mono text-[0.6875rem] whitespace-nowrap text-ink-4", i % 2 === 1 && "max-sm:hidden")} style={{ left: `${xOf(t)}%` }}>
                {labels[i]}
              </span>
            ))}
          </div>
          <div className="relative" style={{ height: lanes.length * laneH }}>
            {ticks.map((t) => (
              <span key={t} className="absolute inset-y-0 w-px bg-white/[0.045]" style={{ left: `${xOf(t)}%` }} />
            ))}
            {lanes.map((lane, i) => (
              <span
                key={lane}
                className={cn(
                  "absolute inset-x-0 transition-colors duration-300",
                  filter.zones.includes(lane) ? "bg-accent/[0.06]" : i % 2 ? "bg-white/[0.015]" : "",
                )}
                style={{ top: i * laneH, height: laneH }}
              >
                <span className="absolute inset-x-0 top-1/2 h-px bg-white/[0.07]" />
              </span>
            ))}

            {cursor !== null && cursorTime !== null ? (
              <span className="pointer-events-none absolute inset-y-0 w-px bg-ink-3/50" style={{ left: `${cursor}%` }}>
                <span className="absolute -top-7 left-1/2 -translate-x-1/2 rounded border border-line-strong bg-obsidian px-1.5 py-0.5 font-mono text-[0.6875rem] text-ink">
                  {formatSiteSeconds(cursorTime)}
                </span>
              </span>
            ) : null}

            {frames.map(({ frame, t }, n) => {
              const lane = lanes.indexOf(frame.location_id ?? NO_PLACE);
              const level = levels.get(frame.frame_id) ?? null;
              const on = matches(filter, frame.location_id, level) && (filter.levels.length === 0 || level !== null);
              return (
                <button
                  key={frame.frame_id}
                  type="button"
                  tabIndex={-1}
                  onClick={() => onFrame(frame.frame_id)}
                  onPointerEnter={() => setHover({ frame, x: xOf(t), lane })}
                  className="absolute z-10 grid -translate-x-1/2 -translate-y-1/2 place-items-center p-1.5"
                  style={{ left: `${xOf(t)}%`, top: lane * laneH + laneH / 2 }}
                >
                  <span
                    className="pop-in block transition-[scale] duration-200 hover:scale-150"
                    style={{ "--delay": `${Math.min(n * 18, 700)}ms` } as CSSProperties}
                  >
                    <LevelMark level={level} size={14} dim={!on} className="block transition-opacity duration-300" />
                  </span>
                </button>
              );
            })}

            {hover ? (
              <div
                className="glass pointer-events-none absolute z-20 w-64 px-4 py-3 text-left"
                style={{
                  left: `clamp(0%, calc(${hover.x}% - 8rem), calc(100% - 16rem))`,
                  top: hover.lane * laneH + laneH / 2 + 16,
                }}
              >
                <p className="flex items-center justify-between gap-2 font-mono text-[0.6875rem] text-ink-2">
                  {formatSiteTime(hover.frame.timestamp)}
                  <LevelText level={levels.get(hover.frame.frame_id) ?? null} />
                </p>
                <p className="mt-1.5 line-clamp-3 text-xs text-ink">{hover.frame.description}</p>
                <p className="mt-1.5 text-[0.6875rem] text-ink-4">{hover.frame.location_id ?? NO_PLACE} · select to inspect</p>
              </div>
            ) : null}
          </div>
        </div>
      </div>
      <Legend />
    </div>
  );
}

function LevelText({ level }: { level: Level | null }) {
  if (!level) return <span className="text-ink-4">Normal</span>;
  return (
    <span className={cn("font-sans font-semibold tracking-[0.08em]", LEVEL_TEXT[level])}>
      {LEVEL_GLYPH[level]} {level}
    </span>
  );
}

function Legend() {
  return (
    <ul className="mt-6 flex flex-wrap items-center gap-x-5 gap-y-2 border-t border-line pt-4 text-[0.6875rem]" aria-label="Alert level legend">
      {LEVELS.map((level) => (
        <li key={level} className="flex items-center gap-1.5 text-ink-2">
          <LevelMark level={level} size={11} />
          {level}
        </li>
      ))}
      <li className="flex items-center gap-1.5 text-ink-3">
        <LevelMark level={null} size={11} />
        No alert
      </li>
      <li className="ml-auto text-ink-4">Hover or tap a mark to inspect its frame · place names filter</li>
    </ul>
  );
}

// ------------------------------------------------------------------ site track (no basemap)

function SiteTrack({ data, filter, levels, missionId, onFrame, onToggleZone }: Props) {
  const plot = useMemo(() => buildSitePlot({ [missionId]: data.telemetry }, [missionId]), [data.telemetry, missionId]);
  if (!plot) return <p className="px-8 py-16 text-center text-sm text-ink-3">No telemetry with a position is stored for this mission.</p>;

  const track = plot.tracks[0]!;
  const pad = Math.max(plot.width, plot.height) * 0.12 + 6;
  const vbW = plot.width + pad * 2;
  const vbH = plot.height + pad * 2;
  const step = gridStep(Math.max(plot.width, plot.height));
  const pct = (x: number, y: number) => ({ left: `${((x + pad) / vbW) * 100}%`, top: `${((y + pad) / vbH) * 100}%` });
  const linked = frameTelemetry(data);
  const markers = data.frames
    .map((frame) => {
      const t = linked.get(frame.frame_id);
      if (!t || t.latitude === null || t.longitude === null) return null;
      return { frame, level: levels.get(frame.frame_id) ?? null, p: projectPosition(plot.origin, t.latitude, t.longitude) };
    })
    .filter((m): m is NonNullable<typeof m> => m !== null)
    .sort((a, b) => compareSiteTime(a.frame.timestamp, b.frame.timestamp));

  // draw the track in recorded order: each segment starts when the previous one ends
  const total = Math.max(track.length, 1);
  const DRAW_MS = 2200;
  // each segment starts drawing when the previous one ends: prefix sums of the segment durations
  const durations = track.segmentLengths.map((len) => (len / total) * DRAW_MS);
  const delays = durations.map((_, i) => durations.slice(0, i).reduce((a, b) => a + b, 0));
  const gridLines: number[] = [];
  for (let v = 0; v <= Math.max(plot.width, plot.height) + step; v += step) gridLines.push(v);
  const scale = step * 2 <= plot.width ? step * 2 : step;

  return (
    <div className="p-5 sm:p-7">
      <div className="relative mx-auto w-full max-w-3xl" style={{ aspectRatio: `${vbW} / ${vbH}` }}>
        <svg viewBox={`${-pad} ${-pad} ${vbW} ${vbH}`} className="absolute inset-0 size-full" aria-hidden="true">
          <defs>
            <filter id="track-glow" x="-20%" y="-20%" width="140%" height="140%">
              <feGaussianBlur stdDeviation={Math.max(vbW, vbH) / 220} />
            </filter>
            <radialGradient id="zone-wash">
              <stop offset="0%" stopColor="#b0925f" stopOpacity="0.11" />
              <stop offset="100%" stopColor="#b0925f" stopOpacity="0" />
            </radialGradient>
          </defs>
          {gridLines.map((v) => (
            <g key={v} stroke="rgb(255 255 255 / 0.05)" strokeWidth="1" vectorEffect="non-scaling-stroke">
              {v <= plot.width + step ? <line x1={v} x2={v} y1={-pad} y2={plot.height + pad} vectorEffect="non-scaling-stroke" /> : null}
              {v <= plot.height + step ? <line x1={-pad} x2={plot.width + pad} y1={v} y2={v} vectorEffect="non-scaling-stroke" /> : null}
            </g>
          ))}
          {plot.zones.map((z) => (
            <circle key={z.id} cx={z.x} cy={z.y} r={Math.max(vbW, vbH) / 9} fill="url(#zone-wash)" opacity={filter.zones.length === 0 || filter.zones.includes(z.id) ? 1 : 0.25} />
          ))}
          {track.segments.map((seg, i) => (
            <path key={`g${i}`} d={segmentPath(seg)} fill="none" stroke="#b0925f" strokeOpacity="0.28" strokeWidth="5" vectorEffect="non-scaling-stroke" filter="url(#track-glow)" />
          ))}
          {track.segments.map((seg, i) => {
            const dur = durations[i]!;
            const delay = delays[i]!;
            return (
              <path
                key={`t${i}`}
                d={segmentPath(seg)}
                pathLength={1}
                fill="none"
                stroke="#d2b88f"
                strokeWidth="1.8"
                strokeLinecap="round"
                strokeLinejoin="round"
                vectorEffect="non-scaling-stroke"
                className="draw-on"
                style={{ "--dur": `${Math.max(dur, 1)}ms`, "--delay": `${delay}ms`, "--ease": "linear" } as CSSProperties}
              />
            );
          })}
          {/* scale bar, in true metres */}
          <g stroke="#8c9aab" strokeWidth="1.2" vectorEffect="non-scaling-stroke" fill="none">
            <path d={`M${-pad * 0.7} ${plot.height + pad * 0.55}v${pad * 0.12}h${scale}v${-pad * 0.12}`} vectorEffect="non-scaling-stroke" />
          </g>
          <text x={-pad * 0.7} y={plot.height + pad * 0.42} fill="#8c9aab" fontSize={vbW / 42} fontFamily="var(--font-mono)">
            {scale} m
          </text>
        </svg>

        {/* zone labels and frame markers as HTML, so they stay crisp and clickable */}
        {plot.zones.map((z) => {
          const active = filter.zones.includes(z.id);
          return (
            <button
              key={z.id}
              type="button"
              aria-pressed={active}
              onClick={() => onToggleZone(z.id)}
              className={cn(
                // lifted above the zone's mean position so it never hides the frame markers there
                "absolute z-10 -translate-x-1/2 -translate-y-[calc(100%+14px)] rounded-full border px-2.5 py-1 text-[0.6875rem] font-medium backdrop-blur-md transition-colors",
                active ? "border-accent/70 bg-accent-wash/90 text-ink" : "border-line-strong bg-obsidian/80 text-ink-2 hover:border-accent/50 hover:text-ink",
              )}
              style={pct(z.x, z.y)}
            >
              <MapPin aria-hidden="true" className="mr-1 inline size-3 -translate-y-px" />
              {z.id}
            </button>
          );
        })}
        {markers.map(({ frame, level, p }, n) => {
          const on = matches(filter, frame.location_id, level) && (filter.levels.length === 0 || level !== null);
          return (
            <button
              key={frame.frame_id}
              type="button"
              tabIndex={-1}
              aria-hidden="true"
              title={`${formatSiteShort(frame.timestamp)} · ${frame.description}`}
              onClick={() => onFrame(frame.frame_id)}
              className="absolute z-20 grid -translate-x-1/2 -translate-y-1/2 place-items-center p-1"
              style={pct(p.x, p.y)}
            >
              <span
                className="pop-in block transition-[scale] duration-200 hover:scale-150"
                style={{ "--delay": `${Math.min(300 + n * 24, 1400)}ms` } as CSSProperties}
              >
                <LevelMark level={level} size={12} dim={!on} className="block" />
              </span>
            </button>
          );
        })}
        {track.end ? (
          <span
            className="pointer-events-none absolute z-20 -translate-x-1/2 -translate-y-1/2"
            style={pct(track.end.x, track.end.y)}
            title="Last logged position (recorded, not live)"
          >
            <span
              className="pop-in block size-4 rounded-full border-2 border-accent-ink bg-obsidian shadow-[0_0_0_4px_rgb(176_146_95/0.22)]"
              style={{ "--delay": `${DRAW_MS}ms` } as CSSProperties}
            />
          </span>
        ) : null}

        {/* north arrow and scale */}
        <span className="absolute top-2 right-2 flex flex-col items-center text-[0.6875rem] font-semibold text-ink-3">
          <Navigation aria-hidden="true" className="size-3.5 text-ink-2" />N
        </span>
      </div>
      <div className="mt-6 flex flex-wrap items-center gap-x-6 gap-y-2 border-t border-line pt-4 text-[0.6875rem] text-ink-3">
        <span>
          <span className="font-mono text-ink">{track.positioned}</span> of <span className="font-mono text-ink">{track.points}</span> telemetry
          points have a position
          {track.points > track.positioned ? <> · gaps shown as breaks</> : null}
        </span>
        <span>
          <span className="font-mono text-ink">{Math.round(track.length)} m</span> plotted
        </span>
        <span className="flex items-center gap-1.5">
          <span className="block size-2.5 rounded-full border-2 border-accent-ink" /> last logged position
        </span>
        <span className="ml-auto text-ink-4">Stored telemetry · no basemap · north up · zone labels at the drone&apos;s mean logged position</span>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ last logged state

function LastLoggedPanel({ data }: { data: CommandData }) {
  const last = lastLogged(data);
  const positioned = data.telemetry.filter((t) => t.latitude !== null && t.longitude !== null).length;
  const battery = last?.battery ?? null;
  return (
    <aside className="flex flex-col border-line p-5 sm:p-6 max-xl:border-t xl:border-l" aria-label="Last logged state">
      <div className="flex items-center justify-between gap-3">
        <p className="label">Drone · last logged</p>
        <span className="inline-flex items-center gap-1.5 rounded border border-line-strong px-1.5 py-px text-[0.6875rem] font-medium tracking-[0.08em] text-ink-3 uppercase">
          <Radio aria-hidden="true" className="size-3" /> Recorded
        </span>
      </div>
      {last ? (
        <>
          <p className="mt-5 flex items-center gap-2 text-xl font-semibold tracking-tight text-ink">
            <MapPin aria-hidden="true" className="size-4 text-ink-3" />
            {last.zone ?? "Place not recorded"}
          </p>
          <p className="mt-1 text-xs text-ink-3">at {formatSiteTime(last.at)} site time</p>
          <dl className="mt-6 divide-y divide-line border-y border-line text-sm">
            <Stat icon={Mountain} label="Altitude" value={last.altitude !== null ? `${last.altitude} m` : "not recorded"} />
            <div className="py-3">
              <Stat icon={BatteryMedium} label="Battery" value={battery !== null ? `${battery} %` : "not recorded"} />
              {battery !== null ? (
                <div className="mt-2.5 h-1 overflow-hidden rounded-full bg-white/[0.06]">
                  <motion.div
                    className="h-full rounded-full bg-ink-3"
                    initial={{ width: 0 }}
                    whileInView={{ width: `${Math.max(0, Math.min(100, battery))}%` }}
                    viewport={{ once: true }}
                    transition={{ duration: 1, ease: [0.22, 1, 0.36, 1] }}
                  />
                </div>
              ) : null}
            </div>
            <Stat icon={Gauge} label="Last frame" value={last.frameAt ? formatSiteShort(last.frameAt, { withDay: true }) : "none"} />
            <Stat icon={Navigation} label="Positions" value={`${positioned} of ${data.telemetry.length} points`} />
          </dl>
        </>
      ) : (
        <p className="mt-5 text-sm text-ink-3">No telemetry or frame is stored for this mission.</p>
      )}
      <p className="mt-auto pt-6 text-[0.6875rem] leading-relaxed text-ink-4">
        The latest stored record of this mission. No drone is connected: this is not a live position.
      </p>
    </aside>
  );
}

function Stat({ icon: Icon, label, value }: { icon: typeof Mountain; label: string; value: string }) {
  return (
    <div className="flex items-center justify-between gap-4 py-3 [div>&]:py-0">
      <dt className="flex items-center gap-2 text-ink-3">
        <Icon aria-hidden="true" className="size-4" strokeWidth={1.6} />
        {label}
      </dt>
      <dd className="font-mono text-ink">{value}</dd>
    </div>
  );
}
