import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { LegacySummary } from "../types";
import { LegacyCoverage } from "./DashboardPage";

const mocks = vi.hoisted(() => ({ importLegacy: vi.fn() }));
vi.mock("../api", async (orig) => {
  const real = await orig<typeof import("../api")>();
  return { ...real, api: { ...real.api, importLegacy: mocks.importLegacy } };
});

afterEach(cleanup);

const imported: LegacySummary = {
  imported: true,
  photos_total: 486,
  photos_with: 368,
  photos_without: 118,
  coverage_percent: 75.7,
  batch: { batch_id: 1, source_name: "arabic gravestones ground truth.txt", imported_at: "t" },
  records: 391,
  records_matched: 371,
  records_unmatched: 20,
  photos_with_multiple_records: 3,
  photos_with_contradictions: 7,
  protected_photos: 20,
  decisions: { accepted: 2, edited: 1, rejected: 4 },
};

describe("LegacyCoverage", () => {
  it("shows coverage separately from verified progress and links to the library filters", () => {
    render(
      <MemoryRouter>
        <LegacyCoverage s={imported} onImported={() => {}} />
      </MemoryRouter>,
    );
    expect(screen.getByText("75.7%")).toBeTruthy();
    expect(screen.getByText(/unverified · separate from verified progress/)).toBeTruthy();
    expect(screen.getByText(/391 records \(371 matched, 20 without a photo\)/)).toBeTruthy();
    expect(screen.getByText(/2 accepted, 1 edited, 4 rejected/)).toBeTruthy();
    expect(screen.getByText(/20 photos are held out with the benchmark/)).toBeTruthy();
    expect(screen.getByText("photos with legacy annotations").closest("a")?.getAttribute("href")).toBe("/library?legacy=with");
    expect(screen.getByText("photos without").closest("a")?.getAttribute("href")).toBe("/library?legacy=without");
  });

  it("offers the import when the file has not been imported yet", async () => {
    mocks.importLegacy.mockResolvedValue({ records: 391, matched: 371, unmatched: 20, already_imported: false, backup: "b" });
    const onImported = vi.fn();
    render(
      <MemoryRouter>
        <LegacyCoverage s={{ imported: false, photos_total: 486, photos_with: 0, photos_without: 486, coverage_percent: 0 }} onImported={onImported} />
      </MemoryRouter>,
    );
    expect(screen.getByText(/has not been imported yet/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Import legacy file/ }));
    await waitFor(() => expect(onImported).toHaveBeenCalled());
  });
});
