import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import {
  AlertTriangle,
  Bot,
  CheckCheck,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  CloudOff,
  Copy,
  Filter,
  Info,
  Landmark,
  Loader2,
  Lock,
  MessageSquareWarning,
  RefreshCcw,
  RotateCcw,
  Send,
  SkipForward,
  Undo2,
} from "lucide-react";
import { ApiError, api, filterQuery, parseFilter, work } from "../api";
import { isStaff, useAuth } from "../auth";
import { AdditionalDates } from "../components/AdditionalDates";
import { FieldEditor } from "../components/FieldEditor";
import { LegacyPanel } from "../components/LegacyPanel";
import { ImageViewer } from "../components/ImageViewer";
import { Button } from "../components/Layout";
import { StatusBadge } from "../components/StatusBadge";
import { useToast } from "../components/Toast";
import { useAnnotationEditor, type SaveState } from "../hooks/useAnnotationEditor";
import { LANGUAGE_LABEL, LANGUAGE_OPTIONS, completion, validateForVerification } from "../lib/annotation";
import type { PhotoPermissions } from "../authTypes";
import type { Language, PhotoDetail, ValidationProblem } from "../types";

/** Renew the editing lock well inside its 120 s lifetime. */
const LOCK_RENEW_MS = 45_000;

const STAFF_DEFAULT: PhotoPermissions = {
  can_edit: true,
  can_submit: false,
  can_review: false,
  can_verify: true,
  can_manage: true,
  read_only_reason: null,
};
const READ_ONLY: PhotoPermissions = { ...STAFF_DEFAULT, can_edit: false, can_verify: false, can_manage: false };

export function AnnotatePage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const { user } = useAuth();
  const staff = isStaff(user);
  const [params] = useSearchParams();
  const suffix = filterQuery(parseFilter(params));
  const [detail, setDetail] = useState<PhotoDetail | null>(null);
  const [error, setError] = useState<{ status: number; message: string } | null>(null);
  const [empty, setEmpty] = useState(false);

  const load = useCallback(
    async (photoId: number) => {
      try {
        setError(null);
        setDetail(await api.photo(photoId, parseFilter(new URLSearchParams(suffix))));
      } catch (e) {
        setError({ status: e instanceof ApiError ? e.status : 0, message: e instanceof Error ? e.message : String(e) });
      }
    },
    [suffix],
  );

  useEffect(() => {
    if (id) {
      void load(Number(id));
      return;
    }
    // No id: resume where the work is.
    const resume = async () => {
      if (staff) {
        const d = await api.dashboard();
        if (d.next_photo_id) return navigate(`/annotate/${d.next_photo_id}`, { replace: true });
      } else {
        const p = await work.myProgress();
        if (p.next_photo_id) return navigate(`/annotate/${p.next_photo_id}`, { replace: true });
      }
      const all = await api.photos();
      if (all.length) navigate(`/annotate/${all[0].id}`, { replace: true });
      else setEmpty(true);
    };
    resume().catch((e) => setError({ status: 0, message: e instanceof Error ? e.message : String(e) }));
  }, [id, load, navigate, staff]);

  if (empty)
    return (
      <Centered>
        {staff ? (
          <>
            <p className="text-ink-300">No photos imported yet.</p>
            <Link to="/collection" className="mt-3 inline-block text-accent-400 hover:underline">
              Scan and import a collection →
            </Link>
          </>
        ) : (
          <>
            <p className="text-ink-300">No photographs are assigned to you yet.</p>
            <p className="mt-1 text-ink-500">Your project administrator will assign work to you.</p>
          </>
        )}
      </Centered>
    );
  if (error)
    return (
      <Centered>
        <AlertTriangle className="mx-auto mb-2 size-6 text-red-400" />
        <p className="text-red-300">
          {error.status === 404 && !staff ? "This photograph is not assigned to you." : error.message}
        </p>
        <Link to="/" className="mt-3 inline-block text-accent-400 hover:underline">
          Back to {staff ? "the dashboard" : "my work"}
        </Link>
      </Centered>
    );
  if (!detail || (id && detail.id !== Number(id)))
    return (
      <Centered>
        <Loader2 className="mx-auto size-6 animate-spin text-ink-400" />
      </Centered>
    );

  return <Workspace key={`${detail.id}?${suffix}`} detail={detail} suffix={suffix} onReload={() => load(detail.id)} />;
}

