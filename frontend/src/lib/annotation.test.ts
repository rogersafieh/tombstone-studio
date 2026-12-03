import { describe, expect, it } from "vitest";
import {
  ILLEGIBLE_MARKER,
  completion,
  insertAt,
  isResolved,
  pickFields,
  sameContent,
  validateForVerification,
  withState,
  withValue,
} from "./annotation";
import type { AnnotationFields } from "../types";

const empty = (): AnnotationFields => ({
  language: "unset",
  full_name: { value: "", state: "unset" },
  birth_date: { value: "", state: "unset", calendar: "unknown" },
  death_date: { value: "", state: "unset", calendar: "unknown" },
  inscription: { value: "", state: "unset" },
  grave_id: { value: "", state: "unset" },
  additional_dates: [],
  notes: "",
});

describe("field rules", () => {
  it("marking unreadable / not present clears text so nothing guessed is stored", () => {
    expect(withState({ value: "تخمين", state: "legible" }, "unreadable")).toEqual({ value: "", state: "unreadable" });
    expect(withState({ value: "x", state: "legible" }, "not_present").value).toBe("");
  });

  it("keeps text when switching between readable states", () => {
    expect(withState({ value: "محمد", state: "legible" }, "partially_legible").value).toBe("محمد");
  });

  it("typing into an unset field marks it readable", () => {
    expect(withValue({ value: "", state: "unset" }, "علي").state).toBe("legible");
    expect(withValue({ value: "", state: "unset" }, "  ").state).toBe("unset");
    expect(withValue({ value: "a", state: "partially_legible" }, "ab").state).toBe("partially_legible");
  });

  it("isResolved", () => {
    expect(isResolved({ value: "", state: "unset" })).toBe(false);
    expect(isResolved({ value: "", state: "unreadable" })).toBe(true);
    expect(isResolved({ value: "  ", state: "legible" })).toBe(false);
    expect(isResolved({ value: "نص", state: "partially_legible" })).toBe(true);
  });
});

describe("verification", () => {
  it("lists every unresolved field", () => {
    expect(validateForVerification(empty()).map((p) => p.field)).toEqual([
      "language",
      "full_name",
      "birth_date",
      "death_date",
      "inscription",
    ]);
  });

  it("matches the server: Grave ID left unset and unknown calendars do not block verification", () => {
    const a = empty();
    a.language = "arabic";
    a.full_name = { value: "جسان قنفاني", state: "legible" };
    a.birth_date = { value: "1940", state: "legible", calendar: "unknown" };
    a.death_date = { value: "18/9/2020", state: "legible", calendar: "unknown" };
    a.inscription = { value: "نص", state: "legible" };
    expect(a.grave_id.state).toBe("unset");
    expect(validateForVerification(a)).toEqual([]);
    expect(completion(a)).toEqual({ done: 4, total: 4 });
  });

  it("passes when all fields are explicit", () => {
    const a = empty();
    a.language = "arabic";
    a.full_name = { value: "فاطمة بنت علي", state: "legible" };
    a.birth_date = { value: "", state: "unreadable", calendar: "unknown" };
    a.death_date = { value: "١٤٠٢ هـ", state: "legible", calendar: "hijri" };
    a.inscription = { value: `بسم الله ${ILLEGIBLE_MARKER}`, state: "partially_legible" };
    // Grave ID is optional and not shown: it stays unset.
    expect(validateForVerification(a)).toEqual([]);
    expect(completion(a)).toEqual({ done: 4, total: 4 });
  });
});

describe("helpers", () => {
  it("insertAt replaces the selection and returns caret", () => {
    expect(insertAt("ابج", "[؟]", 1, 2)).toEqual({ text: "ا[؟]ج", caret: 4 });
  });

  it("sameContent ignores metadata", () => {
    const a = { ...empty(), version: 3, status: "pending" } as unknown as AnnotationFields;
    expect(sameContent(pickFields(a), empty())).toBe(true);
    const b = empty();
    b.notes = "x";
    expect(sameContent(a, b)).toBe(false);
  });
});

describe("languages", () => {
  it("maps languages to lang tags and native labels", async () => {
    const { langTag, nativeLabel } = await import("./annotation");
    expect(langTag("arabic")).toBe("ar");
    expect(langTag("hebrew")).toBe("he");
    expect(langTag("mixed")).toBeUndefined();
    expect(nativeLabel("full_name", "hebrew")).toBe("שם מלא");
    expect(nativeLabel("full_name", "arabic")).toBe("الاسم الكامل");
  });

  it("language is required for verification", () => {
    const a = empty();
    expect(validateForVerification(a)[0].field).toBe("language");
  });
});
