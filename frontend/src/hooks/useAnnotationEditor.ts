import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, REAUTHENTICATED_EVENT, api } from "../api";
import { pickFields, sameContent } from "../lib/annotation";
import type { Annotation, AnnotationFields } from "../types";

/**
 * saved    - everything on screen is in the central database
 * dirty    - edits waiting for the autosave debounce
 * saving   - request in flight
 * error    - the save failed (network, session ended, server); the edits are still on screen and retried
 * conflict - someone else saved a newer version; reload to continue (no silent overwrite)
 * locked   - another person holds the editing lock on this photo
 */
export type SaveState = "saved" | "dirty" | "saving" | "error" | "conflict" | "locked";

const DEBOUNCE_MS = 700;
const RETRY_MS = 5000;

export interface EditorOptions {
  /** False when the user may only read (submitted, approved, someone else's lock). */
  editable?: boolean;
}

/**
 * Holds the editable draft for one photo and autosaves it to the central database.
 *
 * Dirtiness is measured against the content last *sent* (not the server's
 * normalised copy) so that, e.g., a trailing space while typing does not
 * trigger an endless save loop. Saves are serialised and carry the expected
 * version for optimistic concurrency; the server also takes an editing lock.
 */
export function useAnnotationEditor(photoId: number, initial: Annotation | null, options: EditorOptions = {}) {
  const editable = options.editable ?? true;
  const [server, setServer] = useState<Annotation | null>(initial);
  const [draft, setDraftState] = useState<AnnotationFields | null>(initial ? pickFields(initial) : null);
  const [saveState, setSaveState] = useState<SaveState>("saved");
  const [error, setError] = useState<string | null>(null);
  const [lockedBy, setLockedBy] = useState<string | null>(null);
  const [savedAt, setSavedAt] = useState<Date | null>(null);

  const serverRef = useRef(initial);
  const draftRef = useRef<AnnotationFields | null>(draft);
  const sentRef = useRef<AnnotationFields | null>(draft);
  const inflight = useRef<Promise<unknown> | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const editableRef = useRef(editable);
  editableRef.current = editable;

  // Reset when a different photo (or a fresh copy from the server) is loaded.
  useEffect(() => {
    serverRef.current = initial;
    const d = initial ? pickFields(initial) : null;
    draftRef.current = d;
    sentRef.current = d;
    setServer(initial);
    setDraftState(d);
    setSaveState("saved");
    setError(null);
    setLockedBy(null);
  }, [initial]);

  const isDirty = () =>
    !!draftRef.current && !!sentRef.current && !sameContent(draftRef.current, sentRef.current);

  const applyServer = useCallback((a: Annotation) => {
    serverRef.current = a;
    setServer(a);
  }, []);

  const schedule = (ms: number, fn: () => void) => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(fn, ms);
  };

  const flush = useCallback(async (): Promise<boolean> => {
    if (timer.current) {
      clearTimeout(timer.current);
      timer.current = null;
    }
    while (inflight.current) await inflight.current;
    if (!isDirty() || !serverRef.current) return true;
    const payload = draftRef.current!;
    setSaveState("saving");
    const p = api
      .saveAnnotation(photoId, payload, serverRef.current.version)
      .then((a) => {
        sentRef.current = payload;
        applyServer(a);
        setError(null);
        setLockedBy(null);
        setSavedAt(new Date());
        setSaveState(isDirty() ? "dirty" : "saved");
        return true;
      })
      .catch((e: unknown) => {
        const err = e instanceof ApiError ? e : new ApiError(0, String(e), null);
        const detail = (err.detail ?? {}) as { locked_by?: string; read_only?: boolean; current_version?: number };
        if (err.status === 423) {
          setLockedBy(detail.locked_by ?? "Someone else");
          setSaveState("locked");
        } else if (err.status === 409 && detail.current_version !== undefined) {
          setSaveState("conflict");
        } else {
          setSaveState("error");
          // Network trouble or a server hiccup: try again on our own. (401 waits for the sign-in dialog.)
          if (err.status === 0 || err.status >= 500) schedule(RETRY_MS, () => void flush());
        }
        setError(err.status === 401 ? "Your session has ended. Sign in again to save." : err.message);
        return false;
      });
    inflight.current = p;
    const ok = await p;
    inflight.current = null;
    // If the user kept typing during the request, schedule the follow-up save.
    if (ok && isDirty()) schedule(DEBOUNCE_MS, () => void flush());
    return ok;
  }, [photoId, applyServer]);

  const setDraft = useCallback(
    (updater: (d: AnnotationFields) => AnnotationFields) => {
      const cur = draftRef.current;
      if (!cur || !editableRef.current) return;
      const next = updater(cur);
      draftRef.current = next;
      setDraftState(next);
      if (isDirty()) {
        setSaveState((s) => (s === "conflict" || s === "locked" ? s : "dirty"));
        schedule(DEBOUNCE_MS, () => void flush());
      }
    },
    [flush],
  );

  // After signing in again (session expired mid-work) the pending edits are saved straight away.
  useEffect(() => {
    const retry = () => {
      if (isDirty()) void flush();
    };
    window.addEventListener(REAUTHENTICATED_EVENT, retry);
    return () => window.removeEventListener(REAUTHENTICATED_EVENT, retry);
  }, [flush]);

  // Warn before closing the window with unsaved edits; flush on unmount.
  useEffect(() => {
    const onBefore = (e: BeforeUnloadEvent) => {
      if (isDirty()) {
        void flush();
        e.preventDefault();
      }
    };
    window.addEventListener("beforeunload", onBefore);
    return () => {
      window.removeEventListener("beforeunload", onBefore);
      if (timer.current) clearTimeout(timer.current);
      if (isDirty()) void flush();
    };
  }, [flush]);

  const currentVersion = useCallback(() => serverRef.current?.version ?? 0, []);

  /** Load an annotation the server changed (e.g. an accepted AI suggestion) as the new baseline. */
  const replaceAnnotation = useCallback((a: Annotation) => {
    if (timer.current) {
      clearTimeout(timer.current);
      timer.current = null;
    }
    const d = pickFields(a);
    serverRef.current = a;
    draftRef.current = d;
    sentRef.current = d;
    setServer(a);
    setDraftState(d);
    setSaveState("saved");
    setError(null);
  }, []);

  return {
    server,
    draft,
    setDraft,
    flush,
    saveState,
    error,
    lockedBy,
    savedAt,
    applyServer,
    currentVersion,
    replaceAnnotation,
    hasUnsaved: isDirty,
  };
}
