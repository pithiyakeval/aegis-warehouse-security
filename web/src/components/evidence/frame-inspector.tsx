"use client";

import { ArrowUpRight, ChevronRight } from "lucide-react";
import Link from "next/link";

import { type Fact, FactList, Section } from "@/components/ui/layout";
import { CORRELATION_TONE, IdRef, SeverityMarker, StateDot } from "@/components/ui/marks";
import { cn } from "@/lib/cn";
import { formatSiteTime } from "@/lib/time";
import type { FrameRecord, Notification, RuleHit } from "@/server/api/schemas";

/**
 * Shared evidence parts for any workspace that cites frames: Incident Intelligence (a dossier's
 * frames) and Mission Control (any frame of a mission, from GET /frames/{id}/evidence). Everything
 * shown is a stored record; text written by a source is shown verbatim.
 */

/** A frame ID that opens the frame inspector. */
export function FrameButton({ id, onFrame, className }: { id: string; onFrame: (id: string) => void; className?: string }) {
  return (
    <button
      type="button"
      onClick={() => onFrame(id)}
      className={cn(
        "group/frame inline-flex items-center gap-1 rounded-[4px] border border-line bg-white/[0.025] px-1.5 py-px font-mono text-[0.78em] text-accent-ink transition-colors hover:border-accent/50 hover:text-accent-hover",
        className,
      )}
      aria-label={`Inspect frame ${id}`}
    >
      {id}
      <ChevronRight className="size-3 opacity-60 transition-transform group-hover/frame:translate-x-0.5" aria-hidden="true" />
    </button>
  );
}

/** The API's own statement of what a record can and cannot show. */
export function Limitations({ items }: { items: string[] }) {
  if (!items.length) return null;
  return (
    <Section title="Limitations">
      <ul className="space-y-2 text-sm text-ink-2">
        {items.map((item) => (
          <li key={item} className="flex gap-3">
            <span aria-hidden="true" className="mt-2 size-1 shrink-0 rounded-full bg-ink-4" />
            {item}
          </li>
        ))}
      </ul>
    </Section>
  );
}

/**
 * One frame's stored evidence: identity, verbatim description, telemetry correlation and record,
 * detections, the rule hits it produced and, when given, the incident each hit belongs to and the
 * notifications they raised.
 */
