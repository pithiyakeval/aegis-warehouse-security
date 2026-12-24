/**
 * The operator workflows (docs/NEXTJS_MIGRATION.md §8). `availability` says honestly where each one
 * runs today: in this frontend, still in the Streamlit dashboard, or not built yet.
 */

export type Availability = "available" | "streamlit" | "planned";
export type IconName = "radar" | "shield" | "plane" | "microscope" | "brain" | "gauge" | "server" | "flask";

export interface Workflow {
  slug: string;
  href: string;
  label: string;
  icon: IconName;
  availability: Availability;
  summary: string;
  /** What the AEGIS API offers this workspace today (facts from the Phase 0 inventory). */
  apiToday: string;
  /** What is missing before it can move (gap IDs from the Phase 0 report). */
  gaps: string[];
  milestone: string;
}

export interface WorkflowGroup {
  label: string;
  items: Workflow[];
}

export const WORKFLOW_GROUPS: WorkflowGroup[] = [
  {
    label: "Operations",
    items: [
      {
        slug: "command",
        href: "/command",
        label: "Command Centre",
        icon: "radar",
        availability: "available",
        summary: "Operational awareness across missions, incidents, review activity and platform readiness.",
        apiToday: "Mission list, API and database health, analyst status.",
        gaps: ["G1 fleet-wide incident list"],
        milestone: "UI-3",
      },
      {
        slug: "incidents",
        href: "/incidents",
        label: "Incident Intelligence",
        icon: "shield",
        availability: "available",
        summary: "The incident queue and case dossiers: timeline, evidence chain, frames, notifications, review, provenance.",
        apiToday: "Per-mission incident lists, incident dossiers, reviews (read only).",
        gaps: ["G1 fleet-wide incident list (the queue is assembled per mission for now)"],
        milestone: "Foundation, completed in UI-1",
      },
      {
        slug: "missions",
        href: "/missions",
        label: "Mission Control",
        icon: "plane",
        availability: "available",
        summary: "The mission registry and mission records: patrol, recorded flight, frames, telemetry, events, frame evidence and provenance.",
        apiToday: "Missions, mission detail, frames with correlation, frame search, telemetry, events, analysis header, frame evidence.",
        gaps: [
          "G7 media endpoint for frame images",
          "G9 analysis status in the mission list",
          "G10 mission filters (the registry filters on the client)",
        ],
        milestone: "UI-4, Mission Control",
      },
    ],
  },
  {
    label: "Intelligence",
    items: [
      {
        slug: "evidence",
        href: "/evidence",
        label: "Evidence Laboratory",
        icon: "microscope",
        availability: "available",
        summary:
          "The evidence registry and record examination: stored records, relationships, fingerprint coverage, recorded handling and provenance.",
        apiToday: "Evidence registry (GET /evidence), evidence-ID resolver, mission detail, incident review.",
        gaps: ["G13 no per-record fingerprint", "G14 no chain-of-custody model", "G7 no media", "G15 no read-only integrity check (proposed)"],
        milestone: "UI-5, Evidence Laboratory",
      },
      {
        slug: "analyst",
        href: "/analyst",
        label: "AI Analyst",
        icon: "brain",
        availability: "available",
        summary:
          "Questions answered by a language model that calls read-only evidence tools; every citation is validated by AEGIS.",
        apiToday:
          "Questions and resumption (operator key, rate limited), with tool trace, model calls, findings, citations, confidence and limitations.",
        gaps: [
          "G4 stored investigation history (an investigation lives in its browser tab)",
          "An operator login before the operator key is used",
          "The trace is returned with the answer, not streamed",
        ],
        milestone: "UI-7, AI Analyst",
      },
      {
        slug: "evaluations",
        href: "/evaluations",
        label: "Agent Evaluations",
        icon: "gauge",
        availability: "available",
        summary: "Performance, grounding and reliability of the AI analyst, measured against known evidence.",
        apiToday: "Local case registry and deterministic Analyst checks.",
        gaps: ["No semantic judge or token usage"],
        milestone: "UI-7",
      },
    ],
  },
  {
    label: "Platform",
    items: [
      {
        slug: "system",
        href: "/system",
        label: "System Operations",
        icon: "server",
        availability: "available",
        summary: "Infrastructure and integration readiness: what is configured, connected, probed or unavailable.",
        apiToday: "API liveness and readiness, system status (read key, no secrets), analyst status (operator key).",
        gaps: ["G16 no metrics, request log or error history", "G17 no rate-limit headroom"],
        milestone: "UI-6, System Operations",
      },
      {
        slug: "simulation",
        href: "/simulation",
        label: "Simulation Lab",
        icon: "flask",
        availability: "available",
        summary: "Simulated mission playback with optional operator-approved local storage.",
        apiToday: "Local scenario execution through the in-memory mission engine.",
        gaps: ["Session runs require explicit local operator approval to persist"],
        milestone: "UI-8",
      },
    ],
  },
];

export const WORKFLOWS: Workflow[] = WORKFLOW_GROUPS.flatMap((group) => group.items);

export function workflowBySlug(slug: string): Workflow | undefined {
  return WORKFLOWS.find((workflow) => workflow.slug === slug);
}

export function workflowForPath(pathname: string): Workflow | undefined {
  return WORKFLOWS.find((workflow) => pathname === workflow.href || pathname.startsWith(`${workflow.href}/`));
}

export const AVAILABILITY_LABEL: Record<Availability, string> = {
  available: "",
  streamlit: "Streamlit",
  planned: "Planned",
};
