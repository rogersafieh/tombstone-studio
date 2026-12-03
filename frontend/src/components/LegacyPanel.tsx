import { useCallback, useEffect, useState, type ReactNode } from "react";
import { AlertTriangle, Archive, Check, ChevronDown, ChevronRight, Info, Lock, Pencil, Undo2, X } from "lucide-react";
import { ApiError, api } from "../api";
import { langTag } from "../lib/annotation";
import { containsHebrew, hebrewToArabic, isNameItem } from "../lib/hebrewToArabic";
import type {
  Annotation,
  Calendar,
  Language,
  LegacyFlag,
  LegacyItem,
  LegacyPanelData,
  LegacyTarget,
} from "../types";
import { Button } from "./Layout";

const TARGET_LABEL: Record<LegacyTarget, string> = {
  full_name: "Full name",
  birth_date: "Birth date",
  death_date: "Death date",
  inscription: "Inscription",
  grave_id: "Grave ID",
  additional_dates: "Additional dates",
  notes: "Annotator notes",
};
const CALENDARS: Calendar[] = ["unknown", "gregorian", "hijri", "hebrew"];
const DATE_TARGETS: LegacyTarget[] = ["birth_date", "death_date", "additional_dates"];

/** Small "i" with a native tooltip: keeps long explanations out of the layout. */
function InfoTip({ text, className = "" }: { text: string; className?: string }) {
  return (
    <span title={text} aria-label={text} role="img" tabIndex={0} className={`inline-flex cursor-help text-ink-500 hover:text-ink-300 ${className}`}>
      <Info className="size-3.5" />
    </span>
  );
}

const INTRO_TIP =
  "Imported from an external file with unknown origin and method; names often equal the catalogue label. " +
  "Nothing is applied unless you accept or edit it, so check each value against the stone. " +
  "Hidden from benchmark transcription and never sent to a model.";

const SEVERITY_STYLE: Record<LegacyFlag["severity"], string> = {
  contradiction: "bg-red-950/60 text-red-200 ring-red-700/70",
  warning: "bg-amber-950/50 text-amber-200 ring-amber-700/60",
  info: "bg-ink-800 text-ink-300 ring-ink-700",
};

const same = (a: string, b: string) => a.normalize("NFC").replace(/\s+/g, " ").trim() === b.normalize("NFC").replace(/\s+/g, " ").trim();

type Pending = { item: LegacyItem; decision: "accepted" | "edited"; target: LegacyTarget; value?: Record<string, unknown>; current: string };

