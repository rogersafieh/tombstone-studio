import { afterEach, describe, expect, it, vi } from "vitest";
import { AUTH_REQUIRED_EVENT, api, auth, setCsrfToken } from "./api";

afterEach(() => {
  vi.unstubAllGlobals();
  setCsrfToken(null);
});

function stubFetch(status = 200, body: unknown = {}) {
  const f = vi.fn(async () => new Response(JSON.stringify(body), { status }));
  vi.stubGlobal("fetch", f);
  return f;
}

const headersOf = (f: ReturnType<typeof stubFetch>, i = 0) =>
  (f.mock.calls[i] as unknown as [string, RequestInit])[1].headers as Record<string, string>;

describe("api session plumbing", () => {
  it("sends the CSRF token on changes but not on reads", async () => {
    const f = stubFetch(200, { photo_id: 1 });
    setCsrfToken("tok-123");
    await api.photos();
    await api.saveAnnotation(1, {
      language: "arabic",
      full_name: { value: "", state: "unset" },
      birth_date: { value: "", state: "unset", calendar: "unknown" },
      death_date: { value: "", state: "unset", calendar: "unknown" },
      inscription: { value: "", state: "unset" },
      grave_id: { value: "", state: "unset" },
      additional_dates: [],
      notes: "",
    }, 0);
    expect(headersOf(f, 0)["X-CSRF-Token"]).toBeUndefined();
    expect(headersOf(f, 1)["X-CSRF-Token"]).toBe("tok-123");
    expect((f.mock.calls[1] as unknown as [string, RequestInit])[1].credentials).toBe("same-origin");
  });

  it("announces an ended session (401) so the app can ask for the password again", async () => {
    stubFetch(401, { detail: { message: "Your session has expired.", auth: "expired" } });
    const seen = vi.fn();
    window.addEventListener(AUTH_REQUIRED_EVENT, seen);
    await expect(api.photos()).rejects.toMatchObject({ status: 401 });
    window.removeEventListener(AUTH_REQUIRED_EVENT, seen);
    expect(seen).toHaveBeenCalledTimes(1);
  });

  it("does not raise the session event for a failed sign-in", async () => {
    stubFetch(401, { detail: { message: "Invalid user name or password." } });
    const seen = vi.fn();
    window.addEventListener(AUTH_REQUIRED_EVENT, seen);
    await expect(auth.login("x", "y")).rejects.toThrow("Invalid user name or password.");
    window.removeEventListener(AUTH_REQUIRED_EVENT, seen);
    expect(seen).not.toHaveBeenCalled();
  });
});
