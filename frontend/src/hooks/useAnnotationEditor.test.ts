import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { REAUTHENTICATED_EVENT } from "../api";
import { useAnnotationEditor } from "./useAnnotationEditor";
import type { Annotation } from "../types";

const base: Annotation = {
  photo_id: 1,
  status: "pending",
  annotator: "t",
  version: 0,
  created_at: "",
  updated_at: "",
  verified_at: null,
  language: "unset",
  full_name: { value: "", state: "unset" },
  birth_date: { value: "", state: "unset", calendar: "unknown" },
  death_date: { value: "", state: "unset", calendar: "unknown" },
  inscription: { value: "", state: "unset" },
  grave_id: { value: "", state: "unset" },
  additional_dates: [],
  notes: "",
};

function mockServer() {
  let version = 0;
  const calls: unknown[] = [];
  const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
    const body = JSON.parse(String(init?.body));
    calls.push(body);
    if (body.expected_version !== version) {
      return new Response(JSON.stringify({ detail: { message: "conflict", current_version: version } }), { status: 409 });
    }
    version += 1;
    // Server trims whitespace, like the real backend.
    const fn = { ...body.full_name, value: body.full_name.value.trim() };
    return new Response(JSON.stringify({ ...base, ...body, full_name: fn, version, status: "in_progress" }), {
      status: 200,
    });
  });
  vi.stubGlobal("fetch", fetchMock);
  return { fetchMock, calls };
}

beforeEach(() => vi.useFakeTimers());
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("useAnnotationEditor autosave", () => {
  it("debounces edits into a single save", async () => {
    const { fetchMock } = mockServer();
    const { result } = renderHook(() => useAnnotationEditor(1, base));
    act(() => result.current.setDraft((d) => ({ ...d, notes: "a" })));
    act(() => result.current.setDraft((d) => ({ ...d, notes: "ab" })));
    expect(result.current.saveState).toBe("dirty");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(800);
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(result.current.saveState).toBe("saved");
    expect(result.current.server?.version).toBe(1);
  });

  it("does not loop when the server normalises text (trailing space)", async () => {
    const { fetchMock } = mockServer();
    const { result } = renderHook(() => useAnnotationEditor(1, base));
    act(() => result.current.setDraft((d) => ({ ...d, full_name: { value: "محمد ", state: "legible" } })));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(result.current.draft?.full_name.value).toBe("محمد "); // typing is not disrupted
    expect(result.current.saveState).toBe("saved");
  });

  it("flush saves immediately and sends the current version", async () => {
    const { calls } = mockServer();
    const { result } = renderHook(() => useAnnotationEditor(1, base));
    act(() => result.current.setDraft((d) => ({ ...d, notes: "x" })));
    let ok = false;
    await act(async () => {
      ok = await result.current.flush();
    });
    expect(ok).toBe(true);
    act(() => result.current.setDraft((d) => ({ ...d, notes: "xy" })));
    await act(async () => {
      await result.current.flush();
    });
    expect(calls.map((c) => (c as { expected_version: number }).expected_version)).toEqual([0, 1]);
  });

  it("reports another person's editing lock and keeps the edits", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        new Response(JSON.stringify({ detail: { message: "Rana is editing", locked_by: "Rana" } }), { status: 423 }),
      ),
    );
    const { result } = renderHook(() => useAnnotationEditor(1, base));
    act(() => result.current.setDraft((d) => ({ ...d, notes: "mine" })));
    await act(async () => {
      await result.current.flush();
    });
    expect(result.current.saveState).toBe("locked");
    expect(result.current.lockedBy).toBe("Rana");
    expect(result.current.draft?.notes).toBe("mine");
  });

  it("does not change or save anything when read-only", async () => {
    const { fetchMock } = mockServer();
    const { result } = renderHook(() => useAnnotationEditor(1, base, { editable: false }));
    act(() => result.current.setDraft((d) => ({ ...d, notes: "x" })));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000);
    });
    expect(result.current.draft?.notes).toBe("");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("saves pending edits again after signing back in", async () => {
    let signedIn = false;
    const fetchMock = vi.fn(async (_u: string, init?: RequestInit) => {
      if (!signedIn) return new Response(JSON.stringify({ detail: { message: "expired", auth: "expired" } }), { status: 401 });
      const body = JSON.parse(String(init?.body));
      return new Response(JSON.stringify({ ...base, ...body, version: 1, status: "in_progress" }), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);
    const { result } = renderHook(() => useAnnotationEditor(1, base));
    act(() => result.current.setDraft((d) => ({ ...d, notes: "typed while signed out" })));
    await act(async () => {
      await result.current.flush();
    });
    expect(result.current.saveState).toBe("error");
    expect(result.current.error).toMatch(/session/);
    signedIn = true;
    await act(async () => {
      window.dispatchEvent(new Event(REAUTHENTICATED_EVENT));
      await vi.advanceTimersByTimeAsync(10);
    });
    expect(result.current.saveState).toBe("saved");
    expect(result.current.server?.notes).toBe("typed while signed out");
  });

  it("retries by itself after a network failure", async () => {
    let down = true;
    const fetchMock = vi.fn(async (_u: string, init?: RequestInit) => {
      if (down) throw new TypeError("network down");
      const body = JSON.parse(String(init?.body));
      return new Response(JSON.stringify({ ...base, ...body, version: 1, status: "in_progress" }), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);
    const { result } = renderHook(() => useAnnotationEditor(1, base));
    act(() => result.current.setDraft((d) => ({ ...d, notes: "x" })));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(800);
    });
    expect(result.current.saveState).toBe("error");
    down = false;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5100);
    });
    expect(result.current.saveState).toBe("saved");
  });

  it("reports conflicts", async () => {
    mockServer();
    const stale = { ...base, version: 5 };
    const { result } = renderHook(() => useAnnotationEditor(1, stale));
    act(() => result.current.setDraft((d) => ({ ...d, notes: "x" })));
    await act(async () => {
      await result.current.flush();
    });
    expect(result.current.saveState).toBe("conflict");
  });
});
