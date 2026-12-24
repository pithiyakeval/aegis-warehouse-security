// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { IntegrityLadder, IntegrityMark, KindTag, RecordTree } from "@/components/evidence/evidence-marks";
import { EvidenceLookup, RegistryWorkbench } from "@/components/evidence/registry-controls";
import { EMPTY_EVIDENCE_SEARCH, integritySteps, recordTree } from "@/lib/evidence";

const router = { push: vi.fn(), replace: vi.fn() };
vi.mock("next/navigation", () => ({ useRouter: () => router }));

afterEach(() => {
  cleanup();
  router.push.mockReset();
  router.replace.mockReset();
});

const missions = [
  { id: "AEGIS-SYN-010", name: "Grain storage fire (simulated)" },
  { id: "AEGIS-SYN-007", name: "Battery fault (simulated)" },
];

describe("evidence marks", () => {
  it("shows coverage in words, never as verified, and explains it on hover", () => {
    const { container } = render(
      <>
        <IntegrityMark scope="ANALYSIS_INPUT" />
        <IntegrityMark scope="NOT_COVERED" />
        <KindTag kind="AUDIT" />
      </>,
    );
    expect(screen.getByText("Fingerprint recorded").closest("[title]")?.getAttribute("title")).toMatch(/not checked/i);
    expect(screen.getByText("Verification unavailable")).toBeTruthy();
    expect(screen.getByText("Review action")).toBeTruthy();
    expect(container.textContent).not.toMatch(/verified/i);
  });

  it("lists the four integrity states with checked as no and verified as not claimed", () => {
    render(<IntegrityLadder steps={integritySteps("ANALYSIS_OUTPUT")} />);
    const items = within(screen.getByRole("list", { name: "Integrity states" })).getAllByRole("listitem");
    expect(items.map((li) => li.textContent)).toEqual([
      expect.stringMatching(/^Fingerprint recordedYes/),
      expect.stringMatching(/^Fingerprint checkedNo/),
      expect.stringMatching(/^Integrity verifiedNot claimed/),
      expect.stringMatching(/^Verification unavailableNo/),
    ]);
  });

  it("renders a stored record verbatim, nulls included", () => {
    render(<RecordTree label="record" value={recordTree({ description: "Light smoke <b>", image_reference: null, level: 4 })} />);
    const group = screen.getByRole("group", { name: "record" });
    expect(within(group).getByText("Light smoke <b>")).toBeTruthy();
    expect(within(group).getByText("null")).toBeTruthy();
    expect(within(group).getByText("4")).toBeTruthy();
    expect(group.querySelector("b")).toBeNull();
  });
});

describe("registry controls", () => {
  it("sends filters to the address, which the server reads; kinds apply at once", () => {
    render(
      <RegistryWorkbench search={EMPTY_EVIDENCE_SEARCH} ignored={[]} missions={missions} pages={{ page: 1, totalPages: 3 }}>
        <p>results</p>
      </RegistryWorkbench>,
    );
    fireEvent.click(within(screen.getByRole("group", { name: "Kind" })).getByRole("button", { name: "Rule hits" }));
    expect(router.replace).toHaveBeenLastCalledWith("/evidence?kind=RULE_HIT", { scroll: false });

    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "  smoke " } });
    fireEvent.change(screen.getByRole("combobox", { name: "Mission" }), { target: { value: "AEGIS-SYN-010" } });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    expect(router.replace).toHaveBeenLastCalledWith("/evidence?kind=RULE_HIT&mission=AEGIS-SYN-010&q=smoke", { scroll: false });
  });

  it("pages through the API's answer and disables the ends", () => {
    render(
      <RegistryWorkbench search={{ ...EMPTY_EVIDENCE_SEARCH, q: "smoke" }} ignored={[]} missions={missions} pages={{ page: 1, totalPages: 3 }}>
        <p>results</p>
      </RegistryWorkbench>,
    );
    const nav = screen.getByRole("navigation", { name: "Registry pages" });
    expect((within(nav).getByRole("button", { name: /Newer/ }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(within(nav).getByRole("button", { name: /Older/ }));
    expect(router.push).toHaveBeenLastCalledWith("/evidence?q=smoke&page=2", { scroll: false });
    fireEvent.click(screen.getByRole("button", { name: /Clear/ }));
    expect(router.replace).toHaveBeenLastCalledWith("/evidence", { scroll: false });
  });

  it("reports address values it did not use", () => {
    render(
      <RegistryWorkbench search={EMPTY_EVIDENCE_SEARCH} ignored={["the page number is not valid"]} missions={missions} pages={null}>
        <p>results</p>
      </RegistryWorkbench>,
    );
    expect(screen.getByRole("status").textContent).toContain("the page number is not valid");
    expect(screen.queryByRole("navigation", { name: "Registry pages" })).toBeNull();
  });

  it("opens a well-formed evidence ID and refuses a malformed one without sending it", () => {
    render(<EvidenceLookup />);
    const input = screen.getByRole("textbox", { name: "Examine an evidence ID" });
    fireEvent.change(input, { target: { value: "not an id!" } });
    fireEvent.click(screen.getByRole("button", { name: /Examine/ }));
    expect(router.push).not.toHaveBeenCalled();
    expect(input.getAttribute("aria-invalid")).toBe("true");
    expect(screen.getByText(/That is not an evidence ID/)).toBeTruthy();

    fireEvent.change(input, { target: { value: " AEGIS-SYN-010-F005461-H01 " } });
    fireEvent.click(screen.getByRole("button", { name: /Examine/ }));
    expect(router.push).toHaveBeenCalledWith("/evidence/AEGIS-SYN-010-F005461-H01");
  });
});
