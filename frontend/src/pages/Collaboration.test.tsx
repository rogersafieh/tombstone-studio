import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AuthProvider } from "../auth";
import type { AuthState, Role } from "../authTypes";
import { Layout } from "../components/Layout";
import type { Annotation, PhotoDetail } from "../types";
import { AnnotatePage } from "./AnnotatePage";
import { LoginPage } from "./LoginPage";

class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function me(role: Role): AuthState {
  return {
    user: { id: 7, username: "aya", display_name: "Aya", role, role_label: role, must_change_password: false },
    csrf_token: "tok",
    session: { expires_at: "2026-11-29T22:00:00Z", idle_expires_at: "2026-11-29T12:00:00Z", idle_minutes: 120 },
  };
}

const annotation: Annotation = {
  photo_id: 5, status: "in_progress", annotator: "aya", version: 2, created_at: "", updated_at: "", verified_at: null,
  language: "arabic",
  full_name: { value: "", state: "unset" },
  birth_date: { value: "", state: "unset", calendar: "unknown" },
  death_date: { value: "", state: "unset", calendar: "unknown" },
  inscription: { value: "", state: "unset" },
  grave_id: { value: "", state: "unset" },
  additional_dates: [],
  notes: "",
};

function detail(extra: Partial<PhotoDetail> = {}): PhotoDetail {
  return {
    id: 5, sha256: "", file_name: "Photo 5", original_path: "", relative_path: "", source_folder: "", file_size: 0,
    format: "JPEG", width: 100, height: 100, captured_at: null, imported_at: "", file_available: true,
    cemetery_id: 1, cemetery: "Sheikh Badr", edit_kind: null, sources: [], counterparts: [],
    annotation, neighbors: { prev_id: null, next_id: null, next_unverified_id: null, position: 1, total: 1 },
    assignment: {
      id: 1, photo_id: 5, status: "returned", status_label: "Returned", user_id: 7, assignee: "Aya", assignee_username: "aya",
      assigned_at: "", assigned_by: "admin", started_at: null, submitted_at: null, reviewed_at: null, reviewer: "Rana",
      review_note: "Check the father's name on line 2.", updated_at: "",
    },
    lock: null,
    permissions: { can_edit: true, can_submit: true, can_review: false, can_verify: false, can_manage: false, read_only_reason: null },
    ...extra,
  };
}

function mockApi(role: Role, routes: Record<string, unknown>) {
  const calls: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      const path = url.split("?")[0];
      calls.push(path);
      if (path === "/api/auth/me") return new Response(JSON.stringify(me(role)), { status: 200 });
      if (path in routes) return new Response(JSON.stringify(routes[path]), { status: 200 });
      return new Response(JSON.stringify({ detail: "forbidden" }), { status: 403 });
    }),
  );
  return calls;
}

async function renderAt(path: string, element: React.ReactNode) {
  await act(async () => {
    render(
      <AuthProvider>
        <MemoryRouter initialEntries={[path]}>
          <Routes>
            <Route element={<Layout />}>
              <Route path="/" element={<div />} />
              <Route path="/annotate/:id" element={element} />
            </Route>
          </Routes>
        </MemoryRouter>
      </AuthProvider>,
    );
  });
  await act(async () => {
    await new Promise((r) => setTimeout(r, 0));
  });
}

describe("role-aware navigation", () => {
  it("shows annotators only their own work", async () => {
    mockApi("annotator", {});
    await renderAt("/", null);
    expect(screen.getByText("My work")).toBeTruthy();
    for (const hidden of ["Library", "Benchmark", "AI models", "Export", "Collection", "Accounts", "Review"]) {
      expect(screen.queryByText(hidden)).toBeNull();
    }
    expect(screen.getByText("Sign out")).toBeTruthy();
  });

  it("shows administrators the administration section", async () => {
    mockApi("admin", { "/api/review/queue": { submitted: [{ id: 1 }], returned: [], recently_approved: [] } });
    await renderAt("/", null);
    for (const shown of ["Dashboard", "Library", "Benchmark", "Team & assignments", "Accounts", "Activity log", "Backups"]) {
      expect(screen.getByText(shown)).toBeTruthy();
    }
    expect(screen.getByLabelText("1 waiting for review")).toBeTruthy();
  });
});

