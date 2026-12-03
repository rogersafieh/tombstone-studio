import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AuthProvider } from "../auth";
import type { Role } from "../authTypes";
import type { BulkJob, BulkOverview } from "../bulkTypes";
import { ToastProvider } from "../components/Toast";
import { AiTranscriptionPage } from "./AiTranscriptionPage";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const MODELS: BulkOverview["models"] = [
  { id: "gemini-3.5-flash-lite", label: "Gemini 3.5 Flash Lite", kind: "cloud", available: true, rpm: 15, rpd: 500,
    requests_today: 12, unavailable_reason: null },
  { id: "gemini-3.6-flash", label: "Gemini 3.6 Flash", kind: "cloud", available: true, rpm: 5, rpd: 20,
    requests_today: 0, unavailable_reason: null },
  { id: "qwen3_5_4b_local", label: "Qwen3.5-4B Local", kind: "local", available: false, rpm: null, rpd: null,
    requests_today: null, unavailable_reason: "The local model is not installed (see AI models)." },
];

function job(over: Partial<BulkJob> = {}): BulkJob {
  return {
    id: 7, model: "gemini-3.5-flash-lite", model_label: "Gemini 3.5 Flash Lite", kind: "cloud", status: "running",
    status_label: "Running", pause_reason: null, resume_at: null, last_error: null, created_at: "2026-12-01T10:00:00+00:00",
    created_by: "tester", started_at: "2026-12-01T10:00:00+00:00", finished_at: null, elapsed_seconds: 125, options: {},
    counts: { pending: 40, running: 1, done: 50, failed: 2, skipped: 3, total: 96, processed: 52 },
    eta_seconds: 600, extra_days: 0,
    usage: { job_requests: 54, prompt_tokens: 64800, output_tokens: 16200, requests_today: 66, rpd: 500,
      requests_last_minute: 9, rpm: 15, quota_left_today: 434, resets_at: "2026-12-02T08:00:00+00:00" },
    current_photo_id: 33, recent: [],
    failed: [{ photo_id: 12, error_kind: "parse", error: "not valid JSON", attempts: 1 }],
    skipped: { assigned: { count: 3, label: "Assigned to a person" } }, ...over,
  };
}

function setup(role: Role, overview: Partial<BulkOverview> = {}) {
  const posts: { path: string; body: unknown }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const path = url.split("?")[0];
    const reply = (b: unknown, status = 200) => new Response(JSON.stringify(b), { status });
    if (path === "/api/auth/me")
      return reply({
        user: { id: 1, username: "u", display_name: "U", role, role_label: role, must_change_password: false },
        csrf_token: "t", session: { expires_at: "", idle_expires_at: "", idle_minutes: 120 },
      });
    if (path === "/api/ai/bulk/overview")
      return reply({ models: MODELS, gemini_key: { configured: true, source: "env file C:\\TombstoneAI\\.env" }, job: null,
        history: [], can_use_cloud: role === "admin", pacific_note: "Gemini daily quotas reset at midnight Pacific time.",
        ...overview });
    if (path === "/api/ai/bulk/preview")
      return reply({ photos: 486, eligible: 440, skipped: { protected: { count: 20, label: "Benchmark protection" },
        verified: { count: 4, label: "Already verified" } } });
    if (init?.method && init.method !== "GET") {
      posts.push({ path, body: init.body ? JSON.parse(String(init.body)) : null });
      return reply(job());
    }
    return reply({}, 404);
  }));
  return posts;
}

async function mount() {
  await act(async () => {
    render(
      <ToastProvider>
        <AuthProvider>
          <MemoryRouter>
            <AiTranscriptionPage />
          </MemoryRouter>
        </AuthProvider>
      </ToastProvider>,
    );
  });
  await act(async () => {
    await new Promise((r) => setTimeout(r, 0));
  });
}

