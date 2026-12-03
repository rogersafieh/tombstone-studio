import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../api";
import type { Annotation, LegacyItem, LegacyPanelData } from "../types";
import { LegacyPanel } from "./LegacyPanel";

const mocks = vi.hoisted(() => ({ legacyPanel: vi.fn(), reviewLegacy: vi.fn() }));
vi.mock("../api", async (orig) => {
  const real = await orig<typeof import("../api")>();
  return { ...real, api: { ...real.api, legacyPanel: mocks.legacyPanel, reviewLegacy: mocks.reviewLegacy } };
});

const item = (over: Partial<LegacyItem>): LegacyItem => ({
  key: "1:name",
  record_id: 1,
  label: "Name",
  value: "שרה כהן",
  calendar: "unknown",
  targets: ["full_name", "notes"],
  default_target: "full_name",
  field_ids: [1, 2],
  source_keys: ["firstName", "lastName"],
  cls: "name",
  flags: [],
  requires_edit: false,
  other_values: [],
  decision: null,
  ...over,
});

const panel = (over: Partial<LegacyPanelData> = {}): LegacyPanelData => ({
  photo_id: 5,
  has_legacy: true,
  protected: false,
  split: "train",
  record_count: 1,
  batch: { batch_id: 1, source_name: "legacy.txt", source_sha256: "x", imported_at: "t" },
  records: [
    {
      id: 1,
      image_line: 1,
      gt_line: 2,
      gt_image_path: "arabic gravestones/Cem/100 - x.jpg",
      gt_file_name: "100 - x.jpg",
      match_tier: "T1 exact folder + file name",
      raw_text: "firstName: שרה",
      flags: [],
      fields: [{ id: 1, order: 1, key: "firstName", value: "שרה", cls: "name" }],
    },
  ],
  items: [item({})],
  conflicts: [],
  siblings: [],
  ...over,
});

const annotation = { photo_id: 5, status: "in_progress", version: 1 } as unknown as Annotation;

function mount(props: Partial<Parameters<typeof LegacyPanel>[0]> = {}, expand = true) {
  const onApplied = vi.fn();
  const beforeApply = vi.fn().mockResolvedValue(true);
  render(
    <LegacyPanel
      photoId={5}
      verified={false}
      current={{}}
      language="hebrew"
      beforeApply={beforeApply}
      version={() => 0}
      onApplied={onApplied}
      {...props}
    />,
  );
  // The panel is collapsed by default; most tests need it open.
  if (expand) fireEvent.click(screen.getByRole("button", { name: /Reference Data/ }));
  return { onApplied, beforeApply };
}

beforeEach(() => {
  mocks.legacyPanel.mockReset();
  mocks.reviewLegacy.mockReset();
  localStorage.clear();
});
afterEach(cleanup);

