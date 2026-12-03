import { useRef, type ChangeEvent } from "react";
import { Ban, CircleHelp, EyeOff } from "lucide-react";
import {
  EMPTY_STATES,
  FIELD_LABELS,
  ILLEGIBLE_MARKER,
  STATE_OPTIONS,
  insertAt,
  isResolved,
  langTag,
  nativeLabel,
  withState,
  withValue,
} from "../lib/annotation";
import type { Calendar, DateFieldValue, FieldKey, FieldValue, Language } from "../types";

interface Props<T extends FieldValue> {
  field: FieldKey;
  value: T;
  onChange: (v: T) => void;
  multiline?: boolean;
  direction?: "rtl" | "auto";
  invalid?: string;
  /** Inscription language: sets lang tag and native-script labels. Arabic, Hebrew and mixed are all RTL. */
  language?: Language;
}

const STATE_STYLE: Record<string, string> = {
  legible: "bg-accent-500/15 text-accent-300 ring-accent-500/40",
  partially_legible: "bg-amber-500/15 text-amber-300 ring-amber-500/40",
  unreadable: "bg-red-500/15 text-red-300 ring-red-500/40",
  not_present: "bg-sky-500/15 text-sky-300 ring-sky-500/40",
};

export function FieldEditor<T extends FieldValue>({
  field,
  value,
  onChange,
  multiline = false,
  direction = "rtl",
  invalid,
  language = "arabic",
}: Props<T>) {
  const ref = useRef<HTMLTextAreaElement & HTMLInputElement>(null);
  // Text cleared by marking a field unreadable/not present is kept here so it can be restored.
  const stash = useRef("");
  const label = FIELD_LABELS[field];
  const locked = EMPTY_STATES.includes(value.state);
  const isDate = "calendar" in value;
  const id = `field-${field}`;

  const insertMarker = () => {
    const el = ref.current;
    const start = el?.selectionStart ?? value.value.length;
    const end = el?.selectionEnd ?? value.value.length;
    const { text, caret } = insertAt(value.value, ILLEGIBLE_MARKER, start, end);
    const next = withValue(value, text);
    onChange(next.state === "legible" || next.state === "unset" ? { ...next, state: "partially_legible" } : next);
    requestAnimationFrame(() => {
      el?.focus();
      el?.setSelectionRange(caret, caret);
    });
  };

  const common = {
    id,
    ref,
    dir: direction,
    lang: direction === "rtl" ? langTag(language) : undefined,
    disabled: locked,
    value: value.value,
    spellCheck: false,
    "aria-invalid": !!invalid,
    placeholder: locked
      ? value.state === "unreadable"
        ? "Marked unreadable. No text is stored."
        : "Marked not present on the stone."
      : direction === "rtl"
        ? `${nativeLabel(field, language)}…`
        : "e.g. A-12",
    onChange: (e: ChangeEvent<HTMLTextAreaElement | HTMLInputElement>) =>
      onChange(withValue(value, e.target.value)),
    className: [
      "w-full rounded-md border bg-ink-950 px-3 py-2 text-ink-100 outline-none transition",
      direction === "rtl" ? "arabic text-right text-lg" : "font-mono text-sm",
      locked ? "cursor-not-allowed border-ink-800 opacity-50" : "border-ink-700 focus:border-accent-500",
      invalid ? "border-red-600" : "",
    ].join(" "),
  };

  return (
    <section className="rounded-lg border border-ink-800 bg-ink-900 p-3" data-testid={id}>
      <div className="mb-2 flex items-center justify-between gap-2">
        <label htmlFor={id} className="flex items-baseline gap-2">
          <span className="text-sm font-medium text-ink-100">{label.en}</span>
          <span className="arabic text-sm text-ink-400" dir="rtl" lang={langTag(language)}>
            {nativeLabel(field, language)}
          </span>
          {!isResolved(value) && <span className="size-1.5 rounded-full bg-amber-400" title="Unresolved" />}
        </label>
        {!locked && !isDate && direction === "rtl" && (
          <button
            type="button"
            onClick={insertMarker}
            className="rounded px-1.5 py-0.5 text-xs text-ink-400 hover:bg-ink-800 hover:text-ink-100"
            title={`Insert illegible-segment marker ${ILLEGIBLE_MARKER} at cursor`}
          >
            <CircleHelp className="mr-1 inline size-3.5" />
            Mark illegible part
          </button>
        )}
      </div>

      {multiline ? <textarea rows={6} {...common} className={`${common.className} resize-y`} /> : <input {...common} />}

      <div className="mt-2 flex flex-wrap items-center gap-1.5" role="radiogroup" aria-label={`${label.en} readability`}>
        {STATE_OPTIONS.map((opt) => {
          const active = value.state === opt.value;
          return (
            <button
              key={opt.value}
              type="button"
              role="radio"
              aria-checked={active}
              title={opt.hint}
              onClick={() => {
                if (active) {
                  onChange(withState(value, value.value ? "legible" : "unset"));
                  return;
                }
                if (EMPTY_STATES.includes(opt.value)) {
                  if (value.value.trim()) stash.current = value.value;
                  onChange(withState(value, opt.value));
                } else if (!value.value && stash.current) {
                  onChange({ ...value, state: opt.value, value: stash.current });
                } else {
                  onChange(withState(value, opt.value));
                }
              }}
              className={[
                "inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-xs ring-1 transition",
                active ? STATE_STYLE[opt.value] : "text-ink-400 ring-ink-700 hover:text-ink-200 hover:ring-ink-500",
              ].join(" ")}
            >
              {opt.value === "unreadable" && <EyeOff className="size-3" />}
              {opt.value === "not_present" && <Ban className="size-3" />}
              {opt.label}
            </button>
          );
        })}
        {isDate && (
          <select
            aria-label={`${label.en} calendar`}
            value={(value as unknown as DateFieldValue).calendar}
            onChange={(e) => onChange({ ...value, calendar: e.target.value as Calendar })}
            className="ml-auto rounded-md border border-ink-700 bg-ink-850 px-2 py-0.5 text-xs text-ink-200 outline-none focus:border-accent-500"
          >
            <option value="unknown">Calendar: unknown</option>
            <option value="hijri">Hijri (هـ)</option>
            <option value="gregorian">Gregorian (م)</option>
            <option value="hebrew">Hebrew (עברי)</option>
          </select>
        )}
      </div>
      {invalid && <p className="mt-1.5 text-xs text-red-400">{invalid}</p>}
    </section>
  );
}
