import type {
  AdditionalDate,
  AnnotationFields,
  Calendar,
  DateRole,
  FieldKey,
  FieldState,
  FieldValue,
  Language,
  ValidationProblem,
} from "../types";

export const ILLEGIBLE_MARKER = "[؟]";

// Grave ID is no longer shown or required (almost no stone carries one); the stored value is kept.
export const FIELD_ORDER: FieldKey[] = ["full_name", "birth_date", "death_date", "inscription"];

export const FIELD_LABELS: Record<FieldKey, { en: string; ar: string; he: string }> = {
  full_name: { en: "Full name", ar: "الاسم الكامل", he: "שם מלא" },
  birth_date: { en: "Birth date", ar: "تاريخ الميلاد", he: "תאריך לידה" },
  death_date: { en: "Death date", ar: "تاريخ الوفاة", he: "תאריך פטירה" },
  inscription: { en: "Complete inscription", ar: "النقش الكامل", he: "הכתובת המלאה" },
  grave_id: { en: "Grave ID", ar: "رقم القبر", he: "מספר קבר" },
};

export const LANGUAGE_OPTIONS: { value: Exclude<Language, "unset">; label: string; native: string }[] = [
  { value: "arabic", label: "Arabic", native: "عربي" },
  { value: "hebrew", label: "Hebrew", native: "עברית" },
  { value: "mixed", label: "Mixed", native: "مختلط / מעורב" },
  { value: "unknown", label: "Unknown", native: "?" },
];

export const LANGUAGE_LABEL: Record<Language, string> = {
  unset: "Not set",
  arabic: "Arabic",
  hebrew: "Hebrew",
  mixed: "Mixed",
  unknown: "Unknown",
};

/** BCP-47 tag for the editor's lang attribute (drives shaping, spell-check and screen readers). */
export function langTag(language: Language): string | undefined {
  return language === "arabic" ? "ar" : language === "hebrew" ? "he" : undefined;
}

/** Placeholder label in the inscription's own script. */
export function nativeLabel(field: FieldKey, language: Language): string {
  return language === "hebrew" ? FIELD_LABELS[field].he : FIELD_LABELS[field].ar;
}

export const STATE_OPTIONS: { value: FieldState; label: string; hint: string }[] = [
  { value: "legible", label: "Readable", hint: "Fully readable and transcribed" },
  { value: "partially_legible", label: "Partial", hint: `Some parts illegible, marked with ${ILLEGIBLE_MARKER}` },
  { value: "unreadable", label: "Unreadable", hint: "Present on the stone but cannot be read" },
  { value: "not_present", label: "Not present", hint: "This information is not on the stone" },
];

export const EMPTY_STATES: FieldState[] = ["unreadable", "not_present"];

export function isResolved(f: FieldValue): boolean {
  if (f.state === "unset") return false;
  if (EMPTY_STATES.includes(f.state)) return true;
  return f.value.trim().length > 0;
}

/** Mirror of the server-side verification rules, for instant feedback. */
export function validateForVerification(a: AnnotationFields): ValidationProblem[] {
  const out: ValidationProblem[] = [];
  if (a.language === "unset") {
    out.push({ field: "language", message: "Language: choose Arabic, Hebrew, mixed or unknown." });
  }
  for (const key of FIELD_ORDER) {
    const f = a[key];
    const label = FIELD_LABELS[key].en;
    if (f.state === "unset") {
      out.push({ field: key, message: `${label}: enter the text or mark it as unreadable / not present.` });
    } else if (!EMPTY_STATES.includes(f.state) && !f.value.trim()) {
      out.push({ field: key, message: `${label}: text is empty.` });
    }
  }
  const badDate = (a.additional_dates ?? []).findIndex((d) => d.state !== "unreadable" && !d.value.trim());
  if (badDate >= 0) {
    out.push({
      field: "additional_dates",
      message: `Additional date ${badDate + 1}: enter the text or mark it as unreadable.`,
    });
  }
  return out;
}

export const CALENDAR_LABEL: Record<Calendar, string> = {
  hijri: "Hijri",
  gregorian: "Gregorian",
  hebrew: "Hebrew",
  unknown: "Unknown calendar",
};

export const ROLE_LABEL: Record<DateRole, string> = { birth: "Birth", death: "Death", other: "Other" };

export function emptyAdditionalDate(role: DateRole = "death"): AdditionalDate {
  return { role, calendar: "unknown", value: "", state: "legible" };
}

export function completion(a: AnnotationFields): { done: number; total: number } {
  const done = FIELD_ORDER.filter((k) => isResolved(a[k])).length;
  return { done, total: FIELD_ORDER.length };
}

/**
 * Apply a state change to a field. Choosing "unreadable" / "not_present" clears
 * the text (the server rejects text for those states), so nothing guessed is stored.
 */
export function withState<T extends FieldValue>(f: T, state: FieldState): T {
  if (EMPTY_STATES.includes(state)) return { ...f, state, value: "" };
  return { ...f, state };
}

/** Typing into an unset field implies it was read. */
export function withValue<T extends FieldValue>(f: T, value: string): T {
  const state: FieldState = f.state === "unset" && value.trim() ? "legible" : f.state;
  return { ...f, value, state };
}

export function insertAt(text: string, insert: string, start: number, end: number): { text: string; caret: number } {
  const next = text.slice(0, start) + insert + text.slice(end);
  return { text: next, caret: start + insert.length };
}

export function sameContent(a: AnnotationFields, b: AnnotationFields): boolean {
  return JSON.stringify(pickFields(a)) === JSON.stringify(pickFields(b));
}

export function pickFields(a: AnnotationFields): AnnotationFields {
  return {
    language: a.language,
    full_name: { value: a.full_name.value, state: a.full_name.state },
    birth_date: { value: a.birth_date.value, state: a.birth_date.state, calendar: a.birth_date.calendar },
    death_date: { value: a.death_date.value, state: a.death_date.state, calendar: a.death_date.calendar },
    inscription: { value: a.inscription.value, state: a.inscription.state },
    grave_id: { value: a.grave_id.value, state: a.grave_id.state },
    additional_dates: (a.additional_dates ?? []).map((d) => ({
      role: d.role,
      calendar: d.calendar,
      value: d.value,
      state: d.state,
    })),
    notes: a.notes,
  };
}

export const STATUS_LABEL = { pending: "Pending", in_progress: "In progress", verified: "Verified" } as const;
