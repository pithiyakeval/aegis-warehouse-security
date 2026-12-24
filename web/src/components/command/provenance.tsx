"use client";

import { Bell, Check, Copy, Film, Layers, type LucideIcon, ScanSearch, ShieldAlert, Zap } from "lucide-react";
import { motion } from "motion/react";
import { useState } from "react";

import { Block } from "@/components/command/block";
import { AnimatedNumber } from "@/components/ui/animated-number";
import { formatUtc } from "@/lib/time";
import type { MissionAnalysis } from "@/server/api/schemas";

const EASE = [0.22, 1, 0.36, 1] as const;

/**
 * How the figures above were produced: the stored analysis run as a pipeline (its own stored
 * counts), what read the frames, the fingerprints that pin the settings and the evidence, and the
 * limitations the API attaches, verbatim.
 */
export function Provenance({
  analysis,
  simulated,
  index = "08",
}: {
  analysis: MissionAnalysis | null;
  simulated: boolean;
  index?: string | null;
}) {
  if (!analysis) {
    return (
      <Block id="provenance" index={index ?? undefined} title="How this picture was produced">
        <div className="border-l-2 border-line-strong py-1 pl-5 text-sm text-ink-3">
          This mission has not been analysed: no detections, rule hits or incidents exist yet. Frames and telemetry above are the
          stored records only.
        </div>
      </Block>
    );
  }
  const { analysis: a, provenance: p, limitations } = analysis;
  const stages: { label: string; value: number; icon: LucideIcon; note: string }[] = [
    { label: "Frames", value: a.frame_count, icon: Film, note: "stored" },
    { label: "Detections", value: a.detection_count, icon: ScanSearch, note: `read by ${a.reader}` },
    { label: "Rule hits", value: a.hit_count, icon: Zap, note: `${a.basis_count} basis facts` },
    { label: "Incidents", value: a.incident_count, icon: Layers, note: "hits merged" },
    { label: "Notifications", value: a.notification_count, icon: Bell, note: "owner alerts" },
  ];

  return (
    <Block
      id="provenance"
      title="How this picture was produced"
      index={index ?? undefined}
      subtitle="The stored analysis run, step by step, with its own counts, fingerprints and limitations"
    >
      <div>
        {/* the pipeline */}
        <ol className="grid grid-cols-2 gap-px overflow-hidden rounded-lg border border-line bg-line sm:grid-cols-3 lg:grid-cols-5" aria-label="Analysis pipeline">
          {stages.map((s, i) => (
            <motion.li
              key={s.label}
              className="relative bg-canvas px-5 py-5"
              initial={{ opacity: 0, y: 8 }}
              whileInView={{ opacity: 1, y: 0 }}
              viewport={{ once: true }}
              transition={{ duration: 0.55, delay: 0.1 + i * 0.12, ease: EASE }}
            >
              <span className="label flex items-center gap-1.5">
                <span aria-hidden="true" className="font-mono text-[0.6875rem] tracking-normal text-ink-4">{i + 1}</span>
                <s.icon aria-hidden="true" className="size-3.5" strokeWidth={1.7} />
                {s.label}
              </span>
              <AnimatedNumber value={s.value} delay={0.2 + i * 0.12} className="figure mt-4 block text-[1.75rem]" />
              <span className="mt-2 block text-[0.6875rem] text-ink-4">{s.note}</span>
            </motion.li>
          ))}
        </ol>

        <div className="grid gap-8 pt-7 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)] lg:gap-12">
          <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-6 gap-y-2.5 text-sm">
            <Fact label="Data">{p.source === "SIMULATED" || simulated ? "Simulated demo data" : "Recorded mission data"}</Fact>
            <Fact label="Perception">
              {p.simulated_perception ? "Read from each frame's text description; no image was analysed" : (p.perception_modality ?? "none")}
            </Fact>
            <Fact label="Reader">
              <span className="font-mono">{p.perception_method ?? a.reader}</span> · deterministic, not a language model
            </Fact>
            <Fact label="Analysis">
              version {a.analysis_version}
              {a.provenance_recorded ? " · rule basis and notifications recorded" : " · rule basis not recorded"}
            </Fact>
            <Fact label="Analysed">{formatUtc(a.analysed_at)}</Fact>
            <Fact label="Produced by">
              <span className="font-mono">{p.producer}</span>
            </Fact>
            <Fact label="Settings">
              <Fingerprint value={a.config_fingerprint} />
            </Fact>
            <Fact label="Evidence">
              <Fingerprint value={a.evidence_fingerprint} />
            </Fact>
          </dl>
          <div className="border-l-2 border-attention/50 pl-5">
            <p className="label flex items-center gap-2 !text-attention">
              <ShieldAlert aria-hidden="true" className="size-3.5" />
              Limitations · as the API states them
            </p>
            <ul className="mt-3 space-y-2.5 text-sm text-ink-2">
              {limitations.map((l) => (
                <li key={l} className="flex gap-2.5">
                  <span aria-hidden="true" className="mt-2 size-1 shrink-0 rounded-full bg-ink-4" />
                  {l}
                </li>
              ))}
            </ul>
          </div>
        </div>
      </div>
    </Block>
  );
}

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <>
      <dt className="label pt-0.5">{label}</dt>
      <dd className="min-w-0 text-ink">{children}</dd>
    </>
  );
}

/** A SHA-256 shown short, copied whole. */
function Fingerprint({ value }: { value: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <span className="inline-flex max-w-full items-center gap-2">
      <span className="truncate font-mono text-xs text-ink-2" title={value}>
        {value.slice(0, 12)}…{value.slice(-6)}
      </span>
      <button
        type="button"
        aria-label={copied ? "Copied" : "Copy the full fingerprint"}
        onClick={() => {
          void navigator.clipboard?.writeText(value).then(() => {
            setCopied(true);
            setTimeout(() => setCopied(false), 1600);
          });
        }}
        className="grid size-6 shrink-0 place-items-center rounded border border-line-strong text-ink-3 transition-colors hover:border-accent/60 hover:text-ink"
      >
        {copied ? <Check aria-hidden="true" className="size-3 text-ok" /> : <Copy aria-hidden="true" className="size-3" />}
      </button>
    </span>
  );
}
