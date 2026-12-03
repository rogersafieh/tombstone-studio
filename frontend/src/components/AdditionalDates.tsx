import { CalendarPlus, Trash2 } from "lucide-react";
import { CALENDAR_LABEL, ROLE_LABEL, emptyAdditionalDate, langTag } from "../lib/annotation";
import type { AdditionalDate, Calendar, DateRole, Language } from "../types";

/**
 * Further dates on the stone beyond the primary birth/death fields: e.g. a death date given
 * in both the Hijri and the Gregorian calendar, or a Hebrew-calendar date next to a civil one.
 */
export function AdditionalDates({
  value,
  onChange,
  language,
  invalid,
}: {
  value: AdditionalDate[];
  onChange: (v: AdditionalDate[]) => void;
  language: Language;
  invalid?: string;
}) {
  const set = (i: number, patch: Partial<AdditionalDate>) =>
    onChange(value.map((d, k) => (k === i ? { ...d, ...patch } : d)));
  const select =
    "rounded border border-ink-700 bg-ink-950 px-1 py-1 text-xs text-ink-200 outline-none focus:border-accent-500";

  return (
    <section
      className={`rounded-lg border bg-ink-900 p-3 ${invalid ? "border-red-600" : "border-ink-800"}`}
      data-testid="additional-dates"
    >
      <div className="mb-2 flex items-center justify-between">
        <span className="text-sm font-medium text-ink-100">
          Additional dates <span className="font-normal text-ink-500">(optional)</span>
        </span>
        <button
          type="button"
          onClick={() => onChange([...value, emptyAdditionalDate()])}
          className="flex items-center gap-1 rounded px-1.5 py-0.5 text-xs text-accent-400 hover:bg-ink-800"
        >
          <CalendarPlus className="size-3.5" /> Add date
        </button>
      </div>
      {value.length === 0 && (
        <p className="text-xs text-ink-500">
          For a second calendar or any further date on the stone (e.g. the death date in both Hijri and Gregorian).
        </p>
      )}
      <ul className="space-y-2">
        {value.map((d, i) => (
          <li key={i} className="space-y-1.5 rounded-md bg-ink-950/60 p-2">
            <div className="flex flex-wrap items-center gap-1.5">
              <select
                aria-label={`Date ${i + 1} role`}
                className={select}
                value={d.role}
                onChange={(e) => set(i, { role: e.target.value as DateRole })}
              >
                {(Object.keys(ROLE_LABEL) as DateRole[]).map((r) => (
                  <option key={r} value={r}>
                    {ROLE_LABEL[r]}
                  </option>
                ))}
              </select>
              <select
                aria-label={`Date ${i + 1} calendar`}
                className={select}
                value={d.calendar}
                onChange={(e) => set(i, { calendar: e.target.value as Calendar })}
              >
                {(Object.keys(CALENDAR_LABEL) as Calendar[]).map((c) => (
                  <option key={c} value={c}>
                    {CALENDAR_LABEL[c]}
                  </option>
                ))}
              </select>
              <select
                aria-label={`Date ${i + 1} readability`}
                className={select}
                value={d.state}
                onChange={(e) => {
                  const state = e.target.value as AdditionalDate["state"];
                  set(i, state === "unreadable" ? { state, value: "" } : { state });
                }}
              >
                <option value="legible">Readable</option>
                <option value="partially_legible">Partial</option>
                <option value="unreadable">Unreadable</option>
              </select>
              <button
                type="button"
                onClick={() => onChange(value.filter((_, k) => k !== i))}
                className="ml-auto rounded p-1 text-ink-500 hover:bg-ink-800 hover:text-red-300"
                aria-label={`Remove date ${i + 1}`}
              >
                <Trash2 className="size-3.5" />
              </button>
            </div>
            <input
              dir="rtl"
              lang={langTag(language)}
              disabled={d.state === "unreadable"}
              value={d.value}
              onChange={(e) => set(i, { value: e.target.value })}
              aria-label={`Date ${i + 1} text`}
              placeholder={d.state === "unreadable" ? "Marked unreadable. No text is stored." : "التاريخ كما هو منقوش…"}
              className="arabic w-full rounded border border-ink-700 bg-ink-950 px-2 py-1 text-right text-base text-ink-100 outline-none focus:border-accent-500 disabled:opacity-50"
            />
          </li>
        ))}
      </ul>
      {invalid && <p className="mt-1.5 text-xs text-red-400">{invalid}</p>}
    </section>
  );
}
