import { Suspense } from "react";

import { StateDot, type StateTone } from "@/components/ui/marks";
import { getHealth } from "@/server/api/aegis";

/**
 * The global status line. Every item states its basis: PROBED (asked the API just now), CONFIGURED
 * (this frontend's own settings) or DECLARED (a fact about this build). Nothing pulses or claims to
 * be live.
 */

interface Item {
  label: string;
  value: string;
  tone: StateTone;
  basis: "probed" | "configured" | "declared";
  detail: string;
}

function StatusItem({ item }: { item: Item }) {
  return (
    <li className="flex items-center gap-2 whitespace-nowrap" title={item.detail}>
      <StateDot tone={item.tone} />
      <span className="text-[0.625rem] font-semibold tracking-[0.14em] text-ink-3 uppercase">{item.label}</span>
      <span className="text-xs text-ink">{item.value}</span>
      <span className="text-[0.625rem] text-ink-4">{item.basis}</span>
    </li>
  );
}

const STATIC_ITEMS: Item[] = [
  {
    label: "Access",
    value: "Read-only key",
    tone: "neutral",
    basis: "configured",
    detail: "This frontend holds the API's read key: it cannot change stored records.",
  },
  {
    label: "Sensors",
    value: "None connected",
    tone: "offline",
    basis: "declared",
    detail: "No drone, camera or video stream is connected to this build.",
  },
];

async function ProbedItems() {
  const health = await getHealth();
  const checkedAt = new Date().toISOString().slice(11, 19);
  let api: Item;
  let store: Item;
  if (!health.ok) {
    api = {
      label: "AEGIS API",
      value: health.kind === "unconfigured" ? "Not configured" : "Unreachable",
      tone: "danger",
      basis: "probed",
      detail: health.message,
    };
    store = { label: "Database", value: "Unknown", tone: "offline", basis: "probed", detail: "The API did not answer." };
  } else {
    const db = health.data.database;
    api = {
      label: "AEGIS API",
      value: health.data.status === "ok" ? "Online" : "Degraded",
      tone: health.data.status === "ok" ? "ok" : "attention",
      basis: "probed",
      detail: `API ${health.data.api_version ?? ""} answered its health check at ${checkedAt} UTC.`,
    };
    store = {
      label: "Database",
      value: db.status === "available" ? (db.persistent === false ? "In-memory" : "Available") : "Unavailable",
      tone: db.status === "available" ? (db.persistent === false ? "attention" : "ok") : "danger",
      basis: "probed",
      detail:
        db.persistent === false
          ? "The API is running on an in-memory database: nothing it stores survives a restart."
          : "Reported by the API's health check.",
    };
  }
  return (
    <>
      <StatusItem item={api} />
      <StatusItem item={store} />
      <li className="ml-auto hidden font-mono text-[0.6875rem] text-ink-4 xl:block">checked {checkedAt} UTC</li>
    </>
  );
}

export function StatusStrip() {
  return (
    <div
      style={{ viewTransitionName: "aegis-status" }}
      className="border-b border-line/70 bg-obsidian/40 px-5 py-2.5 backdrop-blur-md sm:px-6 lg:px-12"
    >
      <ul
        className="edge-fade flex items-center gap-x-7 overflow-x-auto whitespace-nowrap [scrollbar-width:none]"
        aria-label="Platform status"
      >
        <Suspense
          fallback={
            <li className="flex items-center gap-2 text-xs text-ink-4">
              <StateDot tone="offline" /> Checking the AEGIS API…
            </li>
          }
        >
          <ProbedItems />
        </Suspense>
        {STATIC_ITEMS.map((item) => (
          <StatusItem key={item.label} item={item} />
        ))}
      </ul>
    </div>
  );
}
