import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import {
  AlertTriangle,
  Bot,
  CheckCircle2,
  Cloud,
  Cpu,
  Info,
  KeyRound,
  Loader2,
  Pause,
  Play,
  RotateCcw,
  ShieldCheck,
  Square,
  XCircle,
} from "lucide-react";
import { ApiError, bulk } from "../api";
import { useAuth } from "../auth";
import type { BulkJob, BulkModel, BulkOverview, BulkPreview, BulkStatus } from "../bulkTypes";
import { Button, Card, Page } from "../components/Layout";
import { useToast } from "../components/Toast";
import { fmtDateTime, fmtDuration } from "../lib/format";

const inputCls =
  "rounded-md border border-ink-700 bg-ink-950 px-2.5 py-1.5 text-sm text-ink-100 outline-none focus:border-accent-500";

const STATUS_STYLE: Record<BulkStatus, string> = {
  running: "bg-sky-500/15 text-sky-200 ring-sky-500/40",
  paused: "bg-amber-500/15 text-amber-200 ring-amber-500/40",
  quota_wait: "bg-amber-500/15 text-amber-200 ring-amber-500/40",
  stopped: "bg-ink-800 text-ink-300 ring-ink-600",
  completed: "bg-accent-500/15 text-accent-300 ring-accent-500/40",
};

const ACTIVE: BulkStatus[] = ["running", "paused", "quota_wait"];

const errText = (e: unknown) => (e instanceof ApiError || e instanceof Error ? e.message : String(e));

