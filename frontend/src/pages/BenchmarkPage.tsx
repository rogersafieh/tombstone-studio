import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import {
  AlertTriangle,
  CheckCircle2,
  FileArchive,
  Loader2,
  Lock,
  Play,
  Plus,
  ScanSearch,
  ShieldCheck,
  Sparkles,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { api, bench, benchProblems, imageUrl } from "../api";
import type {
  Benchmark,
  BenchmarkItem,
  BenchmarkListEntry,
  BenchmarkRun,
  BenchmarkScore,
  GraveLink,
  ReferenceStatus,
  ScoreSummary,
  Stratum,
} from "../benchmarkTypes";
import type { Provider } from "../types";
import { Button, Card, Page } from "../components/Layout";
import { useToast } from "../components/Toast";
import { PhotoLightbox } from "../components/PhotoLightbox";

const STRATA: Stratum[] = ["clear_arabic", "weathered_arabic", "calligraphy", "hebrew", "mixed", "unassigned"];
const INPUT = "rounded-md border border-ink-700 bg-ink-850 px-2 py-1 text-sm text-ink-100";

const pct = (v: number | null | undefined) => (v == null ? "–" : `${(v * 100).toFixed(1)}%`);
const num = (v: number | null | undefined, digits = 1) => (v == null ? "–" : v.toFixed(digits));

function parseIds(text: string): number[] {
  return [...new Set(text.split(/[\s,;]+/).filter(Boolean).map(Number).filter((n) => Number.isInteger(n) && n > 0))];
}

export function BenchmarkPage() {
  const toast = useToast();
  const [list, setList] = useState<BenchmarkListEntry[]>([]);
  const [current, setCurrent] = useState<Benchmark | null>(null);
  const [problems, setProblems] = useState<string[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [newName, setNewName] = useState("");

  const loadList = useCallback(async () => {
    const l = await bench.list();
    setList(l);
    return l;
  }, []);

  const open = useCallback(async (id: number) => {
    setCurrent(await bench.get(id));
    setProblems([]);
  }, []);

  useEffect(() => {
    loadList()
      .then((l) => (l.length ? open(l[l.length - 1].id) : undefined))
      .catch((e) => toast("error", e.message));
  }, [loadList, open]);

  /** Run an action, show its problems, and refresh the benchmark it returns. */
  const act = async <T,>(label: string, fn: () => Promise<T>, after?: (r: T) => void) => {
    setBusy(label);
    setProblems([]);
    try {
      const r = await fn();
      const obj = r as unknown as (Partial<Benchmark> & { benchmark?: Benchmark }) | undefined;
      const b = obj?.benchmark ?? (obj?.items && obj.status ? (obj as Benchmark) : null);
      if (b) setCurrent(b);
      after?.(r);
      void loadList();
    } catch (e) {
      const p = benchProblems(e);
      setProblems(p);
      toast("error", e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  };

  const create = () =>
    act("create", () => bench.create({ name: newName.trim() }), () => {
      setNewName("");
      toast("success", "Draft benchmark created. Photos 60, 122 and 281 are excluded by default.");
    });

  return (
    <Page
      title="Benchmark"
      subtitle="Frozen evaluation sets with independent human transcriptions. Benchmark references and model predictions are stored separately from training annotations."
    >
      <Card className="mb-4">
        <div className="flex flex-wrap items-center gap-3 text-sm">
          <span className="text-ink-400">Benchmark:</span>
          <select
            aria-label="Benchmark"
            value={current?.id ?? ""}
            onChange={(e) => e.target.value && void open(Number(e.target.value))}
            className={INPUT}
          >
            {!list.length && <option value="">None yet</option>}
            {list.map((b) => (
              <option key={b.id} value={b.id}>
                {b.name} · {b.status} · {b.items}/{b.target_size}
              </option>
            ))}
          </select>
          <span className="mx-2 h-5 w-px bg-ink-700" />
          <input
            aria-label="New benchmark name"
            placeholder="New benchmark name"
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            className={INPUT}
          />
          <Button onClick={create} disabled={!newName.trim() || !!busy}>
            <Plus className="size-4" /> New draft
          </Button>
        </div>
      </Card>

      {problems.length > 0 && (
        <Card className="mb-4 border-amber-800 bg-amber-950/30">
          <div className="mb-1 flex items-center gap-2 text-sm font-medium text-amber-200">
            <AlertTriangle className="size-4" /> Not done
          </div>
          <ul className="list-disc pl-6 text-sm text-amber-100">
            {problems.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
        </Card>
      )}

      {current &&
        (current.status === "draft" ? (
          <DraftView b={current} busy={busy} act={act} onDeleted={async () => {
            setCurrent(null);
            const l = await loadList();
            if (l.length) await open(l[l.length - 1].id);
          }} />
        ) : (
          <FrozenView b={current} busy={busy} act={act} />
        ))}
    </Page>
  );
}

type Act = <T>(label: string, fn: () => Promise<T>, after?: (r: T) => void) => Promise<void>;

// ------------------------------------------------------------------------------------- draft
function DraftView({ b, busy, act, onDeleted }: { b: Benchmark; busy: string | null; act: Act; onDeleted: () => void }) {
  const toast = useToast();
  const [ids, setIds] = useState("");
  const [stratum, setStratum] = useState<Stratum>("unassigned");
  const [excl, setExcl] = useState(b.excluded_photo_ids.join(", "));
  const [confirmDelete, setConfirmDelete] = useState(false);
  useEffect(() => setExcl(b.excluded_photo_ids.join(", ")), [b.id, b.excluded_photo_ids.join(",")]);

  const add = () =>
    act("add", () => bench.addItems(b.id, parseIds(ids), stratum), (r) => {
      setIds("");
      if (r.problems.length) toast("error", `Added ${r.added.length}; ${r.problems.length} refused (see list).`);
      else toast("success", `Added ${r.added.length} photo(s).`);
    });

  const ready = b.problems.length === 0;
  return (
    <>
      <Card className="mb-4">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <div className="text-lg font-semibold text-ink-100">
              {b.name} <span className="ml-2 rounded bg-ink-800 px-2 py-0.5 text-xs text-ink-300">draft</span>
            </div>
            <div className="mt-1 text-sm text-ink-400">
              {b.items.length} of {b.target_size} photos · seed {b.seed} · {b.multiple_calendars_count} with multiple
              calendars (min {b.min_multiple_calendars})
            </div>
          </div>
          <div className="flex flex-wrap gap-2">
            <Button onClick={() => act("suggest", () => bench.suggest(b.id))} disabled={!!busy || b.items.length >= b.target_size}
              title="Fill the remaining places with photos spread across cemeteries (strata must still be set by hand)">
              {busy === "suggest" ? <Loader2 className="size-4 animate-spin" /> : <Sparkles className="size-4" />} Suggest
            </Button>
            <Button onClick={() => act("scan", () => bench.scanGraves(b.id), (r) =>
              toast("success", `Compared ${r.compared_pairs} photo pairs for same-grave matches.`))} disabled={!!busy || !b.items.length}>
              {busy === "scan" ? <Loader2 className="size-4 animate-spin" /> : <ScanSearch className="size-4" />} Check same graves
            </Button>
            <Button variant="primary" disabled={!!busy || !ready}
              onClick={() => act("freeze", () => bench.freeze(b.id), () => toast("success", "Benchmark frozen."))}
              title={ready ? "Freeze: the selection, strata and codes can never change afterwards" : "Resolve the problems first"}>
              {busy === "freeze" ? <Loader2 className="size-4 animate-spin" /> : <Lock className="size-4" />} Freeze
            </Button>
            {confirmDelete ? (
              <Button variant="danger" onClick={() => act("delete", () => bench.remove(b.id), onDeleted)}>
                Really delete draft?
              </Button>
            ) : (
              <Button variant="ghost" onClick={() => setConfirmDelete(true)} title="Delete this draft (photos are not affected)">
                <Trash2 className="size-4" />
              </Button>
            )}
          </div>
        </div>

        <div className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-6">
          {STRATA.map((s) => {
            const n = b.stratum_counts[s] ?? 0;
            const quota = b.quotas[s];
            const ok = s === "unassigned" ? n === 0 : n >= b.min_per_stratum;
            return (
              <div key={s} className={`rounded-lg border px-3 py-2 ${ok ? "border-ink-800" : "border-amber-800"}`}>
                <div className="text-xs text-ink-400">{b.strata[s]}</div>
                <div className="text-lg font-semibold text-ink-100">
                  {n}
                  {quota != null && <span className="text-sm font-normal text-ink-500"> / {quota}</span>}
                </div>
              </div>
            );
          })}
        </div>

        {b.problems.length > 0 && (
          <ul className="mt-3 list-disc pl-6 text-sm text-amber-200">
            {b.problems.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
        )}

        <div className="mt-4 flex flex-wrap items-center gap-2 text-sm">
          <span className="text-ink-400">Add photo ids:</span>
          <input aria-label="Photo ids to add" value={ids} onChange={(e) => setIds(e.target.value)}
            placeholder="e.g. 39, 109, 209" className={`${INPUT} w-56`} />
          <select aria-label="Stratum for added photos" value={stratum} onChange={(e) => setStratum(e.target.value as Stratum)} className={INPUT}>
            {STRATA.map((s) => (
              <option key={s} value={s}>{b.strata[s]}</option>
            ))}
          </select>
          <Button onClick={add} disabled={!!busy || !parseIds(ids).length}>
            <Plus className="size-4" /> Add
          </Button>
          <span className="mx-2 h-5 w-px bg-ink-700" />
          <span className="text-ink-400">Excluded:</span>
          <input aria-label="Excluded photo ids" value={excl} onChange={(e) => setExcl(e.target.value)} className={`${INPUT} w-40`} />
          <Button variant="ghost" disabled={!!busy || excl === b.excluded_photo_ids.join(", ")}
            onClick={() => act("excl", () => bench.setExclusions(b.id, parseIds(excl)))}>
            Save
          </Button>
        </div>
        <p className="mt-2 text-xs text-ink-500">
          Excluded photos (and every photo of the same grave) can never be selected. Photos of graves already held out
          by another frozen benchmark are refused too.
        </p>
      </Card>

      <div className="space-y-2">
        {b.items.map((it) => (
          <DraftItem key={it.photo_id} b={b} it={it} busy={busy} act={act} />
        ))}
        {!b.items.length && <Card className="text-sm text-ink-400">No photos yet. Add photo ids or use Suggest.</Card>}
      </div>
    </>
  );
}

function DraftItem({ b, it, busy, act }: { b: Benchmark; it: BenchmarkItem; busy: string | null; act: Act }) {
  const [note, setNote] = useState(it.note);
  useEffect(() => setNote(it.note), [it.note]);
  const open = it.grave_links.filter((l) => l.status !== "different");
  const [viewing, setViewing] = useState(false);
  return (
    <Card className="p-3">
      {viewing && <PhotoLightbox photos={[{ id: it.photo_id, caption: it.cemetery ?? undefined }]} onClose={() => setViewing(false)} />}
      <div className="flex gap-3">
        <button type="button" onClick={() => setViewing(true)} title={`View photo #${it.photo_id} full screen`}
          aria-label={`View photo ${it.photo_id} full screen`} className="shrink-0 cursor-zoom-in rounded">
          <img src={imageUrl(it.photo_id, "thumb")} alt="" className="size-20 rounded object-cover" loading="lazy" />
        </button>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <span className="font-medium text-ink-100">#{it.photo_id}</span>
            <Link to={`/annotate/${it.photo_id}`} className="text-xs text-accent-400 hover:underline">Open in Annotate</Link>
            <span className="truncate text-ink-400">{it.cemetery ?? "no cemetery"}</span>
            <span className="text-xs text-ink-500">{it.format} {it.width}×{it.height}</span>
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-3 text-sm">
            <select aria-label={`Stratum of photo ${it.photo_id}`} value={it.stratum} disabled={!!busy}
              onChange={(e) => act("item", () => bench.updateItem(b.id, it.photo_id, { stratum: e.target.value as Stratum }))}
              className={`${INPUT} ${it.stratum === "unassigned" ? "border-amber-700" : ""}`}>
              {STRATA.map((s) => (
                <option key={s} value={s}>{b.strata[s]}</option>
              ))}
            </select>
            <label className="flex items-center gap-1.5 text-ink-300">
              <input type="checkbox" checked={it.multiple_calendars} disabled={!!busy}
                onChange={(e) => act("item", () => bench.updateItem(b.id, it.photo_id, { multiple_calendars: e.target.checked }))} />
              multiple calendars
            </label>
            <input aria-label={`Note for photo ${it.photo_id}`} value={note} placeholder="note" onChange={(e) => setNote(e.target.value)}
              onBlur={() => note !== it.note && act("item", () => bench.updateItem(b.id, it.photo_id, { note }))}
              className={`${INPUT} min-w-40 flex-1`} />
            <Button variant="ghost" title="Remove from benchmark" disabled={!!busy}
              onClick={() => act("item", () => bench.removeItem(b.id, it.photo_id))}>
              <X className="size-4" />
            </Button>
          </div>
        </div>
      </div>
      {open.length > 0 && (
        <div className="mt-3 space-y-2 border-t border-ink-800 pt-3">
          {open.map((l) => (
            <GraveLinkRow key={`${l.photo_a}-${l.photo_b}`} it={it} link={l} busy={busy}
              decide={(status) => act("grave", async () => {
                await bench.decideGrave(l.photo_a, l.photo_b, status);
                return bench.get(b.id);
              })} />
          ))}
        </div>
      )}
    </Card>
  );
}

function GraveLinkRow({ it, link, busy, decide }: {
  it: BenchmarkItem; link: GraveLink; busy: string | null; decide: (s: "same" | "different") => void;
}) {
  const auto = link.status === "same" && !link.decided_by;
  const [comparing, setComparing] = useState(false);
  const sameDisabled = !!busy || (link.status === "same" && !auto);
  return (
    <div className="flex flex-wrap items-center gap-3 text-sm">
      {comparing && (
        <PhotoLightbox
          title={`Same grave? Photo #${it.photo_id} vs #${link.other}`}
          photos={[{ id: it.photo_id }, { id: link.other }]}
          onClose={() => setComparing(false)}
          footer={
            <>
              <span className="text-xs text-ink-400">
                {link.method}{link.score != null ? `, score ${link.score}` : ""} ·{" "}
                {link.status === "same" ? (auto ? "linked automatically" : `confirmed by ${link.decided_by}`) : "undecided (counts as the same grave)"}
              </span>
              <Button variant="primary" disabled={sameDisabled} onClick={() => { decide("same"); setComparing(false); }}>Same grave</Button>
              <Button disabled={!!busy} onClick={() => { decide("different"); setComparing(false); }}>Different graves</Button>
              <Button variant="ghost" onClick={() => setComparing(false)}>Close</Button>
            </>
          }
        />
      )}
      <button type="button" onClick={() => setComparing(true)} title="Compare these photos full screen"
        aria-label={`Compare photos ${it.photo_id} and ${link.other} full screen`}
        className="flex cursor-zoom-in items-center gap-3 rounded">
        <img src={imageUrl(it.photo_id, "thumb")} alt="" className="h-24 rounded object-contain" />
        <img src={imageUrl(link.other, "thumb")} alt="" className="h-24 rounded object-contain" />
      </button>
      <div className="text-ink-300">
        <div>
          Photo #{link.other} may show <b>the same grave</b>{" "}
          <span className="text-ink-500">({link.method}{link.score != null ? `, score ${link.score}` : ""})</span>
        </div>
        <div className="text-xs text-ink-500">
          {link.status === "same" ? (auto ? "Linked automatically (near-identical)." : `Confirmed by ${link.decided_by}.`)
            : "Undecided: counted as the same grave until you decide."}
        </div>
      </div>
      <div className="ml-auto flex gap-2">
        <Button disabled={!!busy || (link.status === "same" && !auto)} onClick={() => decide("same")}>Same grave</Button>
        <Button disabled={!!busy} onClick={() => decide("different")}>Different graves</Button>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------------------------ frozen
function FrozenView({ b, busy, act }: { b: Benchmark; busy: string | null; act: Act }) {
  const toast = useToast();
  const [refs, setRefs] = useState<ReferenceStatus | null>(null);
  const [runs, setRuns] = useState<BenchmarkRun[]>([]);
  const [providers, setProviders] = useState<Provider[]>([]);
  const [provider, setProvider] = useState("");
  const [annotator, setAnnotator] = useState("");
  const [originals, setOriginals] = useState(false);
  const [viewId, setViewId] = useState<number | null>(null);

  const reload = useCallback(async () => {
    const [r, rs] = await Promise.all([bench.references(b.id), bench.runs(b.id)]);
    setRefs(r);
    setRuns(rs);
  }, [b.id]);

  useEffect(() => {
    void reload();
    api.providers().then((p) => {
      const local = p.filter((x) => x.local);
      setProviders(local);
      setProvider((cur) => cur || local.find((x) => x.available)?.name || local[0]?.name || "");
    }).catch(() => {});
  }, [reload, b.items]);

  const running = runs.some((r) => r.status === "running");
  useEffect(() => {
    if (!running) return;
    const t = setInterval(() => void reload(), 3000);
    return () => clearInterval(t);
  }, [running, reload]);

  const onFile = async (f: File | undefined) => {
    if (!f) return;
    const text = await f.text();
    await act("import", () => bench.importReferences(b.id, f.name, text, annotator.trim() || undefined), (r) => {
      toast("success", `Imported ${r.imported} verified reference(s) for “${r.annotator}”` +
        (r.skipped_unverified.length ? `; ${r.skipped_unverified.length} not marked verified were skipped.` : "."));
      void reload();
    });
  };

  const complete = (refs?.complete_for.length ?? 0) > 0;
  const chosen = providers.find((p) => p.name === provider);
  return (
    <>
      <Card className="mb-4">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <div className="flex items-center gap-2 text-lg font-semibold text-ink-100">
              {b.name}
              <span className="flex items-center gap-1 rounded bg-emerald-900/40 px-2 py-0.5 text-xs text-emerald-200">
                <Lock className="size-3" /> frozen {b.frozen_at?.slice(0, 10)}
              </span>
            </div>
            <div className="mt-1 break-all font-mono text-xs text-ink-500">manifest sha256 {b.manifest_sha256}</div>
          </div>
          <Button disabled={!!busy} onClick={() => act("verify", () => bench.verify(b.id), (r) =>
            r.manifest_ok && r.originals_ok
              ? toast("success", "Manifest and all originals verified unchanged.")
              : toast("error", `Verification FAILED: manifest ${r.manifest_ok ? "ok" : "changed"}, originals ${r.originals_ok ? "ok" : "changed"}.`))}>
            {busy === "verify" ? <Loader2 className="size-4 animate-spin" /> : <ShieldCheck className="size-4" />} Verify integrity
          </Button>
        </div>
        <div className="mt-4 grid grid-cols-4 gap-2 sm:grid-cols-10">
          {b.items.map((it) => (
            <div key={it.photo_id} className="text-center text-xs text-ink-400" title={`${b.strata[it.stratum]} · #${it.photo_id}`}>
              <button type="button" className="block w-full cursor-zoom-in" onClick={() => setViewId(it.photo_id)}
                aria-label={`View photo ${it.photo_id} full screen`}>
                <img src={imageUrl(it.photo_id, "thumb")} alt="" className="aspect-square w-full rounded object-cover" loading="lazy" />
              </button>
              <Link to={`/annotate/${it.photo_id}`} className="mt-1 block font-mono text-ink-200 hover:underline" title="Open in Annotate">{it.code}</Link>
              <div className="truncate">{b.strata[it.stratum]}{it.multiple_calendars ? " · cal" : ""}</div>
              <div className={it.references.length ? "text-emerald-300" : "text-amber-300"}>
                {it.references.length ? `${it.references.length} ref` : "no ref"}
              </div>
            </div>
          ))}
        </div>
        {viewId != null && (
          <PhotoLightbox photos={[{ id: viewId, caption: b.items.find((x) => x.photo_id === viewId)?.code ?? undefined }]}
            onClose={() => setViewId(null)} />
        )}
      </Card>

      <div className="mb-4 grid gap-4 lg:grid-cols-2">
        <Card>
          <h2 className="mb-2 flex items-center gap-2 font-medium text-ink-100"><FileArchive className="size-4" /> 1. Transcription package</h2>
          <p className="text-sm text-ink-400">
            A blind ZIP for independent transcribers: images named BM-01…, re-encoded without EXIF/GPS, no file names,
            catalogue labels, cemeteries or strata, plus a JSON and a CSV template and the rules.
          </p>
          <label className="mt-3 flex items-center gap-2 text-sm text-ink-300">
            <input type="checkbox" checked={originals} onChange={(e) => setOriginals(e.target.checked)} />
            also include the untouched originals (read-only copies; they keep their camera metadata)
          </label>
          <a href={bench.zipUrl(b.id, originals)} className="mt-3 inline-flex items-center gap-2 rounded-md bg-accent-600 px-3.5 py-2 text-sm font-medium text-white hover:bg-accent-500">
            <FileArchive className="size-4" /> Download ZIP
          </a>
        </Card>

        <Card>
          <h2 className="mb-2 flex items-center gap-2 font-medium text-ink-100"><Upload className="size-4" /> 2. Verified references</h2>
          <p className="text-sm text-ink-400">
            Import the filled-in <code>transcriptions.json</code> or <code>.csv</code>. Only items marked verified are taken;
            the whole file is refused if any of them breaks the annotation rules. Nothing is written to the training annotations.
          </p>
          <div className="mt-3 flex flex-wrap items-center gap-2 text-sm">
            <input aria-label="Annotator name" placeholder="annotator (default: from file)" value={annotator}
              onChange={(e) => setAnnotator(e.target.value)} className={INPUT} />
            <label className={`inline-flex cursor-pointer items-center gap-2 rounded-md bg-ink-800 px-3.5 py-2 font-medium text-ink-100 ring-1 ring-ink-700 hover:bg-ink-700 ${busy ? "pointer-events-none opacity-50" : ""}`}>
              {busy === "import" ? <Loader2 className="size-4 animate-spin" /> : <Upload className="size-4" />} Import file
              <input type="file" accept=".json,.csv" className="hidden" onChange={(e) => { void onFile(e.target.files?.[0]); e.target.value = ""; }} />
            </label>
            <Button variant="ghost" disabled={!!busy} title="Snapshot the verified annotations made in this app as annotator 'app:…'"
              onClick={() => act("snap", () => bench.referencesFromApp(b.id), (r) => {
                toast("success", `Copied ${r.copied} verified app annotation(s); ${r.not_verified_in_app} not verified in the app.`);
                void reload();
              })}>
              Use verified app annotations
            </Button>
          </div>
          {refs && (
            <div className="mt-3 text-sm">
              {refs.annotators.length ? (
                <ul className="space-y-1">
                  {refs.annotators.map((a) => (
                    <li key={a} className="flex items-center gap-2 text-ink-300">
                      {refs.complete_for.includes(a) ? <CheckCircle2 className="size-4 text-emerald-400" /> : <AlertTriangle className="size-4 text-amber-400" />}
                      {a} {refs.complete_for.includes(a) ? "(all photos)" : "(incomplete)"}
                    </li>
                  ))}
                </ul>
              ) : (
                <div className="text-amber-300">No references yet.</div>
              )}
              {refs.photos_without_reference.length > 0 && (
                <div className="mt-1 text-xs text-ink-500">Missing: {refs.photos_without_reference.join(", ")}</div>
              )}
            </div>
          )}
        </Card>
      </div>

      <Card className="mb-4">
        <h2 className="mb-2 flex items-center gap-2 font-medium text-ink-100"><Play className="size-4" /> 3. Model runs</h2>
        <p className="text-sm text-ink-400">
          Runs the {b.items.length} benchmark photos only (never the library), one model in memory at a time. Allowed once
          every photo has a verified reference. Predictions stay in the predictions table.
        </p>
        <div className="mt-3 flex flex-wrap items-center gap-2 text-sm">
          <select aria-label="Model" value={provider} onChange={(e) => setProvider(e.target.value)} className={INPUT}>
            {providers.map((p) => (
              <option key={p.name} value={p.name}>{p.display_name}{p.available ? "" : " (not installed)"}</option>
            ))}
          </select>
          <Button variant="primary" disabled={!!busy || running || !complete || !chosen?.available}
            title={!complete ? "Import verified references for every photo first" : !chosen?.available ? "This model is not installed / built" : ""}
            onClick={() => act("run", () => bench.startRun(b.id, provider), () => void reload())}>
            <Play className="size-4" /> Run benchmark
          </Button>
          {chosen && !chosen.available && (
            <span className="text-xs text-ink-500">Not installed. See the AI models page{chosen.name.includes("qari") || chosen.name.includes("qwen3_vl") ? " (built with scripts\\build-qari.ps1)" : ""}.</span>
          )}
        </div>
        {runs.length > 0 && (
          <table className="mt-3 w-full text-sm">
            <thead className="text-left text-xs text-ink-500">
              <tr><th className="py-1">Run</th><th>Model</th><th>Status</th><th>Progress</th><th>Started</th><th /></tr>
            </thead>
            <tbody>
              {runs.map((r) => (
                <tr key={r.id} className="border-t border-ink-800 text-ink-300">
                  <td className="py-1.5">#{r.id}</td>
                  <td>{providers.find((p) => p.name === r.provider)?.display_name ?? r.provider}</td>
                  <td>{r.status}</td>
                  <td>{r.progress.done}/{r.progress.total}{r.progress.failed ? ` (${r.progress.failed} failed)` : ""}</td>
                  <td className="text-xs">{r.created_at.slice(0, 16).replace("T", " ")}</td>
                  <td className="text-right">
                    {r.status === "running" && (
                      <Button variant="ghost" onClick={() => act("cancel", () => bench.cancelRun(r.id), () => void reload())}>Cancel</Button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>

      <ScorePanel b={b} refs={refs} runs={runs} providers={providers} />
    </>
  );
}

// ------------------------------------------------------------------------------------- score
function ScorePanel({ b, refs, runs, providers }: {
  b: Benchmark; refs: ReferenceStatus | null; runs: BenchmarkRun[]; providers: Provider[];
}) {
  const [target, setTarget] = useState("");
  const [reference, setReference] = useState("");
  const [score, setScore] = useState<BenchmarkScore | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const targets = useMemo(() => [
    ...runs.filter((r) => r.progress.done > 0).map((r) => ({
      key: `run:${r.id}`, label: `Run #${r.id} · ${providers.find((p) => p.name === r.provider)?.display_name ?? r.provider}`,
    })),
    ...(refs?.annotators ?? []).filter((a) => a !== reference).map((a) => ({ key: `ann:${a}`, label: `Annotator ${a} (agreement)` })),
  ], [runs, refs, reference, providers]);

  useEffect(() => {
    if (!reference && refs?.complete_for.length) setReference(refs.complete_for[0]);
  }, [refs, reference]);
  useEffect(() => {
    if (!targets.some((t) => t.key === target)) setTarget(targets[0]?.key ?? "");
  }, [targets, target]);

  useEffect(() => {
    if (!target || !reference) return setScore(null);
    setLoading(true);
    setError(null);
    const [kind, value] = [target.slice(0, 4), target.slice(4)];
    bench.score(b.id, kind === "run:" ? { run_id: Number(value), reference } : { against: value, reference })
      .then(setScore)
      .catch((e) => setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setLoading(false));
  }, [b.id, target, reference, runs]);

  if (!targets.length) return null;
  const rows: [string, ScoreSummary][] = score
    ? [["All photos", score.overall], ...Object.entries(score.by_stratum).map(([k, v]) => [b.strata[k as Stratum] ?? k, v!] as [string, ScoreSummary]),
      ["Multiple calendars", score.multiple_calendars]]
    : [];
  return (
    <Card>
      <h2 className="mb-2 font-medium text-ink-100">4. Scores</h2>
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <select aria-label="Scored output" value={target} onChange={(e) => setTarget(e.target.value)} className={INPUT}>
          {targets.map((t) => (
            <option key={t.key} value={t.key}>{t.label}</option>
          ))}
        </select>
        <span className="text-ink-400">against reference</span>
        <select aria-label="Reference annotator" value={reference} onChange={(e) => setReference(e.target.value)} className={INPUT}>
          {(refs?.annotators ?? []).map((a) => (
            <option key={a} value={a}>{a}</option>
          ))}
        </select>
        {loading && <Loader2 className="size-4 animate-spin text-ink-400" />}
      </div>
      {error && <div className="mt-2 text-sm text-red-300">{error}</div>}
      {score && (
        <>
          <p className="mt-3 text-xs text-ink-500">
            CER/WER are micro-averaged over all reference characters/words, with a bootstrap 95% interval. Strict = exact
            Unicode text (whitespace collapsed). Normalized = without diacritics, tatweel and punctuation; alef forms, ى/ي,
            ة/ه unified; Arabic-Indic digits as Western digits. <code>[؟]</code> marks are not scored. Hallucinated words are
            output words that resemble no word of the reference; runs of 3 or more count as invented passages.
          </p>
          <div className="mt-3 overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="text-left text-xs text-ink-500">
                <tr>
                  <th className="py-1">Subset</th><th>n</th><th>CER strict</th><th>CER norm.</th><th>WER strict</th><th>WER norm.</th>
                  <th>Name exact (norm.)</th><th>Date recall</th><th>Invented dates</th><th>Halluc. words</th>
                  <th>Invented passages</th><th>Loops</th><th>Overconfident</th><th>Median s</th><th>Peak RAM GB</th>
                </tr>
              </thead>
              <tbody>
                {rows.map(([label, s]) => (
                  <tr key={label} className="border-t border-ink-800 text-ink-300">
                    <td className="py-1.5 text-ink-100">{label}</td>
                    <td>{s.photos}</td>
                    <td title={ci(s.cer?.strict.ci95)}>{pct(s.cer?.strict.micro)}</td>
                    <td title={ci(s.cer?.normalized.ci95)}>{pct(s.cer?.normalized.micro)}</td>
                    <td>{pct(s.wer?.strict.micro)}</td>
                    <td>{pct(s.wer?.normalized.micro)}</td>
                    <td>{pct(s.name?.exact_strict)} ({pct(s.name?.exact_normalized)})</td>
                    <td>{pct(s.dates?.recall)}</td>
                    <td>{s.dates?.invented ?? "–"}</td>
                    <td>{s.hallucination ? `${s.hallucination.hallucinated_words} (${pct(s.hallucination.rate)})` : "–"}</td>
                    <td>{s.hallucination?.invented_passages ?? "–"}</td>
                    <td>{s.hallucination?.repetition_loops ?? "–"}</td>
                    <td>{s.hallucination?.overconfident_fields ?? "–"}</td>
                    <td>{num(s.time_seconds?.median)}</td>
                    <td>{num(s.ram_gb?.engine_peak_working_set_max, 2)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <details className="mt-3 text-sm">
            <summary className="cursor-pointer text-ink-300">Per photo</summary>
            <table className="mt-2 w-full text-sm">
              <thead className="text-left text-xs text-ink-500">
                <tr><th className="py-1">Code</th><th>Stratum</th><th>CER strict</th><th>CER norm.</th><th>Name</th><th>Dates</th><th>Halluc.</th><th>Flags</th><th>s</th></tr>
              </thead>
              <tbody>
                {score.photos.map((p) => (
                  <tr key={p.code} className="border-t border-ink-800 text-ink-300">
                    <td className="py-1 font-mono">{p.code}</td>
                    <td>{b.strata[p.stratum]}</td>
                    <td>{pct(p.inscription.strict.cer.rate)}</td>
                    <td>{pct(p.inscription.normalized.cer.rate)}</td>
                    <td>{p.name.exact_normalized ? "✓" : "✗"}</td>
                    <td>{p.dates.matched}/{p.dates.reference}{p.dates.invented_dates.length ? ` +${p.dates.invented_dates.length} invented` : ""}</td>
                    <td>{p.hallucination.hallucinated_words}</td>
                    <td className="text-xs">
                      {[p.failed && "failed", p.repetition_loop && "loop", ...p.overconfident_fields.map((f) => `overconfident ${f}`)]
                        .filter(Boolean).join(", ")}
                    </td>
                    <td>{num(p.time.total_seconds, 0)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </details>
        </>
      )}
    </Card>
  );
}

const ci = (c: [number, number] | null | undefined) => (c ? `95% CI ${pct(c[0])} – ${pct(c[1])}` : "");