describe("AI Transcription page", () => {
  it("offers exactly the three models with their free-tier limits", async () => {
    setup("admin");
    await mount();
    const radios = screen.getAllByRole("radio");
    expect(radios.map((r) => r.textContent)).toEqual([
      expect.stringContaining("Gemini 3.5 Flash Lite"),
      expect.stringContaining("Gemini 3.6 Flash"),
      expect.stringContaining("Qwen3.5-4B Local"),
    ]);
    expect(radios[0].textContent).toMatch(/15\/min · 500\/day/);
    expect(radios[1].textContent).toMatch(/5\/min · 20\/day/);
    expect(screen.getByText(/440/)).toBeTruthy();
    expect(screen.getByText("Benchmark protection")).toBeTruthy();
  });

  it("cannot start a cloud job until the administrator explicitly authorises sending photographs", async () => {
    const posts = setup("admin");
    await mount();
    const start = screen.getByRole("button", { name: /Start transcription/ }) as HTMLButtonElement;
    expect(start.disabled).toBe(true);
    fireEvent.click(screen.getByRole("checkbox", { name: /External service/ }));
    expect(start.disabled).toBe(false);
    await act(async () => fireEvent.click(start));
    await waitFor(() => expect(posts.length).toBe(1));
    expect(posts[0]).toEqual({ path: "/api/ai/bulk/jobs", body: { model: "gemini-3.5-flash-lite", confirm_external: true } });
  });

  it("supports a small test run before processing everything", async () => {
    const posts = setup("admin");
    await mount();
    fireEvent.click(screen.getByRole("checkbox", { name: /External service/ }));
    fireEvent.click(screen.getByRole("checkbox", { name: /Small test run/ }));
    fireEvent.change(screen.getByLabelText("Number of photographs for the test run"), { target: { value: "3" } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: /Start test run \(3\)/ })));
    await waitFor(() => expect(posts.length).toBe(1));
    expect((posts[0].body as { limit: number }).limit).toBe(3);
  });

  it("does not let researchers authorise or start external processing", async () => {
    setup("researcher");
    await mount();
    expect((screen.getByRole("checkbox", { name: /External service/ }) as HTMLInputElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: /Start transcription/ }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText(/Only an administrator can authorise this/)).toBeTruthy();
    expect(screen.queryByLabelText("Gemini API key")).toBeNull(); // key management is administrators only
  });

  it("shows live progress, usage, elapsed and estimated time of a running job", async () => {
    setup("admin", { job: job() });
    await mount();
    expect(screen.getByTestId("bulk-status").textContent).toContain("Running");
    expect(screen.getByRole("img", { name: /50 done, 2 failed, 3 skipped, 41 remaining/ })).toBeTruthy();
    const job_ = screen.getByTestId("bulk-job");
    expect(job_.textContent).toMatch(/Successful50/);
    expect(job_.textContent).toMatch(/Failed2/);
    expect(job_.textContent).toMatch(/2 min 05 s/); // elapsed
    expect(job_.textContent).toMatch(/10 min 00 s/); // estimated remaining
    expect(screen.getByTestId("bulk-usage").textContent).toMatch(/Today: 66 \/ 500 requests \(434 left\)/);
    expect(screen.getByTestId("bulk-usage").textContent).toMatch(/Last minute: 9 \/ 15/);
    expect(screen.getByTestId("bulk-usage").textContent).toMatch(/64,800/);
    expect(screen.getByRole("button", { name: /Pause/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: /Retry failed \(2\)/ })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Start transcription/ })).toBeNull(); // one job at a time
  });

  it("explains a quota pause and offers Resume; Stop needs a second click", async () => {
    const posts = setup("admin", {
      job: job({ status: "quota_wait", status_label: "Waiting for the daily quota to reset", resume_at: "2026-12-02T08:00:00+00:00",
        pause_reason: "The daily request quota is used up. The job resumes after the reset." }),
    });
    await mount();
    expect(screen.getByRole("status").textContent).toMatch(/daily request quota is used up/);
    await act(async () => fireEvent.click(screen.getByRole("button", { name: /Resume/ })));
    await waitFor(() => expect(posts.map((p) => p.path)).toEqual(["/api/ai/bulk/jobs/7/resume"]));
    fireEvent.click(screen.getByRole("button", { name: /^Stop/ }));
    expect(posts.length).toBe(1); // nothing stopped yet
    await act(async () => fireEvent.click(screen.getByRole("button", { name: /Confirm stop/ })));
    await waitFor(() => expect(posts.map((p) => p.path)).toContain("/api/ai/bulk/jobs/7/stop"));
  });

  it("Retry failed re-queues failures", async () => {
    const posts = setup("admin", { job: job({ status: "completed", status_label: "Completed" }) });
    await mount();
    expect(screen.getByRole("link", { name: /Review the AI drafts/ }).getAttribute("href")).toBe("/library?ai=draft");
    await act(async () => fireEvent.click(screen.getByRole("button", { name: /Retry failed/ })));
    await waitFor(() => expect(posts.map((p) => p.path)).toEqual(["/api/ai/bulk/jobs/7/retry-failed"]));
  });

  it("never renders the API key; the field is write-only", async () => {
    setup("admin");
    await mount();
    const input = screen.getByLabelText("Gemini API key") as HTMLInputElement;
    expect(input.type).toBe("password");
    expect(document.body.textContent).not.toMatch(/AIza/);
    expect(screen.getByText(/env file C:\\TombstoneAI\\\.env/)).toBeTruthy(); // where it came from, not what it is
  });
});