describe("LegacyPanel", () => {
  it("is collapsed by default, keeps the title and an Unverified badge, and explains itself in a tooltip", async () => {
    mocks.legacyPanel.mockResolvedValue(panel());
    mount({}, false);
    await waitFor(() => expect(mocks.legacyPanel).toHaveBeenCalled());
    const toggle = screen.getByRole("button", { name: /Reference Data/ });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(screen.getByText("Unverified")).toBeTruthy();
    expect(screen.queryByText(/Legacy ground truth/)).toBeNull();
    expect(screen.queryByText("שרה כהן")).toBeNull();
    expect(screen.queryByRole("button", { name: /Accept/ })).toBeNull();
    expect(screen.getByRole("img", { name: /Nothing is applied unless you accept or edit it/ })).toBeTruthy();
  });

  it("labels legacy data as unverified and shows the value next to the actions", async () => {
    mocks.legacyPanel.mockResolvedValue(panel());
    mount();
    expect(await screen.findByText("שרה כהן")).toBeTruthy();
    expect(screen.getByText("Unverified")).toBeTruthy();
    expect(screen.getByRole("button", { name: /Accept/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: /Edit/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: /Reject/ })).toBeTruthy();
  });

  it("shows Hebrew-letter names in Arabic script and applies them as an edited value", async () => {
    mocks.legacyPanel.mockResolvedValue(panel({ items: [item({ value: "ג'סאן קנפאני" })] }));
    mocks.reviewLegacy.mockResolvedValue({ annotation, review: { id: 1, decision: "edited", target: "full_name" } });
    const { onApplied } = mount({ language: "arabic" });
    expect(await screen.findByText("جسان قنفاني")).toBeTruthy();
    expect(screen.getByText("ג'סאן קנפאני")).toBeTruthy(); // original kept, small
    fireEvent.click(screen.getByRole("button", { name: /Accept/ }));
    await waitFor(() => expect(onApplied).toHaveBeenCalled());
    expect(mocks.reviewLegacy).toHaveBeenCalledWith(5, expect.objectContaining({
      decision: "edited", target: "full_name", value: { value: "جسان قنفاني" },
    }));
  });

  it("keeps the Hebrew spelling for Hebrew stones", async () => {
    mocks.legacyPanel.mockResolvedValue(panel({ items: [item({ value: "ג'סאן קנפאני" })] }));
    mount({ language: "hebrew" });
    expect(await screen.findByText("ג'סאן קנפאני")).toBeTruthy();
    expect(screen.queryByText("جسان قنفاني")).toBeNull();
  });

  it("accepting saves pending edits first, sends the item and hands the annotation back", async () => {
    mocks.legacyPanel.mockResolvedValue(panel());
    mocks.reviewLegacy.mockResolvedValue({ annotation, review: { id: 1, decision: "accepted", target: "full_name" } });
    const { onApplied, beforeApply } = mount();
    fireEvent.click(await screen.findByRole("button", { name: /Accept/ }));
    await waitFor(() => expect(onApplied).toHaveBeenCalledWith(annotation));
    expect(beforeApply).toHaveBeenCalled();
    expect(mocks.reviewLegacy).toHaveBeenCalledWith(5, {
      item_key: "1:name",
      decision: "accepted",
      target: "full_name",
      value: null,
      expected_version: 0,
      replace: false,
    });
  });

  it("rejecting changes nothing in the annotation", async () => {
    mocks.legacyPanel.mockResolvedValue(panel());
    mocks.reviewLegacy.mockResolvedValue({ annotation, review: { id: 1, decision: "rejected", target: null } });
    const { onApplied, beforeApply } = mount();
    fireEvent.click(await screen.findByRole("button", { name: /Reject/ }));
    await waitFor(() => expect(mocks.reviewLegacy).toHaveBeenCalled());
    expect(onApplied).not.toHaveBeenCalled();
    expect(beforeApply).not.toHaveBeenCalled();
  });

  it("editing sends the typed value, and dates carry the chosen calendar", async () => {
    mocks.legacyPanel.mockResolvedValue(
      panel({
        items: [
          item({
            key: "1:death",
            label: "Death date",
            value: "4/7/1950",
            targets: ["death_date", "additional_dates", "notes"],
            default_target: "death_date",
            cls: "date",
          }),
        ],
      }),
    );
    mocks.reviewLegacy.mockResolvedValue({ annotation, review: { id: 1, decision: "edited", target: "death_date" } });
    const { onApplied } = mount();
    fireEvent.click(await screen.findByRole("button", { name: /Edit/ }));
    fireEvent.change(screen.getByLabelText("Edit Death date"), { target: { value: "7/4/1950" } });
    fireEvent.change(screen.getByLabelText("Calendar"), { target: { value: "gregorian" } });
    fireEvent.click(screen.getByRole("button", { name: /Apply edited value/ }));
    await waitFor(() => expect(onApplied).toHaveBeenCalled());
    expect(mocks.reviewLegacy.mock.calls[0][1]).toMatchObject({
      decision: "edited",
      target: "death_date",
      value: { value: "7/4/1950", calendar: "gregorian" },
    });
  });

  it("highlights contradictions and multiple records", async () => {
    mocks.legacyPanel.mockResolvedValue(
      panel({
        record_count: 2,
        conflicts: [{ key: "firstName", values: [] }],
        records: [panel().records[0], { ...panel().records[0], id: 2, gt_file_name: "101 - y.jpg" }],
        items: [
          item({
            flags: [
              { code: "day_month_swapped", severity: "contradiction", keys: ["deathDay"], message: "Swapping day and month agrees." },
            ],
            other_values: [{ record_id: 2, value: "سارة احمد" }],
          }),
        ],
      }),
    );
    mount();
    expect(await screen.findByTestId("legacy-multi")).toBeTruthy();
    expect(screen.getByTestId("legacy-contradictions").textContent).toMatch(/1 contradictory value/);
    expect(screen.getByText("Swapping day and month agrees.")).toBeTruthy();
    expect(screen.getByText("سارة احمد")).toBeTruthy();
  });

  it("requires editing a mixed-script value and shows how it differs from the annotator's own", async () => {
    mocks.legacyPanel.mockResolvedValue(
      panel({
        items: [
          item({
            key: "1:epitaph",
            label: "Epitaph",
            targets: ["inscription", "notes"],
            default_target: "inscription",
            requires_edit: true,
            value: "الله يرحمك מרחמים",
          }),
        ],
      }),
    );
    mount({ current: { inscription: "الله" } });
    const accept = (await screen.findByRole("button", { name: /Accept/ })) as HTMLButtonElement;
    expect(accept.disabled).toBe(true);
    expect(screen.getByText(/Differs from/).textContent).toMatch(/inscription/);
  });

  it("asks before replacing a different value, in the panel (no browser dialog)", async () => {
    mocks.legacyPanel.mockResolvedValue(panel());
    mocks.reviewLegacy
      .mockRejectedValueOnce(new ApiError(409, "x", { would_overwrite: true, current: "ABC" }))
      .mockResolvedValueOnce({ annotation, review: { id: 2, decision: "accepted", target: "full_name" } });
    const { onApplied } = mount();
    fireEvent.click(await screen.findByRole("button", { name: /Accept/ }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/already contains ABC/);
    expect(onApplied).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Replace" }));
    await waitFor(() => expect(onApplied).toHaveBeenCalled());
    expect(mocks.reviewLegacy.mock.calls[1][1]).toMatchObject({ replace: true });
  });

  it("cannot apply anything to a verified annotation", async () => {
    mocks.legacyPanel.mockResolvedValue(panel());
    mount({ verified: true });
    expect(((await screen.findByRole("button", { name: /Accept/ })) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: /Edit/ }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText(/Verified: values can be read, not applied/)).toBeTruthy();
  });

  it("shows no values at all for a benchmark photo", async () => {
    mocks.legacyPanel.mockResolvedValue(
      panel({ protected: true, split: "test", protected_reason: "benchmark photo (pilot)", items: [], records: [] }),
    );
    mount();
    const box = await screen.findByTestId("legacy-protected");
    expect(box.textContent).toMatch(/Hidden to keep the benchmark independent/);
    expect(screen.queryByRole("button", { name: /Accept/ })).toBeNull();
    expect(screen.queryByText("שרה כהן")).toBeNull();
  });

  it("says so when the photo has no legacy record", async () => {
    mocks.legacyPanel.mockResolvedValue(panel({ has_legacy: false, records: [], items: [], record_count: 0, batch: null }));
    mount();
    expect(await screen.findByTestId("legacy-none")).toBeTruthy();
  });

  it("can undo a rejection and shows the decision", async () => {
    mocks.legacyPanel.mockResolvedValue(
      panel({
        items: [item({ decision: { decision: "rejected", target: null, created_at: "t", applied: null, annotation_version: 1 } })],
      }),
    );
    mocks.reviewLegacy.mockResolvedValue({ annotation, review: null });
    mount();
    expect((await screen.findByTestId("legacy-decision")).textContent).toMatch(/Rejected/);
    fireEvent.click(screen.getByRole("button", { name: /Undo/ }));
    await waitFor(() => expect(mocks.reviewLegacy.mock.calls[0][1]).toMatchObject({ decision: "reset" }));
  });
});