function Centered({ children }: { children: ReactNode }) {
  return <div className="grid h-full place-items-center text-center text-sm">{<div>{children}</div>}</div>;
}

/**
 * Editing lock: taken by the first save (server side), renewed while this page stays open and released when
 * it closes. A lock someone else holds makes the page read-only until they finish (or their lock lapses).
 */
function useEditLock(photoId: number, initialHolder: string | null, owned: boolean) {
  const [holder, setHolder] = useState<string | null>(initialHolder);
  const ownedRef = useRef(owned);
  ownedRef.current = owned;

  useEffect(() => {
    if (!owned) return;
    const t = setInterval(() => {
      work.lock(photoId).catch((e) => {
        if (e instanceof ApiError && e.status === 423) setHolder((e.detail as { locked_by?: string })?.locked_by ?? "Someone");
      });
    }, LOCK_RENEW_MS);
    return () => clearInterval(t);
  }, [owned, photoId]);

  useEffect(
    () => () => {
      if (ownedRef.current) work.unlock(photoId).catch(() => {});
    },
    [photoId],
  );

  /** Try to take the lock now (after the other person has finished). */
  const retry = useCallback(async () => {
    try {
      await work.lock(photoId);
      setHolder(null);
      return true;
    } catch (e) {
      if (e instanceof ApiError && e.status === 423) setHolder((e.detail as { locked_by?: string })?.locked_by ?? "Someone");
      return false;
    }
  }, [photoId]);

  return { holder, setHolder, retry };
}

