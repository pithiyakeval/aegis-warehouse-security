import { Check, Minus, X } from "lucide-react";
import type { Metadata } from "next";
import { type ReactNode, Suspense } from "react";

import { Block } from "@/components/command/block";
import { MotionScope } from "@/components/evidence/motion-scope";
import { Reveal, RevealFallback, Workspace } from "@/components/motion";
import { CheckLedger, RunChecks } from "@/components/system/system-controls";
import { type Fact, FactList, WorkspaceHeader } from "@/components/ui/layout";
import { ProvenanceTags, StateDot, type StateTone } from "@/components/ui/marks";
import { Skeleton } from "@/components/ui/states";
import { cn } from "@/lib/cn";
import {
  type CheckView,
  checkTone,
  CREDENTIAL_LABEL,
  formatDuration,
  type LadderStep,
  operationalWarnings,
  PERMISSIONS,
  platformVerdict,
  providerLadder,
  type Verdict,
} from "@/lib/system";
import { formatUtc } from "@/lib/time";
import { OBSERVED_HEADERS, type Probe, runSystemDiagnostics, type SystemDiagnostics } from "@/server/api/diagnostics";

export const metadata: Metadata = { title: "System Operations" };

export default function SystemPage() {
  return (
    <Workspace>
      <WorkspaceHeader
        eyebrow="Platform · System Operations"
        title="Operations console"
        description="The AEGIS platform as this frontend finds it now: API and database readiness, the language-model configuration, access and security, every check with its request ID, and what the platform cannot report."
        aside={
          <div className="flex flex-col items-start gap-3 lg:items-end">
            <ProvenanceTags kinds={["read-only"]} />
            <RunChecks />
          </div>
        }
      />
      <Suspense
        fallback={
          <RevealFallback>
            <ConsoleSkeleton />
          </RevealFallback>
        }
      >
        <Reveal>
          <Console />
        </Reveal>
      </Suspense>
    </Workspace>
  );
}

/** Only what a page needs of a probe: the body stays on the server. */
function view(p: Probe): CheckView {
  return {
    key: p.key,
    label: p.label,
    path: p.path,
    credential: p.credential,
    outcome: p.outcome,
    status: p.status,
    durationMs: p.durationMs,
    requestId: p.requestId,
    code: p.code,
    message: p.message,
    retryAfterSeconds: p.retryAfterSeconds,
    headers: p.headers,
    contractProblem: p.contractProblem,
    checkedAt: p.checkedAt,
    ...(p.skippedBecause ? { skippedBecause: p.skippedBecause } : {}),
  };
}

const VERDICT_TONE: Record<Verdict, StateTone> = { ready: "ok", degraded: "attention", down: "danger", unconfigured: "offline" };