export function AiTranscriptionPage() {
  const { user } = useAuth();
  const toast = useToast();
  const [data, setData] = useState<BulkOverview | null>(null);
  const [preview, setPreview] = useState<BulkPreview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [model, setModel] = useState<string>("");
  const [consent, setConsent] = useState(false);
  const [testRun, setTestRun] = useState(false);
  const [limit, setLimit] = useState(5);
  const [rpm, setRpm] = useState<string>("");
  const [rpd, setRpd] = useState<string>("");
  const [confirmStop, setConfirmStop] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const isAdmin = user?.role === "admin";

  const load = useCallback(async () => {
    try {
      const o = await bulk.overview();
      setData(o);
      setError(null);
      return o;
    } catch (e) {
      setError(errText(e));
      return null;
    }
  }, []);

  // Fast polling while a job is active, slow otherwise. Closing this page never affects the job.
  useEffect(() => {
    let alive = true;
    const tick = async () => {
      const o = await load();
      if (!alive) return;
      const active = o?.job && ACTIVE.includes(o.job.status);
      timer.current = setTimeout(tick, active ? 2000 : 10000);
    };
    void tick();
    return () => {
      alive = false;
      if (timer.current) clearTimeout(timer.current);
    };
  }, [load]);

  const job = data?.job ?? null;
  const active = !!job && ACTIVE.includes(job.status);

  useEffect(() => {
    if (!active) bulk.preview().then(setPreview).catch(() => {});
  }, [active, job?.id, job?.status]);

  useEffect(() => {
    if (data && !model) setModel(data.models.find((m) => m.available)?.id ?? data.models[0]?.id ?? "");
  }, [data, model]);

  const selected = data?.models.find((m) => m.id === model);
  const cloud = selected?.kind === "cloud";
  const canStart =
    !!selected && selected.available && !busy && (preview?.eligible ?? 0) > 0 && (!cloud || (isAdmin && consent));

  const run = async (fn: () => Promise<unknown>, ok?: string) => {
    setBusy(true);
    try {
      await fn();
      if (ok) toast("success", ok);
    } catch (e) {
      toast("error", errText(e));
    } finally {
      setBusy(false);
      await load();
    }
  };

  const start = () =>
    run(
      () =>
        bulk.start({
          model,
          confirm_external: cloud ? consent : false,
          limit: testRun ? limit : undefined,
          rpm: rpm ? Number(rpm) : undefined,
          rpd: rpd ? Number(rpd) : undefined,
        }),
      "Job started. It keeps running on the server even if you close this page.",
    );

  const control = (action: "pause" | "resume" | "stop" | "retry-failed", ok: string) =>
    run(async () => {
      if (!job) return;
      await bulk.control(job.id, action);
      setConfirmStop(false);
    }, ok);

  const cloudBlocked = !!job && job.kind === "cloud" && !isAdmin;

  return (
    <Page
      title="AI Transcription"
      subtitle="Draft the annotation fields of the whole library with AI, then check every photograph yourself."
    >
      {error && <Card className="mb-4 text-red-300">{error}</Card>}
      {!data && !error && <Loader2 className="size-5 animate-spin text-ink-400" />}

      <Card className="mb-4 flex gap-3 text-sm leading-relaxed text-ink-300">
        <ShieldCheck className="mt-0.5 size-5 shrink-0 text-accent-400" />
        <div>
          Results are saved as <b>drafts</b>: the annotation becomes <b>In progress</b>, never Verified, and is marked{" "}
          <b>AI draft</b> everywhere. Only photographs that are completely empty are drafted. Verified, human-edited,
          assigned and benchmark-protected photographs are skipped. The original AI answer and the model are stored
          separately. Open a photograph afterwards, correct the fields, and click <b>Verify &amp; next</b>.
        </div>
      </Card>

      {data && job && <JobCard job={job} onControl={control} busy={busy} blocked={cloudBlocked}
        confirmStop={confirmStop} setConfirmStop={setConfirmStop} />}

      {data && !active && (
        <Card className="mb-4">
          <h2 className="mb-3 text-sm font-medium text-ink-200">New job</h2>
          <div className="grid gap-3 md:grid-cols-3" role="radiogroup" aria-label="Model">
            {data.models.map((m) => (
              <ModelCard key={m.id} m={m} selected={m.id === model} onSelect={() => setModel(m.id)} />
            ))}
          </div>

          {preview && (
            <div className="mt-4 rounded-md bg-ink-950 p-3 text-sm ring-1 ring-ink-800">
              <div className="text-ink-200">
                <b className="text-accent-300">{preview.eligible}</b> of {preview.photos} photographs can be drafted now.
              </div>
              {Object.keys(preview.skipped).length > 0 && (
                <ul className="mt-1.5 grid gap-x-6 gap-y-0.5 text-xs text-ink-400 md:grid-cols-2">
                  {Object.entries(preview.skipped).map(([k, v]) => (
                    <li key={k} className="flex justify-between gap-2">
                      <span>{v.label}</span>
                      <span className="font-mono text-ink-300">{v.count}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}

          <div className="mt-3 flex flex-wrap items-end gap-4 text-sm">
            <label className="flex items-center gap-2 text-ink-300">
              <input type="checkbox" checked={testRun} onChange={(e) => setTestRun(e.target.checked)} />
              Small test run: only the first
              <input type="number" min={1} max={500} value={limit} disabled={!testRun}
                onChange={(e) => setLimit(Math.max(1, Number(e.target.value) || 1))}
                className={`${inputCls} w-20 disabled:opacity-40`} aria-label="Number of photographs for the test run" />
              photographs
            </label>
            {cloud && (
              <details className="text-xs text-ink-400">
                <summary className="cursor-pointer text-ink-300">Rate limits (advanced)</summary>
                <div className="mt-2 flex gap-3">
                  <label className="flex flex-col gap-1">
                    requests / minute
                    <input value={rpm} onChange={(e) => setRpm(e.target.value.replace(/\D/g, ""))}
                      placeholder={String(selected?.rpm ?? "")} className={`${inputCls} w-28`} />
                  </label>
                  <label className="flex flex-col gap-1">
                    requests / day
                    <input value={rpd} onChange={(e) => setRpd(e.target.value.replace(/\D/g, ""))}
                      placeholder={String(selected?.rpd ?? "")} className={`${inputCls} w-28`} />
                  </label>
                </div>
                <p className="mt-1 max-w-md">Defaults are the free-tier limits of your Google AI Studio project.</p>
              </details>
            )}
          </div>

          {cloud && (
            <label className="mt-4 flex items-start gap-2 rounded-md bg-amber-500/10 p-3 text-sm text-amber-100 ring-1 ring-amber-500/30">
              <input type="checkbox" className="mt-1" checked={consent} disabled={!isAdmin}
                onChange={(e) => setConsent(e.target.checked)} />
              <span>
                <b>External service.</b> I authorise sending the photographs (pixels only: no file names, reference data
                or existing annotations) to Google&apos;s Gemini API. Under Google&apos;s terms for unpaid use, submitted
                content may be used to improve Google products and may be reviewed by people; check that this is
                acceptable for these photographs. {!isAdmin && <b>Only an administrator can authorise this.</b>}
              </span>
            </label>
          )}

          <div className="mt-4 flex items-center gap-3">
            <Button variant="primary" disabled={!canStart} onClick={start}>
              {busy ? <Loader2 className="size-4 animate-spin" /> : <Play className="size-4" />}
              Start {testRun ? `test run (${limit})` : "transcription"}
            </Button>
            {selected && !selected.available && (
              <span className="flex items-center gap-1.5 text-xs text-amber-300">
                <AlertTriangle className="size-3.5" /> {selected.unavailable_reason}
              </span>
            )}
            {preview && preview.eligible === 0 && (
              <span className="text-xs text-ink-500">Nothing to do: every photograph is already drafted, edited or protected.</span>
            )}
          </div>
        </Card>
      )}

      {data && <KeyCard data={data} isAdmin={isAdmin} reload={load} />}

      {data && data.history.length > 0 && (
        <Card className="mt-4">
          <h2 className="mb-2 text-sm font-medium text-ink-200">Earlier jobs</h2>
          <ul className="space-y-1 text-xs text-ink-400">
            {data.history.map((h) => (
              <li key={h.id} className="flex gap-3">
                <span className="font-mono text-ink-500">#{h.id}</span>
                <span className="text-ink-200">{h.model}</span>
                <span>{h.status}</span>
                <span>{fmtDateTime(h.created_at)} · {h.created_by}</span>
              </li>
            ))}
          </ul>
        </Card>
      )}
    </Page>
  );
}

function ModelCard({ m, selected, onSelect }: { m: BulkModel; selected: boolean; onSelect: () => void }) {
  const Icon = m.kind === "cloud" ? Cloud : Cpu;
  return (
    <button
      type="button"
      role="radio"
      aria-checked={selected}
      onClick={onSelect}
      className={`rounded-lg border p-3 text-left transition ${
        selected ? "border-accent-500 bg-accent-500/10" : "border-ink-800 bg-ink-900 hover:border-ink-600"
      } ${m.available ? "" : "opacity-60"}`}
    >
      <div className="flex items-center gap-2 text-sm font-medium text-ink-100">
        <Icon className="size-4 text-ink-400" /> {m.label}
      </div>
      <div className="mt-1 text-[11px] text-ink-500">
        {m.kind === "cloud" ? "Cloud · Google Gemini API · free tier" : "On this computer · slow (about 2 min per photo)"}
      </div>
      {m.kind === "cloud" && (
        <div className="mt-2 text-xs text-ink-400">
          {m.rpm}/min · {m.rpd}/day · used today <b className="text-ink-200">{m.requests_today}</b>
        </div>
      )}
      {!m.available && <div className="mt-1 text-[11px] text-amber-300">{m.unavailable_reason}</div>}
    </button>
  );
}

function Tile({ label, value, tone = "text-ink-100", hint }: { label: string; value: ReactNode; tone?: string; hint?: string }) {
  return (
    <div className="rounded-lg bg-ink-950 px-3 py-2 ring-1 ring-ink-800" title={hint}>
      <div className="text-[11px] text-ink-500">{label}</div>
      <div className={`text-lg font-semibold ${tone}`}>{value}</div>
    </div>
  );
}

function JobCard({
  job, onControl, busy, blocked, confirmStop, setConfirmStop,
}: {
  job: BulkJob;
  onControl: (a: "pause" | "resume" | "stop" | "retry-failed", ok: string) => void;
  busy: boolean;
  blocked: boolean;
  confirmStop: boolean;
  setConfirmStop: (v: boolean) => void;
}) {
  const c = job.counts;
  const pct = (n: number) => (c.total ? (n / c.total) * 100 : 0);
  const active = ACTIVE.includes(job.status);
  const u = job.usage;
  return (
    <Card className="mb-4" data-testid="bulk-job">
      <div className="mb-3 flex flex-wrap items-center gap-3">
        <Bot className="size-5 text-accent-400" />
        <h2 className="text-sm font-medium text-ink-100">
          Job #{job.id} · {job.model_label}
        </h2>
        <span className={`rounded-full px-2 py-0.5 text-xs ring-1 ${STATUS_STYLE[job.status]}`} data-testid="bulk-status">
          {job.status === "running" && <Loader2 className="mr-1 inline size-3 animate-spin" />}
          {job.status_label}
        </span>
        <span className="text-xs text-ink-500">started by {job.created_by}</span>
        <div className="ml-auto flex flex-wrap gap-2">
          {job.status === "running" && (
            <Button variant="secondary" disabled={busy || blocked} onClick={() => onControl("pause", "Pausing after the current photograph.")}>
              <Pause className="size-4" /> Pause
            </Button>
          )}
          {(job.status === "paused" || job.status === "quota_wait") && (
            <Button variant="primary" disabled={busy || blocked} onClick={() => onControl("resume", "Resumed.")}>
              <Play className="size-4" /> Resume
            </Button>
          )}
          {active &&
            (confirmStop ? (
              <>
                <Button variant="danger" disabled={busy || blocked} onClick={() => onControl("stop", "Stopped.")}>
                  Confirm stop
                </Button>
                <Button variant="ghost" onClick={() => setConfirmStop(false)}>Cancel</Button>
              </>
            ) : (
              <Button variant="secondary" disabled={busy || blocked} onClick={() => setConfirmStop(true)}>
                <Square className="size-4" /> Stop
              </Button>
            ))}
          <Button variant="secondary" disabled={busy || blocked || c.failed === 0 || job.status === "stopped"}
            onClick={() => onControl("retry-failed", "Failed photographs were queued again.")}>
            <RotateCcw className="size-4" /> Retry failed{c.failed ? ` (${c.failed})` : ""}
          </Button>
        </div>
      </div>
      {blocked && <p className="mb-2 text-xs text-amber-300">Only an administrator can control jobs that use an external service.</p>}

      {job.pause_reason && job.status !== "running" && (
        <div className="mb-3 flex gap-2 rounded-md bg-amber-500/10 p-2.5 text-sm text-amber-100 ring-1 ring-amber-500/30" role="status">
          <Info className="mt-0.5 size-4 shrink-0" />
          <div>
            {job.pause_reason}
            {job.status === "quota_wait" && job.resume_at && (
              <> Resumes automatically after {fmtDateTime(job.resume_at)}; you can also press Resume to try earlier.</>
            )}
            {job.last_error && <div className="mt-1 text-xs text-amber-200/80">{job.last_error}</div>}
          </div>
        </div>
      )}

      <div className="flex h-3 overflow-hidden rounded-full bg-ink-800" role="img"
        aria-label={`${c.done} done, ${c.failed} failed, ${c.skipped} skipped, ${c.pending + c.running} remaining`}>
        <div className="bg-accent-500" style={{ width: `${pct(c.done)}%` }} />
        <div className="bg-red-500" style={{ width: `${pct(c.failed)}%` }} />
        <div className="bg-ink-600" style={{ width: `${pct(c.skipped)}%` }} />
      </div>
      <div className="mt-1 text-xs text-ink-500">
        {c.done + c.failed + c.skipped} of {c.total} photographs handled
        {job.current_photo_id != null && <> · working on photo #{job.current_photo_id}</>}
      </div>

      <div className="mt-3 grid grid-cols-2 gap-3 md:grid-cols-4 lg:grid-cols-6">
        <Tile label="Successful" value={c.done} tone="text-accent-300" />
        <Tile label="Failed" value={c.failed} tone={c.failed ? "text-red-300" : "text-ink-100"} />
        <Tile label="Skipped" value={c.skipped} hint="Changed, assigned or protected after the job started" />
        <Tile label="Remaining" value={c.pending + c.running} />
        <Tile label="Elapsed" value={fmtDuration(job.elapsed_seconds)} hint="Time the job was actually running" />
        <Tile
          label="Estimated remaining"
          value={active ? (job.eta_seconds != null ? fmtDuration(job.eta_seconds) : "—") : "—"}
          hint="Based on the average time per photograph so far"
        />
      </div>
      {active && job.extra_days ? (
        <p className="mt-2 text-xs text-amber-300">
          The daily quota cannot cover everything: about {job.extra_days} more day{job.extra_days === 1 ? "" : "s"} after
          today. The job pauses at the limit and resumes by itself after the reset.
        </p>
      ) : null}

      {job.kind === "cloud" && (
        <div className="mt-3 rounded-md bg-ink-950 p-3 text-xs text-ink-400 ring-1 ring-ink-800" data-testid="bulk-usage">
          <div className="mb-1 font-medium text-ink-300">API usage</div>
          <div className="grid gap-x-6 gap-y-0.5 md:grid-cols-2 lg:grid-cols-3">
            <span>Today: <b className="text-ink-200">{u.requests_today}</b> / {u.rpd} requests ({u.quota_left_today} left)</span>
            <span>Last minute: <b className="text-ink-200">{u.requests_last_minute}</b> / {u.rpm}</span>
            <span>This job: <b className="text-ink-200">{u.job_requests}</b> requests</span>
            <span>Input tokens: <b className="text-ink-200">{u.prompt_tokens.toLocaleString()}</b></span>
            <span>Output tokens: <b className="text-ink-200">{u.output_tokens.toLocaleString()}</b></span>
            <span>Daily quota resets: {u.resets_at ? fmtDateTime(u.resets_at) : "—"} (midnight Pacific time)</span>
          </div>
        </div>
      )}

      {job.status === "completed" && (
        <div className="mt-3 flex items-center gap-2 text-sm text-accent-200">
          <CheckCircle2 className="size-4" /> Finished.{" "}
          <Link to="/library?ai=draft" className="font-medium underline-offset-2 hover:underline">
            Review the AI drafts in the library →
          </Link>
        </div>
      )}
      {job.status !== "completed" && c.done > 0 && (
        <div className="mt-3 text-xs">
          <Link to="/library?ai=draft" className="text-sky-300 hover:underline">Open the AI drafts written so far →</Link>
        </div>
      )}

      {Object.keys(job.skipped).length > 0 && (
        <p className="mt-2 text-xs text-ink-500">
          Skipped: {Object.values(job.skipped).map((s) => `${s.label} (${s.count})`).join(" · ")}
        </p>
      )}

      {job.failed.length > 0 && (
        <details className="mt-3 rounded-md ring-1 ring-red-900/60" open={job.failed.length <= 5}>
          <summary className="cursor-pointer px-3 py-1.5 text-sm text-red-300">
            <XCircle className="mr-1 inline size-4" /> {job.failed.length} failed
          </summary>
          <ul className="max-h-60 space-y-1 overflow-y-auto px-3 pb-2 text-xs text-ink-400">
            {job.failed.map((f) => (
              <li key={f.photo_id}>
                <Link to={`/annotate/${f.photo_id}`} className="font-mono text-sky-300 hover:underline">#{f.photo_id}</Link>{" "}
                <span className="text-red-300">{f.error_kind}</span> · {f.error}
              </li>
            ))}
          </ul>
        </details>
      )}

      {job.recent.length > 0 && (
        <details className="mt-3 text-xs text-ink-400">
          <summary className="cursor-pointer text-ink-300">Recent photographs</summary>
          <ul className="mt-1 space-y-0.5">
            {job.recent.map((r) => (
              <li key={`${r.photo_id}-${r.finished_at}`}>
                <Link to={`/annotate/${r.photo_id}`} className="font-mono text-sky-300 hover:underline">#{r.photo_id}</Link>{" "}
                {r.status}{r.reason ? ` (${r.reason})` : ""}{r.error ? ` · ${r.error}` : ""}
              </li>
            ))}
          </ul>
        </details>
      )}
    </Card>
  );
}

function KeyCard({ data, isAdmin, reload }: { data: BulkOverview; isAdmin: boolean; reload: () => Promise<unknown> }) {
  const toast = useToast();
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const [models, setModels] = useState<Record<string, boolean> | null>(null);
  const k = data.gemini_key;

  const act = async (fn: () => Promise<unknown>, ok: string) => {
    setBusy(true);
    try {
      await fn();
      toast("success", ok);
      setValue("");
      await reload();
    } catch (e) {
      toast("error", errText(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card className="mt-4">
      <h2 className="mb-2 flex items-center gap-2 text-sm font-medium text-ink-200">
        <KeyRound className="size-4 text-accent-400" /> Gemini API key
      </h2>
      <p className="text-sm text-ink-300">
        {k.configured ? (
          <>
            <CheckCircle2 className="mr-1 inline size-4 text-accent-400" /> A key is configured
            {k.source && <span className="text-ink-500"> ({k.source})</span>}. It is only ever used by the server and is
            never shown or logged.
          </>
        ) : (
          <>
            <AlertTriangle className="mr-1 inline size-4 text-amber-400" /> No key configured. Put{" "}
            <code>GEMINI_API_KEY=…</code> in a local <code>.env</code> file (for example <code>C:\TombstoneAI-Studio\.env</code>)
            and reload, or paste it below.
          </>
        )}
      </p>
      {isAdmin ? (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <input type="password" autoComplete="off" value={value} onChange={(e) => setValue(e.target.value)}
            placeholder={k.configured ? "Replace the key (write-only)" : "Paste the key (write-only)"}
            aria-label="Gemini API key" className={`${inputCls} w-80`} />
          <Button variant="secondary" disabled={busy || value.trim().length < 20}
            onClick={() => act(() => bulk.setKey(value.trim()), "Key saved on the server.")}>Save key</Button>
          <Button variant="ghost" disabled={busy || !k.configured}
            title="Removes only a key saved through this page, not environment variables or .env files"
            onClick={() => act(() => bulk.removeKey(), "Saved key removed.")}>Remove saved key</Button>
          <Button variant="ghost" disabled={busy || !k.configured}
            onClick={async () => {
              try {
                setModels((await bulk.checkModels()).models);
              } catch (e) {
                toast("error", errText(e));
              }
            }}>
            Check model IDs
          </Button>
          {models && (
            <span className="text-xs text-ink-400">
              {Object.entries(models).map(([id, ok]) => (
                <span key={id} className={`mr-3 ${ok ? "text-accent-300" : "text-red-300"}`}>{id}: {ok ? "available" : "not listed"}</span>
              ))}
            </span>
          )}
        </div>
      ) : (
        <p className="mt-2 text-xs text-ink-500">Only an administrator can manage the key or start cloud jobs.</p>
      )}
      <p className="mt-3 text-xs text-ink-500">
        Free tier only: no billing is enabled by this application. {data.pacific_note}
      </p>
    </Card>
  );
}