export function LegacyPanel({
  photoId,
  verified,
  current,
  language,
  beforeApply,
  version,
  onApplied,
}: {
  photoId: number;
  /** The annotation is verified: legacy values cannot be applied until it is reopened. */
  verified: boolean;
  /** What the annotator has entered so far, per target (plain text), to show agreement or difference. */
  current: Partial<Record<LegacyTarget, string>>;
  language: Language;
  /** Save pending edits before a value is applied; false aborts. */
  beforeApply: () => Promise<boolean>;
  version: () => number;
  onApplied: (a: Annotation) => void;
}) {
  const [data, setData] = useState<LegacyPanelData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState(false); // collapsed by default on every photo
  const [editing, setEditing] = useState<{ key: string; value: string; target: LegacyTarget; calendar: Calendar } | null>(null);
  const [targets, setTargets] = useState<Record<string, LegacyTarget>>({});
  const [pending, setPending] = useState<Pending | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [raw, setRaw] = useState(false);

  const load = useCallback(async () => {
    try {
      setData(await api.legacyPanel(photoId));
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, [photoId]);

  useEffect(() => {
    void load();
  }, [load]);

  const decide = async (
    item: LegacyItem,
    decision: "accepted" | "edited" | "rejected" | "reset",
    target?: LegacyTarget,
    value?: Record<string, unknown>,
    replace = false,
  ) => {
    setMessage(null);
    if (decision === "accepted" || decision === "edited") {
      if (!(await beforeApply())) {
        setMessage("Save your current edits first (autosave failed).");
        return;
      }
    }
    try {
      const res = await api.reviewLegacy(photoId, {
        item_key: item.key,
        decision,
        target: target ?? null,
        value: value ?? null,
        expected_version: decision === "accepted" || decision === "edited" ? version() : null,
        replace,
      });
      if (decision === "accepted" || decision === "edited") onApplied(res.annotation);
      setPending(null);
      setEditing(null);
      await load();
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && (e.detail as { would_overwrite?: boolean })?.would_overwrite) {
        const cur = String((e.detail as { current?: string }).current ?? "");
        setPending({ item, decision: decision as "accepted" | "edited", target: target ?? item.default_target, value, current: cur });
        return;
      }
      setMessage(e instanceof Error ? e.message : String(e));
    }
  };

  const flagCount = data?.has_legacy && !data.protected ? data.items.flatMap((i) => i.flags).filter((f) => f.severity !== "info").length : 0;
  const hasContradiction = !!data?.items.some((i) => i.flags.some((f) => f.severity === "contradiction"));

  const toggle = (
    <div className="flex items-center gap-1.5">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
        aria-expanded={open}
      >
        {open ? <ChevronDown className="size-4 text-ink-400" /> : <ChevronRight className="size-4 text-ink-400" />}
        <Archive className="size-3.5 shrink-0 text-ink-400" />
        <span className="text-sm font-medium text-ink-100">Reference Data</span>
        <span className="rounded bg-ink-800 px-1.5 text-[10px] text-ink-400 ring-1 ring-ink-700">Unverified</span>
      </button>
      <InfoTip text={INTRO_TIP} />
      {flagCount > 0 && (
        <span
          title={`${flagCount} value${flagCount === 1 ? "" : "s"} flagged: open to see ${hasContradiction ? "the contradictions" : "the warnings"}`}
          className={`inline-flex items-center gap-0.5 text-[11px] ${hasContradiction ? "text-red-300" : "text-amber-300"}`}
        >
          <AlertTriangle className="size-3.5" />
          {flagCount}
        </span>
      )}
      {data?.has_legacy && !data.protected && (
        <span className="text-[11px] text-ink-500">
          {data.record_count} record{data.record_count === 1 ? "" : "s"}
        </span>
      )}
    </div>
  );

  const shell = (children: ReactNode) => (
    <section className="rounded-lg border border-ink-800 bg-ink-900/60 px-2.5 py-2" data-testid="legacy-panel">
      {toggle}
      {open && <div className="mt-2 space-y-2">{children}</div>}
    </section>
  );

  if (error) return shell(<p className="text-xs text-red-300">{error}</p>);
  if (!data) return shell(<p className="text-xs text-ink-500">Loading…</p>);

  if (data.protected)
    return shell(
      <div className="flex gap-2 rounded-md bg-ink-900 p-3 text-xs text-ink-300 ring-1 ring-ink-700" data-testid="legacy-protected">
        <Lock className="mt-0.5 size-4 shrink-0 text-sky-300" />
        <div>
          <b className="text-ink-100">Hidden to keep the benchmark independent.</b> This photo is held out
          ({data.protected_reason}). Its legacy values are not shown, cannot be applied, and are never used for training
          (<span className="font-mono">split: test</span>).
        </div>
      </div>,
    );

  if (!data.has_legacy)
    return shell(
      <p className="text-xs text-ink-500" data-testid="legacy-none">
        No legacy record for this photo.
      </p>,
    );

  // Values that map onto an annotation field first; everything else (parents, places, symbols…) below.
  const main = data.items.filter((i) => i.default_target !== "notes");
  const rest = data.items.filter((i) => i.default_target === "notes");
  const contradictions = data.items.flatMap((i) => i.flags).filter((f) => f.severity === "contradiction");
  const recName = (id: number) => data.records.find((r) => r.id === id)?.gt_file_name ?? `#${id}`;

  const card = (item: LegacyItem) => {
    const target = targets[item.key] ?? item.default_target;
    const isEditing = editing?.key === item.key;
    const cur = current[target] ?? "";
    const verdict = item.decision;
    const date = DATE_TARGETS.includes(target);
    // Names are written in Hebrew letters in the reference file. Unless the stone is Hebrew, show them in Arabic
    // script (automatic, letter by letter). Applying that spelling is recorded as an edit; the original is kept.
    const arabicView = language !== "hebrew" && isNameItem(item.label, item.default_target) && containsHebrew(item.value);
    const shown = arabicView ? hebrewToArabic(item.value) : item.value;
    return (
      <div
        key={item.key}
        data-testid={`legacy-item-${item.key.split(":")[1]}`}
        className={`rounded-md p-2 ring-1 ${
          item.flags.some((f) => f.severity === "contradiction") ? "bg-red-950/20 ring-red-800/60" : "bg-ink-900 ring-ink-800"
        }`}
      >
        <div className="flex items-baseline justify-between gap-2">
          <span className="flex items-center gap-1 text-xs font-medium text-ink-300">
            {item.label}
            {item.flags.some((f) => f.severity === "info") && (
              <InfoTip text={item.flags.filter((f) => f.severity === "info").map((f) => f.message).join(" ")} />
            )}
          </span>
          {data.records.length > 1 && <span className="truncate font-mono text-[10px] text-ink-500">{recName(item.record_id)}</span>}
        </div>
        <div
          className="arabic mt-0.5 text-[15px] leading-snug break-words whitespace-pre-wrap text-ink-100"
          dir="auto"
          lang={arabicView ? "ar" : undefined}
        >
          {shown}
        </div>
        {arabicView && (
          <div className="flex items-center gap-1 text-[10px] text-ink-500">
            <span dir="rtl" lang="he">{item.value}</span>
            <InfoTip text="The reference file spells this name with Hebrew letters. The Arabic spelling above is converted automatically, letter by letter, and can be wrong (for example س/ص, ت/ط, ه/ة): check it against the stone. The original Hebrew is kept unchanged." />
          </div>
        )}
        {item.flags.some((f) => f.severity !== "info") && (
          <ul className="mt-1 space-y-0.5">
            {item.flags
              .filter((f) => f.severity !== "info")
              .map((f, i) => (
                <li key={i} className={`flex items-start gap-1 rounded px-1.5 py-0.5 text-[11px] leading-snug ring-1 ${SEVERITY_STYLE[f.severity]}`}>
                  <AlertTriangle className="mt-0.5 size-3 shrink-0" />
                  <span>{f.message}</span>
                </li>
              ))}
          </ul>
        )}
        {item.other_values.length > 0 && (
          <div className="mt-1 text-[11px] text-amber-200">
            Other record{item.other_values.length > 1 ? "s" : ""}:{" "}
            {item.other_values.map((o) => (
              <span key={o.record_id} dir="auto" className="mr-2 rounded bg-ink-800 px-1">
                {o.value ?? "(absent)"}
              </span>
            ))}
          </div>
        )}
        {cur && (
          <div className={`mt-1 text-[11px] ${same(cur, shown) ? "text-accent-300" : "text-amber-300"}`}>
            {same(cur, shown) ? "Matches" : "Differs from"} your {TARGET_LABEL[target].toLowerCase()}:{" "}
            <span dir="auto">{cur}</span>
          </div>
        )}

        {verdict && (
          <div className="mt-1.5 flex items-center gap-2 text-[11px]" data-testid="legacy-decision">
            <span className={verdict.decision === "rejected" ? "text-ink-500" : "text-accent-300"}>
              {verdict.decision === "rejected"
                ? "Rejected"
                : `${verdict.decision === "edited" ? "Edited and applied" : "Accepted"} → ${TARGET_LABEL[verdict.target ?? "notes"]}`}
            </span>
            {verdict.decision === "rejected" && (
              <button type="button" className="inline-flex items-center gap-1 text-sky-300 hover:underline" onClick={() => void decide(item, "reset")}>
                <Undo2 className="size-3" /> Undo
              </button>
            )}
          </div>
        )}

        {pending?.item.key === item.key && (
          <div className="mt-2 rounded bg-amber-950/40 p-2 text-xs text-amber-100 ring-1 ring-amber-700/60" role="alert">
            {TARGET_LABEL[pending.target]} already contains <span dir="auto" className="font-medium">{pending.current}</span>. Replace it?
            <div className="mt-1.5 flex gap-2">
              <Button variant="primary" className="!py-1 text-xs" onClick={() => void decide(item, pending.decision, pending.target, pending.value, true)}>
                Replace
              </Button>
              <Button variant="ghost" className="!py-1 text-xs" onClick={() => setPending(null)}>
                Keep mine
              </Button>
            </div>
          </div>
        )}

        {isEditing ? (
          <div className="mt-2 space-y-1.5">
            <textarea
              aria-label={`Edit ${item.label}`}
              dir="auto"
              lang={langTag(language)}
              rows={item.value.length > 60 ? 4 : 2}
              value={editing.value}
              onChange={(e) => setEditing({ ...editing, value: e.target.value })}
              className="arabic w-full resize-y rounded-md border border-ink-700 bg-ink-950 px-2 py-1.5 text-sm text-ink-100 outline-none focus:border-accent-500"
            />
            {DATE_TARGETS.includes(editing.target) && (
              <label className="flex items-center gap-2 text-xs text-ink-400">
                Calendar
                <select
                  aria-label="Calendar"
                  value={editing.calendar}
                  onChange={(e) => setEditing({ ...editing, calendar: e.target.value as Calendar })}
                  className="rounded border border-ink-700 bg-ink-950 px-1 py-0.5 text-ink-200"
                >
                  {CALENDARS.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>
              </label>
            )}
            <div className="flex gap-2">
              <Button
                variant="primary"
                className="!py-1 text-xs"
                disabled={verified || !editing.value.trim()}
                onClick={() =>
                  void decide(item, "edited", editing.target, { value: editing.value, ...(DATE_TARGETS.includes(editing.target) ? { calendar: editing.calendar } : {}) })
                }
              >
                <Check className="size-3.5" /> Apply edited value
              </Button>
              <Button variant="ghost" className="!py-1 text-xs" onClick={() => setEditing(null)}>
                Cancel
              </Button>
            </div>
          </div>
        ) : (
          !verdict && (
            <div className="mt-2 flex flex-wrap items-center gap-1.5">
              {item.targets.length > 1 && (
                <select
                  aria-label={`Apply ${item.label} to`}
                  value={target}
                  onChange={(e) => setTargets({ ...targets, [item.key]: e.target.value as LegacyTarget })}
                  className="rounded border border-ink-700 bg-ink-950 px-1 py-1 text-xs text-ink-200"
                >
                  {item.targets.map((t) => (
                    <option key={t} value={t}>
                      → {TARGET_LABEL[t]}
                    </option>
                  ))}
                </select>
              )}
              {item.targets.length === 1 && <span className="text-[11px] text-ink-500">→ {TARGET_LABEL[target]}</span>}
              <Button
                variant="secondary"
                className="!py-1 text-xs"
                disabled={verified || (!arabicView && item.requires_edit && (target === "inscription" || target === "full_name"))}
                title={
                  verified
                    ? "Verified annotations are never overwritten. Reopen it first."
                    : arabicView
                      ? "Apply the Arabic spelling shown (recorded as an edited value)"
                      : item.requires_edit && (target === "inscription" || target === "full_name")
                        ? "This value mixes scripts: edit it down to what is carved first."
                        : "Apply exactly this value"
                }
                onClick={() => void (arabicView ? decide(item, "edited", target, { value: shown }) : decide(item, "accepted", target))}
              >
                <Check className="size-3.5" /> Accept
              </Button>
              <Button
                variant="secondary"
                className="!py-1 text-xs"
                disabled={verified}
                onClick={() => setEditing({ key: item.key, value: shown, target, calendar: item.calendar })}
              >
                <Pencil className="size-3.5" /> Edit
              </Button>
              <Button variant="ghost" className="!py-1 text-xs" onClick={() => void decide(item, "rejected")}>
                <X className="size-3.5" /> Reject
              </Button>
            </div>
          )
        )}
        {date && target === "additional_dates" && !verdict && !isEditing && (
          <p className="mt-1 text-[10px] text-ink-500">Added as a further date on the stone (role and calendar are kept).</p>
        )}
      </div>
    );
  };

  return shell(
    <>
      {data.records.length > 1 && (
        <div className="flex items-start gap-1.5 rounded bg-amber-950/40 px-2 py-1 text-[11px] leading-snug text-amber-100 ring-1 ring-amber-700/60" data-testid="legacy-multi">
          <AlertTriangle className="mt-0.5 size-3 shrink-0" />
          <div>
            {data.records.length} records for this photo (same file catalogued under different names).
            {data.conflicts.length > 0 && <> Differ in: {data.conflicts.map((c) => c.key).join(", ")}.</>}
          </div>
        </div>
      )}
      {contradictions.length > 0 && (
        <div className="flex items-center gap-1.5 rounded bg-red-950/40 px-2 py-1 text-[11px] text-red-100 ring-1 ring-red-700/60" data-testid="legacy-contradictions">
          <AlertTriangle className="size-3 shrink-0" />
          {contradictions.length} contradictory value{contradictions.length === 1 ? "" : "s"}, marked below.
        </div>
      )}
      {message && <p className="text-xs text-red-300" role="alert">{message}</p>}
      {verified && (
        <p className="text-[11px] text-ink-400">Verified: values can be read, not applied. Reopen to change.</p>
      )}

      <div className="space-y-1.5">{main.map(card)}</div>
      {rest.length > 0 && (
        <details className="rounded-md ring-1 ring-ink-800">
          <summary className="cursor-pointer px-2.5 py-1.5 text-xs text-ink-300">
            Other information ({rest.length}): parents, places, circumstances, symbols
          </summary>
          <div className="space-y-1.5 p-1.5">{rest.map(card)}</div>
        </details>
      )}
      {data.siblings.length > 0 && (
        <p className="text-[11px] text-ink-500">
          {data.siblings.length} further record{data.siblings.length === 1 ? "" : "s"} in the file name another photograph of this stone
          (not in the library){data.siblings.every((s) => s.identical_to_a_record) ? ", with identical values" : ""}.
        </p>
      )}

      <button type="button" className="text-xs text-sky-300 hover:underline" onClick={() => setRaw((r) => !r)}>
        {raw ? "Hide" : "Show"} original records, field by field
      </button>
      {raw &&
        data.records.map((r) => (
          <div key={r.id} className="rounded-md bg-ink-950 p-2 text-[11px] ring-1 ring-ink-800" data-testid="legacy-raw">
            <div className="mb-1 break-all font-mono text-ink-500">
              {r.gt_image_path} · file line {r.gt_line ?? "?"} · {r.match_tier}
            </div>
            <dl className="grid grid-cols-[8rem_1fr] gap-x-2 gap-y-0.5">
              {r.fields.map((f) => (
                <div key={f.id} className="contents">
                  <dt className="font-mono text-ink-500">{f.key}</dt>
                  <dd dir="auto" className="break-words whitespace-pre-wrap text-ink-200">
                    {f.value ?? <em className="text-ink-500">(statement)</em>}
                  </dd>
                </div>
              ))}
            </dl>
          </div>
        ))}
    </>,
  );
}
