// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { IncidentQueue } from "@/components/incidents/incident-queue";
import { MissionRegistry } from "@/components/missions/registry";
import { ProvenanceTags, ReviewBadge, SeverityMarker } from "@/components/ui/marks";
import { ApiFailureState } from "@/components/ui/states";
import { fleetSummaries } from "@/lib/command";
import { incident, mission } from "@/test/fixtures";

vi.mock("next/navigation", () => ({ useSearchParams: () => new URLSearchParams(window.location.search) }));
vi.mock("next/link", () => ({
  // transitionTypes is a Next.js Link prop, not an anchor attribute: drop it
  default: ({ href, children, transitionTypes, ...rest }: { href: string; children: React.ReactNode; transitionTypes?: string[] }) => {
    void transitionTypes;
    return (
      <a href={href} {...rest}>
        {children}
      </a>
    );
  },
}));

afterEach(cleanup);

describe("integrity marks", () => {
  it("never shows severity by colour alone", () => {
    render(<SeverityMarker level="CRITICAL" />);
    expect(screen.getByText("CRITICAL")).toBeTruthy();
    expect(screen.getByText("◆")).toBeTruthy();
  });

  it("labels provenance in words, with an explanation", () => {
    render(<ProvenanceTags kinds={["stored", "simulated", "model"]} />);
    expect(screen.getByText("Simulated").getAttribute("title")).toMatch(/not a real flight/);
    expect(screen.getByText("Model output").getAttribute("title")).toMatch(/language model/);
  });

  it("names review statuses in plain words", () => {
    render(<ReviewBadge status="FALSE_ALARM" />);
    expect(screen.getByText("False alarm")).toBeTruthy();
  });

  it("explains an API failure with its code and request ID", () => {
    render(
      <ApiFailureState
        failure={{ ok: false, kind: "unavailable", status: 503, code: "DATABASE_UNAVAILABLE", message: "Database down.", requestId: "abc123", retryAfterSeconds: null, path: "/x" }}
      />,
    );
    expect(screen.getByRole("alert").textContent).toMatch(/unavailable/i);
    expect(screen.getByText("DATABASE_UNAVAILABLE")).toBeTruthy();
    expect(screen.getByText("abc123")).toBeTruthy();
  });
});

describe("incident queue", () => {
  const rows = [
    incident({ incident_id: "AEGIS-SYN-010-I003", level: "CRITICAL", title: "Fire detected at Zone C" }),
    incident({ incident_id: "AEGIS-SYN-006-I005", mission_id: "AEGIS-SYN-006", level: "HIGH", title: "Drone battery low", review_status: "RESOLVED" }),
  ];
  const missions = [mission(), mission({ mission_id: "AEGIS-SYN-006", mission_name: "Night patrol" })];

  it("lists incidents in queue order with links to their dossiers", () => {
    window.history.replaceState(null, "", "/incidents");
    render(<IncidentQueue incidents={rows} missions={missions} />);
    const links = within(screen.getByRole("table")).getAllByRole("link");
    expect(links.map((a) => a.getAttribute("href"))).toEqual(["/incidents/AEGIS-SYN-010-I003", "/incidents/AEGIS-SYN-006-I005"]);
  });

  it("filters instantly and records the filter in the URL", () => {
    window.history.replaceState(null, "", "/incidents");
    render(<IncidentQueue incidents={rows} missions={missions} />);
    fireEvent.click(screen.getByRole("button", { name: /HIGH/ }));
    expect(within(screen.getByRole("table")).getAllByRole("link")).toHaveLength(1);
    expect(window.location.search).toBe("?level=HIGH");
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "nothing matches this" } });
    expect(screen.getByText("No incident matches these filters.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Clear/ }));
    expect(within(screen.getByRole("table")).getAllByRole("link")).toHaveLength(2);
    expect(window.location.search).toBe("");
  });

  it("restores a filter from a shared link", () => {
    window.history.replaceState(null, "", "/incidents?review=RESOLVED");
    render(<IncidentQueue incidents={rows} missions={missions} />);
    expect(within(screen.getByRole("table")).getAllByRole("link").map((a) => a.textContent)).toEqual(["Drone battery low"]);
  });
});

describe("mission registry", () => {
  const missions = [
    mission(),
    mission({
      mission_id: "AEGIS-SYN-007",
      mission_name: "Dawn patrol - battery fault (simulated)",
      status: "FAILED",
      failure_reason: "Battery fault; returned to base",
      started_at: "2026-12-02T05:00:00",
    }),
  ];
  const incidents = [incident(), incident({ incident_id: "AEGIS-SYN-010-I004", level: "HIGH", review_status: "RESOLVED" })];
  const summaries = fleetSummaries(
    missions.map((m) => m.mission_id),
    incidents,
  );

  it("lists missions most recent first, links each record and states a failure reason", () => {
    window.history.replaceState(null, "", "/missions");
    render(<MissionRegistry missions={missions} incidents={summaries} />);
    const links = within(screen.getByRole("table")).getAllByRole("link");
    expect(links.map((a) => a.getAttribute("href"))).toEqual(["/missions/AEGIS-SYN-010", "/missions/AEGIS-SYN-007"]);
    expect(screen.getByText("Battery fault; returned to base")).toBeTruthy();
    expect(screen.getByText("1 awaiting review")).toBeTruthy();
  });

  it("filters by status and text, and keeps the filter in the URL", () => {
    window.history.replaceState(null, "", "/missions");
    render(<MissionRegistry missions={missions} incidents={summaries} />);
    fireEvent.click(within(screen.getByRole("group", { name: "Status" })).getByRole("button", { name: /Failed/ }));
    expect(within(screen.getByRole("table")).getAllByRole("link")).toHaveLength(1);
    expect(window.location.search).toBe("?status=FAILED");
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "grain" } });
    expect(screen.getByText("No mission matches these filters.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Clear/ }));
    expect(window.location.search).toBe("");
  });

  it("says when incident counts could not be read instead of showing zero", () => {
    window.history.replaceState(null, "", "/missions?source=simulated");
    render(<MissionRegistry missions={missions} incidents={null} />);
    expect(screen.getAllByText("not read")).toHaveLength(2);
    expect(screen.getAllByText("—").length).toBeGreaterThan(0);
  });
});