export function FrameInspector({
  frame,
  hits,
  hitsTitle = "Rule hits in this incident",
  incidentOfHit,
  notifications,
}: {
  frame: FrameRecord;
  /** Rule hits to list for this frame (only those on this frame are shown). */
  hits: RuleHit[];
  hitsTitle?: string;
  /** Rule hit ID → incident ID: each hit links to its incident dossier. */
  incidentOfHit?: Record<string, string>;
  /** Notifications raised from this frame's hits. */
  notifications?: Notification[];
}) {
  const onFrame = hits.filter((h) => h.frame_id === frame.frame_id);
  const link = frame.telemetry_link;
  const facts: Fact[] = [
    { label: "Frame", value: <IdRef id={frame.frame_id} kind="frame" /> },
    { label: "Time (site)", value: formatSiteTime(frame.timestamp, { year: true }) },
    { label: "Frame no.", value: <span className="font-mono">{frame.frame_number}</span> },
    { label: "Location", value: frame.location_id ?? "not reported" },
    { label: "Source", value: <span className="font-mono text-sm">{frame.source_id}</span> },
    {
      label: "Image",
      value: frame.image_reference ? (
        <span className="font-mono text-sm">{frame.image_reference}</span>
      ) : (
        <span className="text-ink-2">No image stored (text description only)</span>
      ),
    },
    { label: "Processing", value: frame.processing_status },
  ];
  return (
    <div className="space-y-2">
      <FactList facts={facts} />
      <Section title="Description · stored text, verbatim">
        <p className="verbatim leading-relaxed">{frame.description}</p>
      </Section>
      <Section title="Telemetry correlation">
        {link ? (
          <div className="space-y-3 text-sm">
            <p className="flex flex-wrap items-center gap-2">
              <StateDot tone={CORRELATION_TONE[link.quality]} />
              <span className="font-medium text-ink">{link.quality}</span>
              {link.telemetry_id ? <IdRef id={link.telemetry_id} kind="telemetry" /> : null}
              {link.time_difference_seconds !== null ? (
                <span className="text-ink-3">Δ {link.time_difference_seconds} s (tolerance {link.tolerance_seconds} s)</span>
              ) : null}
            </p>
            <p className="text-ink-2">{link.note}</p>
            {link.location_conflict ? <p className="text-attention">The telemetry location conflicts with the frame&apos;s location.</p> : null}
          </div>
        ) : (
          <p className="text-sm text-ink-3">This frame has not been correlated with telemetry.</p>
        )}
        {frame.telemetry.map((t) => (
          <FactList
            key={t.telemetry_id}
            className="mt-5"
            facts={[
              { label: "Telemetry", value: <IdRef id={t.telemetry_id} kind="telemetry" /> },
              { label: "Time (site)", value: formatSiteTime(t.timestamp) },
              { label: "Position", value: t.latitude !== null && t.longitude !== null ? `${t.latitude}, ${t.longitude}` : "not reported" },
              { label: "Altitude", value: t.altitude_m !== null ? `${t.altitude_m} m` : "not reported" },
              { label: "Battery", value: t.battery_pct !== null ? `${t.battery_pct} %` : "not reported" },
              ...(t.missing_fields.length ? [{ label: "Missing", value: t.missing_fields.join(", ") }] : []),
            ]}
          />
        ))}
      </Section>
      <Section title={`Detections · ${frame.detections.length}`}>
        {frame.detections.length ? (
          <ul className="space-y-3 text-sm">
            {frame.detections.map((det) => (
              <li key={det.detection_id} className="flex flex-wrap items-center gap-2">
                <IdRef id={det.detection_id} kind="detection" />
                <span className="text-ink">{det.label}</span>
                <span className="text-ink-3">
                  {[det.object_type, det.colour, det.activity, det.unidentified ? "unidentified" : null].filter(Boolean).join(" · ")}
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-ink-3">No detection was read from this frame.</p>
        )}
        <p className="mt-4 text-xs text-ink-3">Detections were read from the stored text by the keyword reader, not from an image.</p>
      </Section>
      <Section title={`${hitsTitle} · ${onFrame.length}`}>
        {onFrame.length ? (
          <ul className="space-y-3 text-sm">
            {onFrame.map((h) => {
              const incident = incidentOfHit?.[h.hit_id];
              return (
                <li key={h.hit_id} className="flex flex-wrap items-center gap-2">
                  <SeverityMarker level={h.level} />
                  <IdRef id={h.hit_id} kind="rule hit" />
                  <span className="text-ink-2">{h.title}</span>
                  {incident ? (
                    <Link
                      href={`/incidents/${encodeURIComponent(incident)}`}
                      className="group inline-flex items-center gap-1 font-mono text-xs text-accent-ink transition-colors hover:text-accent-hover"
                    >
                      {incident}
                      <ArrowUpRight aria-hidden="true" className="size-3 transition-transform group-hover:-translate-y-px group-hover:translate-x-px" />
                    </Link>
                  ) : null}
                </li>
              );
            })}
          </ul>
        ) : (
          <p className="text-sm text-ink-3">No security rule fired on this frame.</p>
        )}
      </Section>
      {notifications?.length ? (
        <Section title={`Notifications raised · ${notifications.length}`}>
          <ul className="space-y-3 text-sm">
            {notifications.map((n) => (
              <li key={n.notification_id} className="flex flex-wrap items-center gap-2">
                <span className="label">{n.kind}</span>
                <SeverityMarker level={n.level} />
                <IdRef id={n.notification_id} kind="notification" />
                <span className="text-ink-2">{n.title}</span>
              </li>
            ))}
          </ul>
          <p className="mt-3 text-xs text-ink-3">Stored records: no message was sent anywhere by this build.</p>
        </Section>
      ) : null}
      {frame.analysis?.unavailable_rules.length ? (
        <p className="text-sm text-ink-3">
          Rules that could not be evaluated on this frame: {frame.analysis.unavailable_rules.join(", ")}.
        </p>
      ) : null}
      <Limitations items={frame.limitations} />
    </div>
  );
}
