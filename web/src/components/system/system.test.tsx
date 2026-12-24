// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CheckLedger, RunChecks } from "@/components/system/system-controls";
import type { CheckView } from "@/lib/system";

const router = { refresh: vi.fn() };
vi.mock("next/navigation", () => ({ useRouter: () => router }));

afterEach(() => {
  cleanup();
  router.refresh.mockReset();
});

const checks: CheckView[] = [
  {
    key: "health",
    label: "Readiness",
    path: "/health",
    credential: "none",
    outcome: "http_error",
    status: 503,
    durationMs: 120,
    requestId: "0123456789abcdef0123456789abcdef",
    code: "database_unavailable",
    message: "The database did not answer.",
    retryAfterSeconds: null,
    headers: { "x-frame-options": "DENY" },
    contractProblem: null,
    checkedAt: "2026-12-16T10:00:00+00:00",
  },
  {
    key: "analyst",
    label: "Provider probe",
    path: "/analyst/status",
    credential: "read key",
    outcome: "skipped",
    status: null,
    durationMs: null,
    requestId: null,
    code: null,
    message: null,
    retryAfterSeconds: null,
    headers: {},
    contractProblem: null,
    checkedAt: "2026-12-16T10:00:00+00:00",
    skippedBecause: "Needs the operator key, which this frontend does not hold.",
  },
];

describe("system controls", () => {
  it("re-runs the checks through a server refresh", () => {
    render(<RunChecks />);
    fireEvent.click(screen.getByRole("button", { name: "Run checks again" }));
    expect(router.refresh).toHaveBeenCalledTimes(1);
  });

  it("lists each check with its outcome, time and request ID", () => {
    render(<CheckLedger checks={checks} />);
    const table = screen.getByRole("table", { name: "Checks run on this visit" });
    expect(within(table).getByText("GET /api/v1/health · no key")).toBeTruthy();
    expect(within(table).getByText("database_unavailable")).toBeTruthy();
    expect(within(table).getByText("120 ms")).toBeTruthy();
    expect(within(table).getByText("0123456789abcdef0123456789abcdef")).toBeTruthy();
    expect(within(table).getByText("Not sent")).toBeTruthy();
  });

  it("opens the inspector with the API's message and the headers seen", () => {
    render(<CheckLedger checks={checks} />);
    fireEvent.click(screen.getByRole("button", { name: "Inspect the readiness check" }));
    const dialog = screen.getByRole("dialog", { name: "Readiness" });
    expect(within(dialog).getByText("The database did not answer.")).toBeTruthy();
    expect(within(dialog).getByText("503")).toBeTruthy();
    expect(within(dialog).getByText("x-frame-options")).toBeTruthy();
    expect(within(dialog).getByText(/never shown/)).toBeTruthy();
  });

  it("returns focus to the row that opened the inspector", async () => {
    render(<CheckLedger checks={checks} />);
    const opener = screen.getByRole("button", { name: "Inspect the readiness check" });
    opener.focus();
    fireEvent.click(opener);
    const dialog = screen.getByRole("dialog", { name: "Readiness" });
    fireEvent.keyDown(dialog, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(document.activeElement).toBe(opener);
  });

  it("says why a check was not sent", () => {
    render(<CheckLedger checks={checks} />);
    fireEvent.click(screen.getByRole("button", { name: "Inspect the provider probe check" }));
    const dialog = screen.getByRole("dialog", { name: "Provider probe" });
    expect(within(dialog).getByText(/does not hold/)).toBeTruthy();
    expect(within(dialog).getByText("no answer")).toBeTruthy();
  });
});