describe("annotator workspace", () => {
  it("hides AI and legacy data, shows the review note and offers Submit", async () => {
    vi.stubGlobal("ResizeObserver", ResizeObserverStub);
    const calls = mockApi("annotator", { "/api/photos/5": detail() });
    await renderAt("/annotate/5", <AnnotatePage />);
    expect(screen.getByText("Check the father's name on line 2.")).toBeTruthy();
    expect(screen.getByText("Submit & next")).toBeTruthy();
    expect(screen.queryByText(/Verify/)).toBeNull();
    expect(screen.queryByText(/legacy/i)).toBeNull();
    expect(screen.queryByText(/Extract/)).toBeNull();
    // No request ever goes to the AI, legacy or benchmark endpoints.
    expect(calls.filter((c) => /predictions|legacy|benchmark|dashboard/.test(c))).toEqual([]);
  });

  it("staff see no AI panel on the annotation page, only a badge for automatic AI drafts", async () => {
    vi.stubGlobal("ResizeObserver", ResizeObserverStub);
    const calls = mockApi("researcher", {
      "/api/photos/5": detail({
        assignment: null, lock: null,
        permissions: { can_edit: true, can_submit: false, can_review: false, can_verify: true, can_manage: true, read_only_reason: null },
        ai_draft: { model: "gemini-3.5-flash-lite", provider: "gemini", created_at: "2026-12-01T10:00:00+00:00",
          fields: ["full_name"], prediction_id: 3, warnings: [] },
      }),
      "/api/photos/5/legacy": { photo_id: 5, has_legacy: false, protected: false, items: [], records: [], conflicts: [], siblings: [] },
    });
    await renderAt("/annotate/5", <AnnotatePage />);
    for (const gone of [/Extract with AI/i, /AI suggestion/i, /Run again/i, /High detail/i, /Qwen/i]) {
      expect(screen.queryByText(gone)).toBeNull();
    }
    expect(screen.getByTestId("ai-draft-badge").textContent).toMatch(/AI draft/);
    expect(screen.getByRole("button", { name: /Verify & next/ })).toBeTruthy();
    expect(calls.filter((c) => /predictions|extract|ai\/jobs/.test(c))).toEqual([]); // nothing asks the model from here
  });

  it("is read-only after submitting", async () => {
    vi.stubGlobal("ResizeObserver", ResizeObserverStub);
    const d = detail({
      permissions: {
        can_edit: false, can_submit: false, can_review: false, can_verify: false, can_manage: false,
        read_only_reason: "Submitted for review: read-only until a reviewer returns it.",
      },
    });
    d.assignment = { ...d.assignment!, status: "submitted", status_label: "Submitted", review_note: "" };
    mockApi("annotator", { "/api/photos/5": d });
    await renderAt("/annotate/5", <AnnotatePage />);
    expect(screen.getByText("Read-only")).toBeTruthy();
    expect((screen.getByLabelText("Transcription") as HTMLFieldSetElement).disabled).toBe(true);
    expect(screen.queryByText("Submit & next")).toBeNull();
  });

  it("is read-only while someone else holds the editing lock", async () => {
    vi.stubGlobal("ResizeObserver", ResizeObserverStub);
    mockApi("researcher", {
      "/api/photos/5": detail({
        assignment: null,
        lock: { user_id: 3, holder: "Rami", expires_at: "2099-01-01T00:00:00Z", mine: false },
        permissions: { can_edit: true, can_submit: false, can_review: false, can_verify: true, can_manage: true, read_only_reason: null },
      }),
      "/api/photos/5/predictions": [],
      "/api/photos/5/legacy": { records: [], items: [], protected: false },
    });
    await renderAt("/annotate/5", <AnnotatePage />);
    expect(screen.getByText("Rami")).toBeTruthy();
    expect((screen.getByLabelText("Transcription") as HTMLFieldSetElement).disabled).toBe(true);
  });
});

describe("sign-in page", () => {
  it("shows the server's generic error and clears the password", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) =>
        url.startsWith("/api/auth/me")
          ? new Response(JSON.stringify({ detail: { message: "Sign in required." } }), { status: 401 })
          : new Response(JSON.stringify({ detail: { message: "Invalid user name or password." } }), { status: 401 }),
      ),
    );
    await act(async () => {
      render(
        <AuthProvider>
          <LoginPage />
        </AuthProvider>,
      );
    });
    expect(screen.queryByText(/register|sign up/i)).toBeNull();
    fireEvent.change(screen.getByLabelText("User name"), { target: { value: "aya" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "wrong one" } });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /sign in/i }));
    });
    expect(screen.getByRole("alert").textContent).toContain("Invalid user name or password.");
    expect((screen.getByLabelText("Password") as HTMLInputElement).value).toBe("");
  });
});