async function Console() {
  const d = await runSystemDiagnostics();
  const checks = { live: view(d.live), health: view(d.health), system: view(d.system), analyst: view(d.analyst) };
  const facts = d.system.data;
  const verdict = platformVerdict(d.frontend, checks.live, checks.health, d.health.data ? d.health.data.status === "ok" : null);
  const warnings = operationalWarnings({ frontend: d.frontend, live: checks.live, health: checks.health, system: checks.system, facts });

  return (
    <>
      <VerdictBand d={d} verdict={verdict} />
      {warnings.length ? (
        <section aria-label="Operational warnings" className="mb-12">
          <ul className="grid gap-3 md:grid-cols-2">
            {warnings.map((w) => (
              <li
                key={w.title}
                className={cn(
                  "rounded-[var(--radius-panel)] border px-5 py-4",
                  w.level === "danger" ? "border-danger/35 bg-danger/[0.04]" : "border-attention/30",
                )}
              >
                <p className="flex items-center gap-2 text-sm font-medium text-ink">
                  <StateDot tone={w.level} />
                  {w.title}
                </p>
                <p className="mt-1 text-sm text-ink-3">{w.detail}</p>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
      <MotionScope>
        <div className="motion-steady flex flex-col gap-(--space-section)">
          <PlatformHealth d={d} />
          <Providers d={d} />
          <Access d={d} />
          <Diagnostics d={d} checks={[checks.live, checks.health, checks.system, checks.analyst]} />
          <Configuration d={d} />
        </div>
      </MotionScope>
      <p className="mt-12 text-center text-[0.6875rem] leading-relaxed text-ink-4">
        AEGIS · checks run by this frontend server on each visit · no metric, log or history is kept by the API · no key, token,
        host or address is shown · nothing here changes the platform
      </p>
    </>
  );
}

// ------------------------------------------------------------------ verdict

function VerdictBand({ d, verdict }: { d: SystemDiagnostics; verdict: ReturnType<typeof platformVerdict> }) {
  const tone = VERDICT_TONE[verdict.verdict];
  return (
    <section aria-label="Platform state" className="mb-10 border-y border-line py-8">
      <div className="grid gap-8 xl:grid-cols-[minmax(0,1fr)_auto] xl:items-end">
        <div className="min-w-0">
          <p className="label">Platform state</p>
          <p className="mt-3 flex items-center gap-3 text-2xl font-semibold tracking-tight text-ink md:text-3xl">
            <StateDot tone={tone} className="size-2.5" />
            {verdict.title}
          </p>
          <p className="mt-2 max-w-2xl text-sm text-ink-3">{verdict.reason}</p>
        </div>
        <dl className="grid grid-cols-2 gap-x-10 gap-y-4 text-sm sm:grid-cols-3">
          <Stat label="Checked" value={formatUtc(d.ranAt)} mono />
          <Stat
            label="Last ready answer"
            value={d.lastReady ? formatUtc(d.lastReady.at) : "none since start"}
            mono={Boolean(d.lastReady)}
            title={`Seen by this frontend server since it started at ${formatUtc(d.processStartedAt)}`}
          />
          <Stat label="Readiness time" value={formatDuration(d.health.durationMs)} mono />
        </dl>
      </div>
    </section>
  );
}

function Stat({ label, value, mono, title }: { label: string; value: string; mono?: boolean; title?: string }) {
  return (
    <div className="min-w-0" title={title}>
      <dt className="label">{label}</dt>
      <dd className={cn("mt-1 text-ink", mono && "font-mono text-xs")}>{value}</dd>
    </div>
  );
}

// ------------------------------------------------------------------ 01 platform health

function PlatformHealth({ d }: { d: SystemDiagnostics }) {
  const h = d.health.data;
  const s = d.system.data;
  const db = s?.database;
  const schemaOk = db ? db.schema_version !== null && db.schema_version === db.expected_schema_version : null;
  return (
    <Block
      id="health"
      index="01"
      title="Platform health"
      subtitle="Liveness says the API process is serving; readiness says its database answered a query. Both are checked now, from this frontend's server."
    >
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
        <HealthPanel
          label="API process"
          tone={checkTone(view(d.live))}
          value={d.live.outcome === "ok" ? "Serving" : outcomeWords(d.live)}
          facts={[
            ["Liveness", d.live.status !== null ? `HTTP ${d.live.status}` : "no answer"],
            ["Time", formatDuration(d.live.durationMs)],
            ["Request", d.live.requestId ?? "—"],
          ]}
        />
        <HealthPanel
          label="Database"
          tone={h ? (h.database.status === "available" ? "ok" : "danger") : "offline"}
          value={h ? (h.database.status === "available" ? "Available" : "Unavailable") : "Not known"}
          facts={[
            ["Readiness", d.health.status !== null ? `HTTP ${d.health.status}` : "no answer"],
            ["Storage", h ? (h.database.persistent === null ? "—" : h.database.persistent ? "persistent" : "in memory") : "—"],
            ["Backend", db?.backend ?? "not reported"],
          ]}
        />
        <HealthPanel
          label="Schema"
          tone={schemaOk === null ? "offline" : schemaOk ? "ok" : "danger"}
          value={db ? (db.schema_version === null ? "Not read" : `Version ${db.schema_version}`) : "Not reported"}
          facts={[
            ["Expected", db ? `version ${db.expected_schema_version}` : "—"],
            ["Source", "GET /system/status"],
          ]}
        />
        <HealthPanel
          label="Versions"
          tone="neutral"
          value={h?.api_version ? `API ${h.api_version}` : "Not reported"}
          facts={[
            ["Application", h?.app_version ?? "—"],
            ["Environment", s?.api.environment ?? "—"],
          ]}
        />
      </div>
      <p className="mt-4 text-xs text-ink-4">
        Times are measured by this frontend server, network included. The last ready answer is remembered by this server process
        only (since {formatUtc(d.processStartedAt)}); the API keeps no history of its own.
      </p>
    </Block>
  );
}

function outcomeWords(p: Probe): string {
  if (p.outcome === "timeout") return "Timed out";
  if (p.outcome === "unreachable") return "Unreachable";
  if (p.outcome === "unconfigured") return "Not checked";
  return p.status !== null ? `HTTP ${p.status}` : "No answer";
}

function HealthPanel({ label, tone, value, facts }: { label: string; tone: StateTone; value: string; facts: [string, string][] }) {
  return (
    <div className="panel flex min-w-0 flex-col gap-4 p-5">
      <p className="label">{label}</p>
      <p className="flex items-center gap-2.5 text-lg font-medium text-ink">
        <StateDot tone={tone} className="size-2" />
        {value}
      </p>
      <dl className="mt-auto grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4 gap-y-1.5 text-xs">
        {facts.map(([k, v]) => (
          <div key={k} className="contents">
            <dt className="text-ink-4">{k}</dt>
            <dd className="truncate font-mono text-ink-2" title={v}>
              {v}
            </dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

// ------------------------------------------------------------------ 02 providers

function Providers({ d }: { d: SystemDiagnostics }) {
  const s = d.system.data;
  if (!s) {
    return (
      <Block id="providers" index="02" title="AI provider operations" subtitle="The language model the AI analyst uses.">
        <Unavailable check={d.system}>The provider configuration is read from GET /system/status, which did not answer.</Unavailable>
      </Block>
    );
  }
  const a = s.analyst;
  const probe = d.analyst.data;
  const note = d.analyst.skippedBecause ?? d.analyst.message ?? "Not probed.";
  const steps = providerLadder(a, probe, `Not checked from here: ${note}`);
  return (
    <Block
      id="providers"
      index="02"
      title="AI provider operations"
      subtitle="Configured is read from the API's settings. Reachable and operational are claimed only from a live probe this frontend is allowed to run."
    >
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)]">
        <div className="flex min-w-0 flex-col gap-4">
          <ProviderCard
            role="Active provider"
            provider={a.enabled ? a.provider : "none"}
            model={a.enabled ? a.model : ""}
            credential={a.enabled ? CREDENTIAL_LABEL[a.credential] : "Analyst disabled"}
            missing={a.enabled && a.credential === "not_set"}
          />
          {a.fallback ? (
            <ProviderCard
              role="Automatic fallback"
              provider={a.fallback.provider}
              model={a.fallback.model}
              credential={CREDENTIAL_LABEL[a.fallback.credential]}
              missing={a.fallback.credential === "not_set"}
            />
          ) : (
            <p className="panel p-5 text-sm text-ink-3">
              No automatic fallback provider: {a.provider === "ollama" ? "Ollama runs alone." : "fallback is off or not applicable."}
            </p>
          )}
        </div>
        <div className="panel p-5">
          <p className="label">Configured → reachable → operational</p>
          <Ladder steps={steps} />
          <dl className="mt-4 grid grid-cols-[max-content_minmax(0,1fr)] gap-x-5 gap-y-2 border-t border-line pt-4 text-xs">
            <dt className="text-ink-4">Analyst routes</dt>
            <dd className="text-ink-2">{a.routes_available ? "offered by the API" : "not offered in this configuration"}</dd>
            <dt className="text-ink-4">Live probe</dt>
            <dd className="text-ink-2">GET /analyst/status · needs {a.status_requires}</dd>
            <dt className="text-ink-4">Provider timeout</dt>
            <dd className="font-mono text-ink-2">{a.timeout_seconds} s</dd>
          </dl>
        </div>
      </div>
    </Block>
  );
}

function ProviderCard({ role, provider, model, credential, missing }: { role: string; provider: string; model: string; credential: string; missing: boolean }) {
  return (
    <div className="panel flex min-w-0 flex-col gap-3 p-5">
      <p className="label">{role}</p>
      <p className="text-lg font-medium text-ink capitalize">{provider}</p>
      {model ? <p className="font-mono text-xs [overflow-wrap:anywhere] text-ink-2">{model}</p> : null}
      <p className={cn("flex items-center gap-2 text-xs", missing ? "text-attention" : "text-ink-3")}>
        <StateDot tone={missing ? "attention" : "neutral"} />
        {credential}
      </p>
    </div>
  );
}

const STEP_MARK: Record<LadderStep["state"], { icon: ReactNode; word: string; style: string }> = {
  yes: { icon: <Check aria-hidden="true" className="size-3.5" />, word: "Yes", style: "border-ok/50 text-ok" },
  no: { icon: <X aria-hidden="true" className="size-3.5" />, word: "No", style: "border-danger/45 text-danger" },
  unchecked: { icon: <Minus aria-hidden="true" className="size-3.5" />, word: "Not checked", style: "border-dashed border-line-strong text-ink-3" },
};

function Ladder({ steps }: { steps: LadderStep[] }) {
  return (
    <ol aria-label="Provider states" className="mt-2 divide-y divide-line/70">
      {steps.map((step) => {
        const mark = STEP_MARK[step.state];
        return (
          <li key={step.key} className="grid grid-cols-[minmax(0,1fr)_auto] items-start gap-x-4 gap-y-1 py-3.5">
            <span className="text-sm font-medium text-ink">{step.label}</span>
            <span className={cn("inline-flex items-center gap-1 rounded-[4px] border px-1.5 py-px text-[0.625rem] font-semibold tracking-[0.12em] uppercase", mark.style)}>
              {mark.icon}
              {mark.word}
            </span>
            <span className="col-span-2 text-xs leading-relaxed text-ink-3">{step.reason}</span>
          </li>
        );
      })}
    </ol>
  );
}

// ------------------------------------------------------------------ 03 access

function Access({ d }: { d: SystemDiagnostics }) {
  const access = d.system.data?.access;
  const f = d.frontend;
  const facts: Fact[] = [
    { label: "Authentication", value: access ? (access.authentication ? "Required (Bearer key)" : "Off (development API)") : "Not reported" },
    {
      label: "This frontend's role",
      value: access ? (access.caller_role ? `${access.caller_role === "reader" ? "Reader" : "Operator"} · identified by the API` : "None (no keys)") : "Not reported",
    },
    { label: "Read key on this frontend", value: f.configured ? "Set on the server (never shown)" : "Not configured" },
    {
      label: "Operator key on this frontend",
      value: f.operatorKeyHeld ? "Held on the server, for the AI analyst only (never shown)" : "Not held",
    },
    { label: "Read-only key on the API", value: access ? (access.read_key_configured ? "Configured" : "Not configured") : "—" },
    { label: "API binding", value: access ? (access.loopback_bound ? "This machine only (loopback)" : "Network address") : "—" },
    { label: "Transport to the API", value: f.transport ? `${f.transport}${f.loopback ? " · local" : " · remote"}` : "—" },
    { label: "Browser origins allowed", value: access ? `${access.cors_origins} (not listed)` : "—" },
  ];
  const headers = d.health.headers;
  return (
    <Block
      id="access"
      index="03"
      title="Access and security"
      subtitle="How the API is protected and what this frontend may do. Keys stay on the server; neither their values nor their fingerprints are shown anywhere."
    >
      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <div className="panel p-5">
          <FactList facts={facts} layout="stacked" className="grid-cols-2 gap-x-8" />
        </div>
        <div className="panel min-w-0 overflow-hidden">
          <table className="w-full table-fixed border-collapse text-left text-sm">
            <caption className="label px-5 pt-5 pb-3 text-left">What each key may do</caption>
            <thead>
              <tr className="border-y border-line text-[0.6875rem] tracking-[0.12em] text-ink-3 uppercase">
                <th scope="col" className="px-5 py-2.5 font-medium">
                  Operation
                </th>
                <th scope="col" className="w-[5.5rem] px-2 py-2.5 text-center font-medium">
                  Read
                </th>
                <th scope="col" className="w-[6rem] px-2 py-2.5 text-center font-medium">
                  Operator
                </th>
              </tr>
            </thead>
            <tbody>
              {PERMISSIONS.map((p) => (
                <tr key={p.operation} className="border-b border-line/60 last:border-0">
                  <td className="px-5 py-2.5 align-top text-xs text-ink-2">
                    {p.operation}
                    {p.note ? <span className="mt-0.5 block text-[0.6875rem] text-ink-4">{p.note}</span> : null}
                  </td>
                  <Allowed on={p.reader} />
                  <Allowed on={p.operator} />
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
      <div className="mt-4 grid gap-4 md:grid-cols-2">
        <div className="panel p-5">
          <p className="label mb-3">Security headers on the readiness answer</p>
          {d.health.status === null ? (
            <p className="text-sm text-ink-3">No answer, so no headers were seen.</p>
          ) : (
            <ul className="grid gap-1.5 text-xs xl:grid-cols-2">
              {OBSERVED_HEADERS.map((name) => (
                <li key={name} className="flex min-w-0 items-center gap-2">
                  <StateDot tone={headers[name] ? "ok" : "offline"} />
                  <span className={cn("truncate font-mono", headers[name] ? "text-ink-2" : "text-ink-4")} title={headers[name] ?? "not seen"}>
                    {name}
                  </span>
                </li>
              ))}
            </ul>
          )}
          <p className="mt-3 text-[0.6875rem] text-ink-4">Strict-Transport-Security is sent by a production API only.</p>
        </div>
        <div className="panel p-5 text-sm text-ink-2">
          <p className="label mb-3">Authentication limitations</p>
          <ul className="space-y-2">
            <li>Two shared keys, not user accounts: the API cannot tell people apart, only reader from operator.</li>
            <li>A key may read every mission: AEGIS is single-tenant and keys are not scoped.</li>
            <li>Reviewer names in the incident audit trail are as entered in the dashboard, not authenticated.</li>
            <li>Keys are rotated by changing the API&apos;s environment; nothing here can change them.</li>
          </ul>
        </div>
      </div>
    </Block>
  );
}

function Allowed({ on }: { on: boolean }) {
  return (
    <td className="px-2 py-2.5 text-center align-top">
      {on ? <Check aria-label="allowed" className="mx-auto size-4 text-ink-2" /> : <X aria-label="not allowed" className="mx-auto size-4 text-ink-4" />}
    </td>
  );
}

// ------------------------------------------------------------------ 04 diagnostics

function Diagnostics({ d, checks }: { d: SystemDiagnostics; checks: CheckView[] }) {
  const access = d.system.data?.access;
  return (
    <Block
      id="diagnostics"
      index="04"
      title="Service diagnostics"
      subtitle="Every check of this visit, with the API's request ID. Open one for its status, error code, timing and the headers it carried."
    >
      <CheckLedger checks={checks} />
      <div className="mt-4 grid gap-4 md:grid-cols-3">
        <MiniPanel label="Rate limits (per key, per minute)">
          {access ? (
            <dl className="grid grid-cols-[minmax(0,1fr)_max-content] gap-y-1.5 text-xs">
              <dt className="text-ink-3">Requests</dt>
              <dd className="font-mono text-ink">{access.rate_limit_per_minute}</dd>
              <dt className="text-ink-3">Analyst questions</dt>
              <dd className="font-mono text-ink">{access.analyst_rate_limit_per_minute}</dd>
              <dt className="text-ink-3">Failed sign-ins (per address)</dt>
              <dd className="font-mono text-ink">{access.failed_auth_limit_per_minute}</dd>
            </dl>
          ) : (
            <p className="text-xs text-ink-3">Not reported.</p>
          )}
          <p className="mt-3 text-[0.6875rem] leading-relaxed text-ink-4">
            {access ? `Counted ${access.rate_limit_scope}. ` : ""}Remaining headroom is not reported; a 429 answer carries Retry-After.
          </p>
        </MiniPanel>
        <MiniPanel label="Timeouts and connectivity">
          <dl className="grid grid-cols-[minmax(0,1fr)_max-content] gap-y-1.5 text-xs">
            <dt className="text-ink-3">This frontend waits</dt>
            <dd className="font-mono text-ink">{d.frontend.timeoutMs ? `${d.frontend.timeoutMs / 1000} s` : "—"}</dd>
            <dt className="text-ink-3">Provider timeout (API)</dt>
            <dd className="font-mono text-ink">{d.system.data ? `${d.system.data.analyst.timeout_seconds} s` : "—"}</dd>
          </dl>
          <p className="mt-3 text-[0.6875rem] leading-relaxed text-ink-4">
            A check that gets no answer within this frontend&apos;s wait is reported as timed out; a refused connection as
            unreachable. A free-plan host may need a minute to wake.
          </p>
        </MiniPanel>
        <MiniPanel label="Errors">
          <p className="text-xs leading-relaxed text-ink-2">
            Every API error is a stable code with a message, and every answer carries an X-Request-ID. Quote the request ID when
            reporting a problem.
          </p>
          <p className="mt-3 text-[0.6875rem] leading-relaxed text-ink-4">
            The API keeps no error history or request log to browse (gap G16); only this visit&apos;s checks are shown.
          </p>
        </MiniPanel>
      </div>
    </Block>
  );
}

function MiniPanel({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="panel min-w-0 p-5">
      <p className="label mb-3">{label}</p>
      {children}
    </div>
  );
}

// ------------------------------------------------------------------ 05 configuration

function Configuration({ d }: { d: SystemDiagnostics }) {
  const s = d.system.data;
  const settings: Fact[] = [
    { label: "Environment", value: s?.api.environment ?? "—" },
    { label: "Log level", value: s?.api.log_level ?? "—" },
    { label: "Database backend", value: s ? `${s.database.backend} · ${s.database.persistent ? "persistent" : "in memory"}` : "—" },
    { label: "Language model", value: s ? (s.analyst.enabled ? `${s.analyst.provider} · ${s.analyst.model}` : "disabled") : "—" },
    { label: "Frontend → API", value: d.frontend.transport ? `${d.frontend.transport}, ${d.frontend.loopback ? "local" : "remote"} (address not shown)` : "not configured" },
    { label: "Frontend wait", value: d.frontend.timeoutMs ? `${d.frontend.timeoutMs / 1000} s` : "—" },
  ];
  return (
    <Block
      id="configuration"
      index="05"
      title="Configuration and limitations"
      subtitle="Safe settings only: names of providers and modes, never a key, token, URL or host. Integrations are marked as checked now or declared by this build."
    >
      {!d.frontend.configured ? (
        <div role="alert" className="mb-4 rounded-[var(--radius-panel)] border border-danger/30 bg-danger/[0.04] px-6 py-5 text-sm">
          <p className="font-medium text-ink">This frontend&apos;s server configuration is incomplete.</p>
          <ul className="mt-2 space-y-1 font-mono text-xs text-ink-2">
            {d.frontend.problems.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
          <p className="mt-2 text-ink-3">Set them in web/.env.local (see web/README.md). Values are never shown here.</p>
        </div>
      ) : null}
      <div className="grid gap-4 xl:grid-cols-[minmax(0,0.9fr)_minmax(0,1.1fr)]">
        <div className="panel p-5">
          <p className="label mb-4">Settings in effect</p>
          <FactList facts={settings} layout="stacked" className="grid-cols-2 gap-x-8" />
        </div>
        <div className="panel min-w-0 p-5">
          <p className="label mb-4">Integrations</p>
          {s ? (
            <ul className="divide-y divide-line/70" aria-label="Integrations">
              {s.components.map((c) => (
                <li key={c.name} className="grid grid-cols-[minmax(0,1fr)_auto] gap-x-4 gap-y-1 py-3 first:pt-0 last:pb-0">
                  <span className="flex items-center gap-2 text-sm text-ink">
                    <StateDot tone={componentTone(c.state)} />
                    {c.name}
                  </span>
                  <span
                    className={cn(
                      "inline-flex items-center self-start rounded-[4px] border px-1.5 py-px text-[0.625rem] font-semibold tracking-[0.12em] uppercase",
                      c.probed ? "border-line-strong text-ink-2" : "border-dashed border-line-strong text-ink-3",
                    )}
                  >
                    {c.probed ? "Checked now" : "Declared"}
                  </span>
                  <span className="col-span-2 text-xs text-ink-3">
                    <span className="font-mono text-ink-4">{c.state}</span> · {c.detail}
                  </span>
                </li>
              ))}
            </ul>
          ) : (
            <Unavailable check={d.system}>Integration status is read from GET /system/status, which did not answer.</Unavailable>
          )}
        </div>
      </div>
      <div className="mt-4 panel p-5">
        <p className="label mb-3">{s ? "Limitations, as the API reports them" : "Known limitations"}</p>
        <ul className="grid gap-x-8 gap-y-2 text-sm text-ink-2 md:grid-cols-2">
          {(s?.limitations ?? KNOWN_LIMITATIONS).map((item) => (
            <li key={item} className="flex gap-3">
              <span aria-hidden="true" className="mt-2 size-1 shrink-0 rounded-full bg-ink-4" />
              {item}
            </li>
          ))}
        </ul>
      </div>
    </Block>
  );
}

/** Shown only when the API's own list could not be read (an older API, or no answer). */
const KNOWN_LIMITATIONS = [
  "No metrics: request counts, latency history and error rates are not recorded by the API (G16).",
  "No request or error log to browse; request IDs are returned but not stored (G16).",
  "No rate-limit headroom: only the configured limits are known (G17).",
  "Provider reachability needs the operator key, which this frontend holds only for the AI analyst, if at all.",
];

function componentTone(state: string): StateTone {
  if (state === "CONNECTED") return "ok";
  if (state === "ERROR") return "danger";
  if (state === "NOT CONFIGURED") return "attention";
  return "offline";
}

function Unavailable({ check, children }: { check: Probe; children: ReactNode }) {
  return (
    <div role="status" className="rounded-[var(--radius-panel)] border border-dashed border-line-strong px-5 py-4 text-sm">
      <p className="text-ink-2">{children}</p>
      <p className="mt-1 font-mono text-xs text-ink-3">
        {check.status !== null ? `HTTP ${check.status}` : outcomeWords(check)}
        {check.code ? ` · ${check.code}` : ""}
        {check.requestId ? ` · request ${check.requestId}` : ""}
      </p>
    </div>
  );
}

function ConsoleSkeleton() {
  return (
    <div aria-busy="true" aria-label="Running the checks">
      <div className="border-y border-line py-8">
        <Skeleton className="h-3 w-28" />
        <Skeleton className="mt-4 h-8 w-64" />
        <Skeleton className="mt-3 h-4 w-96 max-w-full" />
      </div>
      <div className="mt-10 grid gap-4 md:grid-cols-2 xl:grid-cols-4">
        {[0, 1, 2, 3].map((i) => (
          <div key={i} className="panel p-5">
            <Skeleton className="h-3 w-20" />
            <Skeleton className="mt-4 h-5 w-28" />
            <Skeleton className="mt-6 h-3 w-full" />
          </div>
        ))}
      </div>
    </div>
  );
}
