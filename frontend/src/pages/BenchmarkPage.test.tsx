import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Benchmark, BenchmarkItem } from "../benchmarkTypes";
import { BenchmarkPage } from "./BenchmarkPage";

const STRATA_LABELS = {
  unassigned: "Unassigned", clear_arabic: "Clear Arabic", weathered_arabic: "Weathered Arabic",
  calligraphy: "Calligraphy", hebrew: "Hebrew", mixed: "Mixed",
};

function item(id: number, extra: Partial<BenchmarkItem> = {}): BenchmarkItem {
  return {
    photo_id: id, code: null, stratum: "clear_arabic", multiple_calendars: false, note: "", added_by: "t",
    file_name: `${id}.jpg`, format: "JPEG", width: 100, height: 100, cemetery: "Cem", annotation_status: "pending",
    references: [], grave_group: [id], grave_links: [], ...extra,
  };
}

function benchmark(extra: Partial<Benchmark>): Benchmark {
  return {
    id: 1, name: "pilot", status: "draft", target_size: 20, seed: 7, notes: "", excluded_photo_ids: [60, 122, 281],
    created_at: "2026-11-26T10:00:00", frozen_at: null, manifest_sha256: null,
    quotas: { clear_arabic: 6, weathered_arabic: 5, calligraphy: 3, hebrew: 3, mixed: 3 },
    min_per_stratum: 2, min_multiple_calendars: 2, strata: STRATA_LABELS,
    stratum_counts: { unassigned: 0, clear_arabic: 1, weathered_arabic: 0, calligraphy: 0, hebrew: 0, mixed: 0 },
    multiple_calendars_count: 0, problems: [], items: [item(39)], ...extra,
  };
}

function mockApi(b: Benchmark, refs = { annotators: [] as string[], complete_for: [] as string[], photos_without_reference: [] as string[] }) {
  const routes: Record<string, unknown> = {
    "/api/benchmarks": [{ id: 1, name: b.name, status: b.status, target_size: 20, items: b.items.length }],
    "/api/benchmarks/1": b,
    "/api/benchmarks/1/references": refs,
    "/api/benchmarks/1/runs": [],
    "/api/predictions/providers": [
      { name: "qwen3_5_4b_local", display_name: "Qwen3.5-4B", description: "", local: true, available: true, planned: false },
      { name: "qari_ocr_0_4_0_local", display_name: "Qari-OCR 0.4.0", description: "", local: true, available: false, planned: false },
    ],
  };
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const path = url.split("?")[0];
    return new Response(JSON.stringify(routes[path] ?? {}), { status: path in routes ? 200 : 404 });
  }));
}

async function renderPage() {
  await act(async () => {
    render(<MemoryRouter><BenchmarkPage /></MemoryRouter>);
  });
}

class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
vi.stubGlobal("ResizeObserver", ResizeObserverStub);

afterEach(() => {
  cleanup();
  vi.stubGlobal("ResizeObserver", ResizeObserverStub);
  vi.unstubAllGlobals();
  vi.stubGlobal("ResizeObserver", ResizeObserverStub);
});

describe("BenchmarkPage", () => {
  it("lists freeze problems and keeps Freeze disabled until they are resolved", async () => {
    mockApi(benchmark({ problems: ["Needs 20 photos; has 1.", "Hebrew: needs at least 2 photos; has 0."] }));
    await renderPage();
    expect(screen.getByText("Needs 20 photos; has 1.")).toBeTruthy();
    expect((screen.getByRole("button", { name: /Freeze/ }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("shows an undecided same-grave suggestion with both decisions", async () => {
    const link = { photo_a: 39, photo_b: 41, other: 41, status: "suggested" as const, method: "visual_features", score: 40, decided_by: null };
    mockApi(benchmark({ items: [item(39, { grave_links: [link] })] }));
    await renderPage();
    expect(screen.getByText(/Undecided: counted as the same grave/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Same grave" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Different graves" })).toBeTruthy();
  });

  it("opens a full-screen side-by-side comparison with decision buttons, closes on Escape", async () => {
    const link = { photo_a: 39, photo_b: 41, other: 41, status: "suggested" as const, method: "visual_features", score: 40, decided_by: null };
    mockApi(benchmark({ items: [item(39, { grave_links: [link] })] }));
    await renderPage();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /Compare photos 39 and 41/ }));
    });
    expect(screen.getByTestId("photo-lightbox")).toBeTruthy();
    expect(screen.getByText("Photo #39")).toBeTruthy();
    expect(screen.getByText("Photo #41")).toBeTruthy();
    expect(screen.getAllByTestId("image-viewer").length).toBe(2);
    expect(screen.getAllByRole("button", { name: "Same grave" }).length).toBe(2); // row + viewer
    expect(screen.getAllByRole("button", { name: "Different graves" }).length).toBe(2);
    await act(async () => {
      fireEvent.keyDown(window, { key: "Escape" });
    });
    expect(screen.queryByTestId("photo-lightbox")).toBeNull();
  });

  it("opens a single large viewer from a thumbnail", async () => {
    mockApi(benchmark({}));
    await renderPage();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /View photo 39 full screen/ }));
    });
    expect(screen.getAllByTestId("image-viewer").length).toBe(1);
    expect(screen.getAllByText("Photo #39").length).toBeGreaterThan(0);
  });

  it("frozen: offers the blind ZIP, but no model run before references are complete", async () => {
    const items = [item(39, { code: "BM-01" }), item(109, { code: "BM-02" })];
    mockApi(benchmark({ status: "frozen", frozen_at: "2026-11-26T11:00:00", manifest_sha256: "ab".repeat(32), items }),
      { annotators: [], complete_for: [], photos_without_reference: ["BM-01", "BM-02"] });
    await renderPage();
    expect(screen.getByText("BM-01")).toBeTruthy();
    expect(screen.getByRole("link", { name: /Download ZIP/ }).getAttribute("href")).toBe("/api/benchmarks/1/export.zip");
    expect((screen.getByRole("button", { name: /Run benchmark/ }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText(/Missing: BM-01, BM-02/)).toBeTruthy();
  });
});