function Workspace({ detail, suffix, onReload }: { detail: PhotoDetail; suffix: string; onReload: () => void }) {
  const navigate = useNavigate();
  const toast = useToast();
  const { user } = useAuth();
  const staff = isStaff(user);
  const perms = detail.permissions ?? (staff ? STAFF_DEFAULT : READ_ONLY);
  const assignment = detail.assignment ?? null;
  const [lockOwned, setLockOwned] = useState(!!detail.lock?.mine);
  const lock = useEditLock(detail.id, detail.lock && !detail.lock.mine ? detail.lock.holder : null, lockOwned);
  const editable = perms.can_edit && !lock.holder;
  const { server, draft, setDraft, flush, saveState, error, lockedBy, savedAt, applyServer, currentVersion, replaceAnnotation } =
    useAnnotationEditor(detail.id, detail.annotation, { editable });
  const [problems, setProblems] = useState<ValidationProblem[]>([]);
  const [busy, setBusy] = useState(false);
  const [returning, setReturning] = useState(false);
  const [note, setNote] = useState("");
  const nb = detail.neighbors;
  const [cemetery, setCemetery] = useState(detail.cemetery ?? "");
  const href = (target: number) => `/annotate/${target}${suffix ? `?${suffix}` : ""}`;

  // A successful save means the server gave us the lock; a 423 means someone else has it.
  useEffect(() => {
    if (savedAt) setLockOwned(true);
  }, [savedAt]);
  useEffect(() => {
    if (lockedBy) lock.setHolder(lockedBy);
  }, [lockedBy]); // eslint-disable-line react-hooks/exhaustive-deps

  const go = useCallback(
    async (target: number | null) => {
      if (!target) return;
      if (editable && !(await flush())) {
        toast("error", "Could not save your changes. Resolve the problem before leaving this photo.");
        return;
      }
      navigate(href(target));
    },
    [flush, navigate, toast, suffix, editable],
  );

  /** Local completeness check shared by Verify and Submit. */
  const complete = useCallback(() => {
    if (!draft) return false;
    const local = validateForVerification(draft);
    if (local.length) {
      setProblems(local);
      toast("error", `${local.length} field(s) still need a value or an explicit readability mark.`);
      return false;
    }
    return true;
  }, [draft, toast]);

  const run = useCallback(
    async (fn: () => Promise<void>) => {
      setBusy(true);
      try {
        await fn();
      } catch (e) {
        if (e instanceof ApiError && e.problems.length) setProblems(e.problems);
        toast("error", e instanceof Error ? e.message : String(e));
        if (e instanceof ApiError && e.status === 409) onReload();
      } finally {
        setBusy(false);
      }
    },
    [toast, onReload],
  );

  const verify = useCallback(
    (andNext: boolean) =>
      run(async () => {
        if (!server || !complete()) return;
        if (!(await flush())) throw new Error("Save failed; not verified.");
        const a = await api.verify(detail.id, currentVersion());
        applyServer(a);
        setProblems([]);
        toast("success", `${detail.file_name} verified.`);
        if (andNext && nb.next_unverified_id) navigate(href(nb.next_unverified_id));
        else onReload();
      }),
    [run, server, complete, flush, currentVersion, applyServer, toast, navigate, detail.id, detail.file_name, nb.next_unverified_id, suffix, onReload],
  );

  const submit = useCallback(
    (andNext: boolean) =>
      run(async () => {
        if (!complete()) return;
        if (!(await flush())) throw new Error("Save failed; not submitted.");
        await work.submit(detail.id, currentVersion());
        setProblems([]);
        toast("success", "Submitted for review. Thank you!");
        if (andNext) {
          const p = await work.myProgress();
          if (p.next_photo_id && p.next_photo_id !== detail.id) return navigate(href(p.next_photo_id));
        }
        onReload();
      }),
    [run, complete, flush, currentVersion, toast, navigate, detail.id, suffix, onReload],
  );

  const approve = useCallback(
    () =>
      run(async () => {
        if (!complete()) return;
        if (!(await flush())) throw new Error("Save failed; not approved.");
        const r = await work.approve(detail.id, currentVersion());
        applyServer(r.annotation);
        toast("success", `Approved and verified (${r.assignment.assignee}).`);
        onReload();
      }),
    [run, complete, flush, currentVersion, applyServer, toast, detail.id, onReload],
  );

  const sendBack = useCallback(
    () =>
      run(async () => {
        if (note.trim().length < 3) {
          toast("error", "Tell the annotator what to correct (at least a few words).");
          return;
        }
        if (!(await flush())) throw new Error("Save failed; not returned.");
        await work.returnForCorrection(detail.id, note.trim());
        toast("info", "Returned for correction.");
        setReturning(false);
        setNote("");
        onReload();
      }),
    [run, note, flush, toast, detail.id, onReload],
  );

  const reopen = () =>
    run(async () => {
      if (!server) return;
      applyServer(await api.reopen(detail.id, currentVersion()));
      toast("info", "Returned to In progress.");
      onReload();
    });

  const primary = useCallback(() => {
    if (perms.can_submit) void submit(true);
    else if (perms.can_review) void approve();
    else if (staff && perms.can_verify && server?.status !== "verified") void verify(true);
  }, [perms, submit, approve, verify, staff, server?.status]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.altKey && e.key === "ArrowLeft") void go(nb.prev_id);
      else if (e.altKey && e.key === "ArrowRight") void go(nb.next_id);
      else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") void flush();
      else if ((e.ctrlKey || e.metaKey) && e.key === "Enter") primary();
      else return;
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [go, flush, primary, nb.prev_id, nb.next_id]);

  if (!draft || !server) return null;
  const problemFor = (f: string) => problems.find((p) => p.field === f)?.message;
  const { done, total } = completion(draft);
  const verified = server.status === "verified";
  const update =
    <K extends keyof typeof draft>(key: K) =>
    (v: (typeof draft)[K]) => {
      setDraft((d) => ({ ...d, [key]: v }));
      if (problems.length) setProblems((ps) => ps.filter((p) => p.field !== key));
    };

  return (
    <div className="flex h-full">
      <div className="min-w-0 flex-1">
        <ImageViewer photoId={detail.id} available={detail.file_available} />
      </div>

      <aside className="flex w-[30rem] shrink-0 flex-col border-l border-ink-800 bg-ink-950">
        <header className="border-b border-ink-800 px-3 py-2">
          <div className="flex items-center justify-between gap-2">
            <div className="min-w-0">
              <div className="truncate font-mono text-sm text-ink-100" title={detail.original_path || undefined}>
                {detail.file_name}
              </div>
              <div className="text-xs text-ink-500">
                {staff ? "Photo" : "Assignment"} {nb.position} of {nb.total}
                {suffix && <Filter className="mx-1 inline size-3 text-sky-400" aria-label="filtered" />} · {done}/{total}{" "}
                fields resolved
              </div>
              <div className="mt-0.5 flex items-center gap-1.5 truncate text-xs text-ink-400">
                <Landmark className="size-3 shrink-0" />
                <span className="truncate">{detail.cemetery ?? "No cemetery assigned"}</span>
                {staff && detail.edit_kind === "edited" && (
                  <span className="rounded bg-sky-500/15 px-1.5 text-[10px] text-sky-300 ring-1 ring-sky-500/40">
                    iPhone edited copy
                  </span>
                )}
              </div>
            </div>
            <div className="flex shrink-0 flex-col items-end gap-1">
              <div className="flex items-center gap-2">
                {editable && <SaveIndicator state={saveState} savedAt={savedAt} />}
                {!editable && (
                  <span className="inline-flex items-center gap-1 text-xs text-ink-500">
                    <Lock className="size-3" /> Read-only
                  </span>
                )}
                <StatusBadge status={server.status} />
              </div>
              {staff && detail.ai_draft && (
                <span
                  data-testid="ai-draft-badge"
                  className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] ring-1 ${
                    verified
                      ? "text-ink-400 ring-ink-700"
                      : "bg-violet-500/10 text-violet-200 ring-violet-500/40"
                  }`}
                  title={`${verified ? "Started as an automatic AI draft and then verified by a person." : "Filled in automatically by AI and not yet checked by a person. Compare every field with the stone, correct it, then verify."} Model: ${detail.ai_draft.model}, ${new Date(detail.ai_draft.created_at).toLocaleString()}.${
                    detail.ai_draft.warnings.length ? ` Warnings: ${detail.ai_draft.warnings.join(" ")}` : ""
                  }`}
                >
                  <Bot className="size-3" /> {verified ? "AI-assisted" : "AI draft · check every field"}
                </span>
              )}
              {assignment && (
                <span
                  title={
                    perms.can_review
                      ? "Submitted for review: check every field against the photograph, then approve or return it with a note."
                      : staff && !perms.can_verify && !verified
                        ? "Assigned: it can be verified once the assignee submits it for review."
                        : assignment.status === "submitted"
                          ? "Submitted: read-only until a reviewer approves it or returns it to you."
                          : undefined
                  }
                >
                  <AssignmentChip status={assignment.status} label={assignment.status_label} who={staff ? assignment.assignee : null} />
                </span>
              )}
            </div>
          </div>
          <div className="mt-2 h-1 overflow-hidden rounded bg-ink-800">
            <div className="h-full bg-accent-500 transition-all" style={{ width: `${(done / total) * 100}%` }} />
          </div>
        </header>

        <div className="flex-1 space-y-2 overflow-y-auto p-3">
          {lock.holder && perms.can_edit && (
            <Banner tone="amber" icon={<Lock className="size-4" />}>
              <b>{lock.holder}</b> is editing this photo right now, so it is read-only for you to prevent overwriting
              their work.
              <Button
                variant="secondary"
                className="mt-2 w-full"
                onClick={async () => {
                  if (await lock.retry()) {
                    setLockOwned(true);
                    onReload();
                  } else toast("info", "Still being edited. Try again in a minute.");
                }}
              >
                <RefreshCcw className="size-4" /> Check again
              </Button>
            </Banner>
          )}
          {saveState === "conflict" && (
            <Banner tone="red" icon={<AlertTriangle className="size-4" />}>
              Someone saved a newer version of this annotation (another person or another window). Your latest edits
              were <b>not</b> saved, so nothing was overwritten.
              <Button variant="secondary" className="mt-2 w-full" onClick={onReload}>
                <RefreshCcw className="size-4" /> Load the saved version
              </Button>
            </Banner>
          )}
          {saveState === "error" && (
            <Banner tone="red" icon={<CloudOff className="size-4" />}>
              <b>Save failed:</b> {error} Your edits are still on this page{error?.includes("session") ? "" : " and will be retried"}.
              <Button variant="secondary" className="mt-2 w-full" onClick={() => void flush()}>
                Retry now
              </Button>
            </Banner>
          )}
          {!detail.file_available && (
            <Banner tone="red" icon={<AlertTriangle className="size-4" />}>
              {detail.original_path ? (
                <>
                  Original file not found at <span className="font-mono break-all">{detail.original_path}</span>. Re-import
                  the folder from its new location to relink it; annotations are kept.
                </>
              ) : (
                <>The original photograph is currently unavailable on the server. Please tell your administrator.</>
              )}
            </Banner>
          )}
          {assignment?.status === "returned" && (
            <Banner tone="amber" icon={<MessageSquareWarning className="size-4" />}>
              <div className="font-medium">
                Returned for correction{assignment.reviewer ? ` by ${assignment.reviewer}` : ""}
                {assignment.reviewed_at ? ` · ${new Date(assignment.reviewed_at).toLocaleString()}` : ""}
              </div>
              <p className="mt-1 whitespace-pre-wrap" dir="auto">
                {assignment.review_note}
              </p>
            </Banner>
          )}
          {verified && (
            <Banner tone="green" icon={<CheckCheck className="size-4" />}>
              Verified{server.verified_by ? ` by ${server.verified_by}` : ""}
              {server.verified_at ? ` · ${new Date(server.verified_at).toLocaleString()}` : ""}.
              {staff && perms.can_edit && (
                <> Editing any field will return it to <b>In progress</b> until verified again.</>
              )}
            </Banner>
          )}

          {staff && detail.counterparts.length > 0 && (
            <Banner tone="blue" icon={<Copy className="size-4" />}>
              {detail.edit_kind === "edited" ? "Edited copy of " : "An edited copy exists: "}
              {detail.counterparts.map((c) => (
                <Link key={c.id} to={href(c.id)} className="font-mono text-sky-300 hover:underline">
                  {c.file_name}
                </Link>
              ))}
              . Both are kept; annotate whichever is more legible (or both).
            </Banner>
          )}

          {staff && (
            <LegacyPanel
              photoId={detail.id}
              verified={verified}
              language={draft.language}
              current={{
                full_name: draft.full_name.value,
                birth_date: draft.birth_date.value,
                death_date: draft.death_date.value,
                inscription: draft.inscription.value,
                grave_id: draft.grave_id.value,
                additional_dates: draft.additional_dates.map((d) => d.value).join(" · "),
                notes: draft.notes,
              }}
              beforeApply={flush}
              version={currentVersion}
              onApplied={(a) => {
                replaceAnnotation(a);
                setProblems([]);
              }}
            />
          )}

          <fieldset disabled={!editable} className="min-w-0 space-y-2 disabled:opacity-80" aria-label="Transcription">
            <LanguagePicker value={draft.language} onChange={update("language")} invalid={problemFor("language")} />

            {(["full_name", "birth_date", "death_date", "inscription"] as const).map((key) => (
              <FieldEditor
                key={key}
                field={key}
                multiline={key === "inscription"}
                language={draft.language}
                value={draft[key]}
                onChange={update(key)}
                invalid={problemFor(key)}
              />
            ))}

            <AdditionalDates
              value={draft.additional_dates}
              onChange={update("additional_dates")}
              language={draft.language}
              invalid={problemFor("additional_dates")}
            />

            <section className="rounded-lg border border-ink-800 bg-ink-900 p-3">
              <label htmlFor="notes" className="mb-2 block text-sm font-medium text-ink-100">
                Annotator notes <span className="font-normal text-ink-500">(not part of the transcription)</span>
              </label>
              <textarea
                id="notes"
                dir="auto"
                rows={2}
                value={draft.notes}
                onChange={(e) => update("notes")(e.target.value)}
                className="w-full resize-y rounded-md border border-ink-700 bg-ink-950 px-3 py-2 text-sm text-ink-100 outline-none focus:border-accent-500"
                placeholder="e.g. lower third eroded, second photo of same grave…"
              />
            </section>
          </fieldset>

          <details className="rounded-lg border border-ink-800 bg-ink-900 p-3 text-xs text-ink-400">
            <summary className="cursor-pointer text-ink-300">
              <Info className="mr-1 inline size-3.5" /> Photo details & shortcuts
            </summary>
            <dl className="mt-2 grid grid-cols-[7rem_1fr] gap-y-1">
              <dt>Dimensions</dt>
              <dd>{detail.width && detail.height ? `${detail.width} × ${detail.height}` : "unknown"}</dd>
              {staff && (
                <>
                  <dt>Captured</dt>
                  <dd>{detail.captured_at ?? "unknown"}</dd>
                  <dt>Format / size</dt>
                  <dd>
                    {detail.format} · {(detail.file_size / 1048576).toFixed(1)} MB
                  </dd>
                  <dt>SHA-256</dt>
                  <dd className="font-mono break-all">{detail.sha256}</dd>
                </>
              )}
              {detail.original_path && (
                <>
                  <dt>Original</dt>
                  <dd className="font-mono break-all">{detail.original_path}</dd>
                </>
              )}
              <dt>Version</dt>
              <dd>
                {server.version}
                {server.annotator && <span className="text-ink-500"> · transcribed by {server.annotator}</span>}
              </dd>
              {staff && (
                <>
                  <dt>Cemetery</dt>
                  <dd>
                    <form
                      className="flex gap-1"
                      onSubmit={async (e) => {
                        e.preventDefault();
                        try {
                          await api.setPhotoCemetery(detail.id, cemetery.trim() || null);
                          toast("success", "Cemetery updated.");
                          onReload();
                        } catch (err) {
                          toast("error", err instanceof Error ? err.message : String(err));
                        }
                      }}
                    >
                      <input
                        value={cemetery}
                        onChange={(e) => setCemetery(e.target.value)}
                        placeholder="Unassigned"
                        aria-label="Cemetery"
                        className="min-w-0 flex-1 rounded border border-ink-700 bg-ink-950 px-1.5 py-0.5 text-ink-100 outline-none focus:border-accent-500"
                      />
                      <button className="rounded px-1.5 text-accent-400 hover:bg-ink-800" type="submit">
                        Save
                      </button>
                    </form>
                  </dd>
                </>
              )}
            </dl>
            {staff && detail.sources.length > 0 && (
              <div className="mt-3">
                <div className="mb-1 text-ink-300">
                  Source files ({detail.sources.length}){detail.sources.length > 1 && ": identical bytes found at"}
                </div>
                <ul className="space-y-1">
                  {detail.sources.map((s) => (
                    <li key={s.path} className={`font-mono break-all ${s.available ? "" : "text-amber-400"}`}>
                      {s.path}
                      {s.cemetery_name && <span className="ml-1 font-sans text-ink-500">({s.cemetery_name})</span>}
                      {!s.available && <span className="ml-1 font-sans">(missing)</span>}
                    </li>
                  ))}
                </ul>
                <p className="mt-1 text-ink-500">
                  <span
                    className="inline-flex cursor-help items-center gap-1"
                    title="File names may carry catalogue labels (record number, name). They are source metadata, not transcriptions."
                  >
                    <Info className="size-3" /> About file names
                  </span>
                </p>
              </div>
            )}
            <p className="mt-3 leading-relaxed">
              Your work is saved automatically to the central database a moment after you stop typing.{" "}
              <kbd>Alt+←/→</kbd> previous/next · <kbd>Ctrl+S</kbd> save now · <kbd>Ctrl+Enter</kbd>{" "}
              {perms.can_submit ? "submit & next" : perms.can_review ? "approve" : "verify & next"} · viewer: <kbd>+</kbd>/
              <kbd>-</kbd> zoom, <kbd>0</kbd> fit, <kbd>R</kbd> rotate, drag to pan, scroll to zoom.
            </p>
          </details>
        </div>

        <footer className="space-y-2 border-t border-ink-800 bg-ink-900 p-3">
          {perms.can_review ? (
            returning ? (
              <div className="space-y-2">
                <label htmlFor="return-note" className="block text-xs font-medium text-ink-300">
                  What should {assignment?.assignee ?? "the annotator"} correct?
                </label>
                <textarea
                  id="return-note"
                  dir="auto"
                  rows={3}
                  autoFocus
                  value={note}
                  onChange={(e) => setNote(e.target.value)}
                  placeholder="e.g. Line 3 of the inscription: the father's name is partly legible, not unreadable."
                  className="w-full resize-y rounded-md border border-ink-700 bg-ink-950 px-3 py-2 text-sm text-ink-100 outline-none focus:border-accent-500"
                />
                <div className="flex gap-2">
                  <Button variant="ghost" className="flex-1" onClick={() => setReturning(false)}>
                    Cancel
                  </Button>
                  <Button variant="danger" className="flex-1" disabled={busy || note.trim().length < 3} onClick={sendBack}>
                    <Undo2 className="size-4" /> Return for correction
                  </Button>
                </div>
              </div>
            ) : (
              <div className="flex gap-2">
                <Button variant="secondary" className="flex-1" disabled={busy} onClick={() => setReturning(true)}>
                  <Undo2 className="size-4" /> Return…
                </Button>
                <Button variant="primary" className="flex-1" disabled={busy} onClick={approve}>
                  {busy ? <Loader2 className="size-4 animate-spin" /> : <CheckCircle2 className="size-4" />} Approve & verify
                </Button>
              </div>
            )
          ) : perms.can_submit ? (
            <div className="flex gap-2">
              <Button variant="secondary" className="flex-1" disabled={busy || !editable} onClick={() => submit(false)}>
                <Send className="size-4" /> Submit
              </Button>
              <Button variant="primary" className="flex-1" disabled={busy || !editable} onClick={() => submit(true)}>
                {busy ? <Loader2 className="size-4 animate-spin" /> : <Send className="size-4" />} Submit & next
              </Button>
            </div>
          ) : staff && verified ? (
            <div className="flex gap-2">
              <Button variant="secondary" className="flex-1" disabled={busy || !perms.can_edit} onClick={reopen}>
                <RotateCcw className="size-4" /> Reopen
              </Button>
              <Button variant="primary" className="flex-1" disabled={!nb.next_unverified_id} onClick={() => go(nb.next_unverified_id)}>
                <SkipForward className="size-4" /> Next unverified
              </Button>
            </div>
          ) : staff && perms.can_verify ? (
            <div className="flex gap-2">
              <Button variant="secondary" className="flex-1" disabled={busy || !editable} onClick={() => verify(false)}>
                <CheckCheck className="size-4" /> Verify
              </Button>
              <Button variant="primary" className="flex-1" disabled={busy || !editable} onClick={() => verify(true)}>
                {busy ? <Loader2 className="size-4 animate-spin" /> : <CheckCheck className="size-4" />} Verify & next
              </Button>
            </div>
          ) : (
            perms.read_only_reason && !staff && <p className="px-1 text-center text-xs text-ink-400">{perms.read_only_reason}</p>
          )}
          <div className="flex items-center gap-2">
            <Button variant="ghost" className="flex-1" disabled={!nb.prev_id} onClick={() => go(nb.prev_id)}>
              <ChevronLeft className="size-4" /> Previous
            </Button>
            <Button variant="ghost" className="flex-1" disabled={!nb.next_id} onClick={() => go(nb.next_id)}>
              Next <ChevronRight className="size-4" />
            </Button>
          </div>
        </footer>
      </aside>
    </div>
  );
}

const CHIP: Record<string, string> = {
  assigned: "text-ink-300 ring-ink-600",
  in_progress: "text-amber-300 ring-amber-500/40",
  submitted: "text-sky-300 ring-sky-500/40",
  returned: "text-orange-300 ring-orange-500/40",
  approved: "text-accent-300 ring-accent-500/40",
  revoked: "text-ink-500 ring-ink-700",
};

export function AssignmentChip({ status, label, who }: { status: string; label: string; who?: string | null }) {
  return (
    <span className={`rounded-full px-2 py-0.5 text-[11px] ring-1 ${CHIP[status] ?? CHIP.assigned}`} title="Assignment status">
      {label}
      {who ? ` · ${who}` : ""}
    </span>
  );
}

export function SaveIndicator({ state, savedAt }: { state: SaveState; savedAt?: Date | null }) {
  const map: Record<SaveState, [string, string]> = {
    saved: ["Saved", "text-accent-400"],
    dirty: ["Unsaved changes", "text-amber-400"],
    saving: ["Saving…", "text-sky-400"],
    error: ["Save failed", "text-red-400"],
    conflict: ["Not saved: conflict", "text-red-400"],
    locked: ["Not saved: locked", "text-red-400"],
  };
  const [label, color] = map[state];
  const Icon = state === "saving" ? Loader2 : state === "saved" ? CheckCircle2 : state === "dirty" ? null : CloudOff;
  return (
    <span
      className={`inline-flex items-center gap-1 text-xs font-medium ${color}`}
      role="status"
      aria-live="polite"
      data-testid="save-state"
      title={state === "saved" && savedAt ? `Saved to the central database at ${savedAt.toLocaleTimeString()}` : undefined}
    >
      {Icon && <Icon className={`size-3.5 ${state === "saving" ? "animate-spin" : ""}`} />}
      {label}
      {state === "saved" && savedAt && (
        <span className="font-normal text-ink-500">
          {savedAt.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
        </span>
      )}
    </span>
  );
}

function LanguagePicker({
  value,
  onChange,
  invalid,
}: {
  value: Language;
  onChange: (v: Language) => void;
  invalid?: string;
}) {
  return (
    <section className={`rounded-lg border bg-ink-900 p-3 ${invalid ? "border-red-600" : "border-ink-800"}`}>
      <div className="mb-2 flex items-center justify-between">
        <span className="text-sm font-medium text-ink-100">Inscription language</span>
        <span className="text-xs text-ink-500">{LANGUAGE_LABEL[value]}</span>
      </div>
      <div className="grid grid-cols-4 gap-1.5" role="radiogroup" aria-label="Inscription language">
        {LANGUAGE_OPTIONS.map((o) => (
          <button
            key={o.value}
            type="button"
            role="radio"
            aria-checked={value === o.value}
            onClick={() => onChange(o.value)}
            className={`rounded-md px-2 py-1.5 text-xs ring-1 transition disabled:cursor-not-allowed ${
              value === o.value
                ? "bg-accent-500/15 text-accent-200 ring-accent-500/50"
                : "text-ink-300 ring-ink-700 hover:ring-ink-500"
            }`}
          >
            <div className="font-medium">{o.label}</div>
            <div className="arabic text-[13px] leading-tight text-ink-400">{o.native}</div>
          </button>
        ))}
      </div>
      {invalid && <p className="mt-1.5 text-xs text-red-400">{invalid}</p>}
    </section>
  );
}

function Banner({
  tone,
  icon,
  children,
}: {
  tone: "red" | "green" | "blue" | "amber";
  icon: ReactNode;
  children: ReactNode;
}) {
  const cls = {
    red: "bg-red-950/50 text-red-200 ring-red-800/70",
    blue: "bg-sky-500/10 text-sky-100 ring-sky-500/30",
    amber: "bg-amber-500/10 text-amber-100 ring-amber-500/30",
    green: "bg-accent-500/10 text-accent-200 ring-accent-500/30",
  }[tone];
  return (
    <div className={`flex gap-2 rounded-lg px-2.5 py-2 text-[13px] leading-snug ring-1 ${cls}`}>
      <span className="mt-0.5 shrink-0">{icon}</span>
      <div className="min-w-0 flex-1">{children}</div>
    </div>
  );
}
