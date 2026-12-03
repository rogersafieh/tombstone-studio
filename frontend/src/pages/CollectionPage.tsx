import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import {
  CheckCircle2,
  ChevronDown,
  FolderInput,
  FolderSearch,
  Link2,
  Loader2,
  Ban,
  Pencil,
  ShieldCheck,
  X,
  TriangleAlert,
} from "lucide-react";
import { api } from "../api";
import { Button, Card, Page } from "../components/Layout";
import { useToast } from "../components/Toast";
import type { Cemetery, Exclusion, ImportResult, InventoryReport } from "../types";

const mb = (b: number) => (b >= 1e9 ? `${(b / 1e9).toFixed(2)} GB` : `${(b / 1e6).toFixed(1)} MB`);
const fmt = (o: Record<string, number>) =>
  Object.entries(o)
    .sort((a, b) => b[1] - a[1])
    .map(([k, v]) => `${k} ${v}`)
    .join(", ") || "none";

export function CollectionPage() {
  const toast = useToast();
  const [root, setRoot] = useState("");
  const [report, setReport] = useState<InventoryReport | null>(null);
  const [scanning, setScanning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [linkOnly, setLinkOnly] = useState(false);
  const [importing, setImporting] = useState(false);
  const [result, setResult] = useState<ImportResult | null>(null);
  const [cemeteries, setCemeteries] = useState<Cemetery[]>([]);
  const [exclusions, setExclusions] = useState<Exclusion[]>([]);
  const [excluding, setExcluding] = useState<{ name: string; paths: string[] } | null>(null);
  const [reason, setReason] = useState("superseded by a reviewed selection");

  const refreshCemeteries = () => api.cemeteries().then(setCemeteries).catch(() => {});
  const refreshExclusions = () => api.exclusions().then(setExclusions).catch(() => {});

  useEffect(() => {
    api
      .defaultFolder()
      .then((d) => setRoot((r) => r || d.collection))
      .catch(() => {});
    api
      .inventoryLatest()
      .then((r) => {
        if (r) {
          setReport(r);
          setRoot(r.root);
        }
      })
      .catch(() => {});
    void refreshCemeteries();
    void refreshExclusions();
  }, []);

  const confirmExclude = async () => {
    if (!excluding) return;
    try {
      for (const p of excluding.paths) await api.addExclusion(p, reason);
      await refreshExclusions();
      const gone = new Set(report?.folders.filter((f) => excluding.paths.includes(f.path)).map((f) => f.folder));
      setSelected((s) => new Set([...s].filter((f) => !gone.has(f))));
      toast("info", `"${excluding.name}" excluded from import. Rescan to refresh the counts.`);
      setExcluding(null);
    } catch (e) {
      toast("error", e instanceof Error ? e.message : String(e));
    }
  };

  const unexclude = async (path: string) => {
    try {
      await api.removeExclusion(path);
      await refreshExclusions();
      toast("info", "Exclusion removed. Rescan to refresh the counts.");
    } catch (e) {
      toast("error", e instanceof Error ? e.message : String(e));
    }
  };

  const scan = async () => {
    setScanning(true);
    setError(null);
    setResult(null);
    try {
      const r = await api.inventoryScan(root);
      setReport(r);
      setSelected(new Set());
      toast("success", `Scanned ${r.totals.files} files in ${r.totals.cemeteries} cemeteries.`);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setScanning(false);
    }
  };

  const importableFolders = useMemo(() => report?.folders.filter((f) => !f.excluded) ?? [], [report]);
  const folderNew = useMemo(() => {
    const m = new Map<string, number>();
    report?.folders.forEach((f) => m.set(f.folder, f.new_photos));
    return m;
  }, [report]);
  const selectedNew = [...selected].reduce((n, f) => n + (folderNew.get(f) ?? 0), 0);

  const toggleCemetery = (folders: string[], on: boolean) =>
    setSelected((s) => {
      const next = new Set(s);
      folders.forEach((f) => (on ? next.add(f) : next.delete(f)));
      return next;
    });

  const runImport = async () => {
    if (!report || selected.size === 0) return;
    setImporting(true);
    setResult(null);
    try {
      const r = await api.importFolder({
        folder: report.root,
        recursive: true,
        cemetery_mode: "folder",
        only_folders: [...selected],
        link_existing_only: linkOnly,
      });
      setResult(r);
      toast("success", linkOnly ? `Linked ${r.cemeteries_assigned} existing photo(s).` : `Imported ${r.added} new photo(s).`);
      void refreshCemeteries();
    } catch (e) {
      toast("error", e instanceof Error ? e.message : String(e));
    } finally {
      setImporting(false);
    }
  };

  const t = report?.totals;

  return (
    <Page
      title="Collection"
      subtitle="Inventory a multi-cemetery photo collection, then import selected cemeteries. Originals are only read, never modified."
    >
      <Card>
        <label htmlFor="root" className="mb-1.5 block text-sm font-medium text-ink-200">
          Collection folder (one sub-folder per cemetery)
        </label>
        <div className="flex gap-2">
          <input
            id="root"
            value={root}
            onChange={(e) => setRoot(e.target.value)}
            spellCheck={false}
            className="flex-1 rounded-md border border-ink-700 bg-ink-950 px-3 py-2 font-mono text-sm text-ink-100 outline-none focus:border-accent-500"
          />
          <Button variant="primary" onClick={scan} disabled={scanning || !root.trim()}>
            {scanning ? <Loader2 className="size-4 animate-spin" /> : <FolderSearch className="size-4" />}
            {scanning ? "Scanning…" : "Scan inventory"}
          </Button>
        </div>
        <p className="mt-2 text-xs leading-relaxed text-ink-500">
          The scan lists and SHA-256-hashes files locally. It does not decode or import photos and makes no network or AI
          requests. A cemetery is the folder that directly contains a photo, so <code>extra/Akko</code> and{" "}
          <code>Akko</code> are the same cemetery.
          {scanning && " Hashing about 2 GB takes 10–30 seconds."}
        </p>
      </Card>

      {error && (
        <Card className="mt-4 flex items-start gap-2 text-sm text-red-300">
          <TriangleAlert className="mt-0.5 size-4 shrink-0" /> {error}
        </Card>
      )}

      {report && t && (
        <>
          <div className="mt-4 grid grid-cols-4 gap-3">
            <Tile label="Cemeteries" value={t.cemeteries} />
            <Tile label="Photos (unique)" value={`${t.photos} (${t.unique_photos})`} hint={fmt(t.formats)} />
            <Tile label="Non-photo files" value={t.non_photo_files} hint={fmt(t.non_photo_formats)} />
            <Tile label="Total size" value={mb(t.bytes)} hint={`${t.files} files`} />
            <Tile label="Exact duplicate copies" value={t.duplicate_copies} hint="same SHA-256" />
            <Tile label="iPhone original/edited pairs" value={t.iphone_pairs} hint="both kept" />
            <Tile label="Already in library" value={t.already_in_library} />
            <Tile
              label="Importable new photos"
              value={t.importable_new_photos ?? t.new_photos}
              hint={t.excluded_photos ? `${t.excluded_photos} photos in excluded folders` : undefined}
              accent
            />
          </div>
          <p className="mt-2 text-xs text-ink-500">
            Scanned {new Date(report.scanned_at).toLocaleString()} · <span className="font-mono">{report.root}</span>
            {Object.entries(report.notes).map(([k, v]) => (
              <span key={k}>
                {" "}
                · <b className="text-ink-400">{k}</b> = {v} (not imported)
              </span>
            ))}
          </p>

          <Card className="mt-4 overflow-x-auto p-0">
            <table className="w-full text-sm">
              <thead className="bg-ink-850 text-left text-xs text-ink-400">
                <tr>
                  <th className="px-3 py-2">
                    <input
                      type="checkbox"
                      aria-label="Select all cemeteries"
                      checked={importableFolders.length > 0 && selected.size === importableFolders.length}
                      onChange={(e) =>
                        setSelected(e.target.checked ? new Set(importableFolders.map((f) => f.folder)) : new Set())
                      }
                    />
                  </th>
                  <th className="px-2 py-2 font-medium">Cemetery</th>
                  <th className="px-2 py-2 text-right font-medium">Photos</th>
                  <th className="px-2 py-2 font-medium">Formats</th>
                  <th className="px-2 py-2 font-medium">Non-photo</th>
                  <th className="px-2 py-2 text-right font-medium">Size</th>
                  <th className="px-2 py-2 text-right font-medium" title="Redundant exact copies">Dupes</th>
                  <th className="px-2 py-2 text-right font-medium" title="iPhone original/edited pairs">Pairs</th>
                  <th className="px-2 py-2 text-right font-medium">In library</th>
                  <th className="px-3 py-2 text-right font-medium">New</th>
                </tr>
              </thead>
              <tbody>
                {report.cemeteries.map((c) => {
                  const on = !c.excluded && c.folders.every((f) => selected.has(f));
                  const paths = report.folders.filter((f) => f.cemetery === c.name).map((f) => f.path);
                  return (
                    <tr
                      key={c.name}
                      className={`border-t border-ink-800 hover:bg-ink-850/60 ${c.excluded ? "opacity-50" : ""}`}
                    >
                      <td className="px-3 py-2">
                        <input
                          type="checkbox"
                          aria-label={`Select ${c.name}`}
                          checked={on}
                          disabled={c.excluded}
                          onChange={(e) => toggleCemetery(c.folders, e.target.checked)}
                        />
                      </td>
                      <td className="px-2 py-2">
                        <div className="flex items-center gap-2 text-ink-100">
                          {c.name}
                          {c.excluded ? (
                            <span className="rounded bg-red-500/15 px-1.5 text-[10px] text-red-300 ring-1 ring-red-500/40">
                              Excluded
                            </span>
                          ) : (
                            <button
                              onClick={() => setExcluding({ name: c.name, paths })}
                              className="rounded p-0.5 text-ink-600 hover:bg-ink-800 hover:text-red-300"
                              title="Never import this cemetery folder"
                              aria-label={`Exclude ${c.name}`}
                            >
                              <Ban className="size-3" />
                            </button>
                          )}
                        </div>
                        {c.folders.length > 1 && (
                          <div className="text-[11px] text-ink-500">{c.folders.join(" · ")}</div>
                        )}
                      </td>
                      <td className="px-2 py-2 text-right font-mono">{c.photos}</td>
                      <td className="px-2 py-2 text-xs text-ink-400">{fmt(c.formats)}</td>
                      <td className="px-2 py-2 text-xs text-ink-400">{fmt(c.non_photo_formats)}</td>
                      <td className="px-2 py-2 text-right font-mono text-xs text-ink-400">{mb(c.bytes)}</td>
                      <td className="px-2 py-2 text-right font-mono text-ink-400">{c.duplicate_copies || ""}</td>
                      <td className="px-2 py-2 text-right font-mono text-ink-400">{c.iphone_pairs || ""}</td>
                      <td className="px-2 py-2 text-right font-mono text-ink-400">{c.already_in_library || ""}</td>
                      <td className="px-3 py-2 text-right font-mono text-accent-300">{c.new_photos}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </Card>

          {excluding && (
            <Card className="mt-4 border-red-800/60">
              <div className="mb-2 text-sm text-ink-100">
                Exclude <b>{excluding.name}</b> from all future imports?
              </div>
              <div className="flex gap-2">
                <input
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                  aria-label="Exclusion reason"
                  className="flex-1 rounded-md border border-ink-700 bg-ink-950 px-3 py-1.5 text-sm text-ink-100 outline-none focus:border-accent-500"
                />
                <Button variant="danger" onClick={confirmExclude}>
                  <Ban className="size-4" /> Exclude
                </Button>
                <Button variant="ghost" onClick={() => setExcluding(null)}>
                  Cancel
                </Button>
              </div>
            </Card>
          )}

          <Card className="mt-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="text-sm text-ink-300">
                <b className="text-ink-100">{selected.size}</b> folder(s) selected ·{" "}
                <b className="text-accent-300">{selectedNew}</b> new unique photo(s)
              </div>
              <div className="flex items-center gap-3">
                <label className="flex cursor-pointer items-center gap-1.5 text-xs text-ink-300" title="Only attach cemetery names and source paths to photos that are already in the library">
                  <input type="checkbox" checked={linkOnly} onChange={(e) => setLinkOnly(e.target.checked)} />
                  <Link2 className="size-3.5" /> Link existing photos only (add nothing new)
                </label>
                <Button variant="primary" onClick={runImport} disabled={importing || selected.size === 0}>
                  {importing ? <Loader2 className="size-4 animate-spin" /> : <FolderInput className="size-4" />}
                  {linkOnly ? "Link selected" : "Import selected"}
                </Button>
              </div>
            </div>
            <p className="mt-2 text-xs text-ink-500">
              Exact duplicates are stored once, with every location recorded. iPhone edited copies and photos of the
              same grave from different angles are kept as separate photos. Photos already in the library keep their
              annotations and gain a cemetery if they had none.
            </p>
            {result && <ImportSummary r={result} />}
          </Card>

          <details className="mt-4 rounded-xl border border-ink-800 bg-ink-900 p-5 text-sm">
            <summary className="flex cursor-pointer items-center gap-2 text-ink-200">
              <ChevronDown className="size-4" /> Exact duplicate groups ({report.duplicate_groups.length})
            </summary>
            <ul className="mt-3 space-y-2">
              {report.duplicate_groups.map((g) => (
                <li key={g.sha256} className="rounded-md bg-ink-850 p-2">
                  <div className="mb-1 flex gap-2 text-[11px]">
                    <span className="font-mono text-ink-500">{g.sha256.slice(0, 12)}…</span>
                    {g.different_names && (
                      <span className="text-amber-300">same image, different file names: review the labels</span>
                    )}
                    {g.in_library && <span className="text-accent-400">in library</span>}
                  </div>
                  {g.files.map((f) => (
                    <div key={f} className="font-mono text-xs text-ink-300" dir="auto">
                      {f}
                    </div>
                  ))}
                </li>
              ))}
            </ul>
          </details>
        </>
      )}

      {exclusions.length > 0 && (
        <Card className="mt-4">
          <h2 className="mb-2 text-sm font-medium text-ink-200">Excluded from import</h2>
          <p className="mb-2 text-xs text-ink-500">
            Nothing under these folders is ever imported, whatever is selected. Photos already in the library are not
            affected.
          </p>
          <ul className="space-y-1 text-sm">
            {exclusions.map((x) => (
              <li key={x.path} className="flex items-center gap-2">
                <Ban className="size-3.5 shrink-0 text-red-300" />
                <span className="flex-1 font-mono text-xs break-all text-ink-300">{x.path}</span>
                {x.reason && <span className="text-xs text-ink-500">{x.reason}</span>}
                <button
                  onClick={() => unexclude(x.path)}
                  className="rounded p-1 text-ink-500 hover:bg-ink-800 hover:text-ink-200"
                  title="Remove exclusion"
                  aria-label={`Remove exclusion ${x.path}`}
                >
                  <X className="size-3.5" />
                </button>
              </li>
            ))}
          </ul>
        </Card>
      )}

      <Card className="mt-4">
        <h2 className="mb-3 text-sm font-medium text-ink-200">Cemeteries in the library</h2>
        {cemeteries.length === 0 ? (
          <p className="text-sm text-ink-500">None yet.</p>
        ) : (
          <ul className="divide-y divide-ink-800 text-sm">
            {cemeteries.map((c) => (
              <CemeteryRow key={c.id} c={c} onChanged={refreshCemeteries} />
            ))}
          </ul>
        )}
      </Card>

      <SingleFolderImport onDone={refreshCemeteries} />
      <IntegrityCard />
    </Page>
  );
}

function Tile({ label, value, hint, accent }: { label: string; value: string | number; hint?: string; accent?: boolean }) {
  return (
    <div className="rounded-lg border border-ink-800 bg-ink-900 p-3">
      <div className="text-xs text-ink-400">{label}</div>
      <div className={`mt-1 text-xl font-semibold ${accent ? "text-accent-300" : "text-ink-100"}`}>{value}</div>
      {hint && <div className="truncate text-[11px] text-ink-500">{hint}</div>}
    </div>
  );
}

function ImportSummary({ r }: { r: ImportResult }) {
  const items: [string, number][] = [
    ["Scanned", r.scanned],
    ["Added", r.added],
    ["Already present", r.duplicates],
    ["Cemetery assigned", r.cemeteries_assigned],
    ["Sources recorded", r.sources_recorded],
    ["Not added (link only)", r.skipped_new],
    ["Skipped (excluded folder)", r.excluded],
    ["Errors", r.errors.length],
  ];
  return (
    <div className="mt-3 rounded-lg bg-ink-850 p-3 text-sm">
      <div className="mb-2 flex items-center gap-2 text-ink-100">
        <CheckCircle2 className="size-4 text-accent-400" /> Done. Library now holds {r.total_photos} photos.{" "}
        <Link to="/library" className="text-accent-400 hover:underline">
          Open library →
        </Link>
      </div>
      <div className="flex flex-wrap gap-x-5 gap-y-1 text-xs text-ink-400">
        {items.map(([k, v]) => (
          <span key={k}>
            {k}: <b className="text-ink-200">{v}</b>
          </span>
        ))}
      </div>
      {r.errors.length > 0 && (
        <ul className="mt-2 space-y-0.5 text-xs text-red-300">
          {r.errors.map((e) => (
            <li key={e.file}>
              <span className="font-mono">{e.file}</span>: {e.error}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function CemeteryRow({ c, onChanged }: { c: Cemetery; onChanged: () => void }) {
  const toast = useToast();
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(c.name ?? "");
  const save = async () => {
    try {
      const r = await api.renameCemetery(c.id, name);
      toast("success", r.merged ? `Merged into "${r.name}".` : "Renamed.");
      setEditing(false);
      onChanged();
    } catch (e) {
      toast("error", e instanceof Error ? e.message : String(e));
    }
  };
  return (
    <li className="flex items-center gap-3 py-2">
      {editing ? (
        <form
          className="flex flex-1 gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            void save();
          }}
        >
          <input
            autoFocus
            value={name}
            onChange={(e) => setName(e.target.value)}
            aria-label="Cemetery name"
            className="flex-1 rounded border border-ink-700 bg-ink-950 px-2 py-1 text-ink-100 outline-none focus:border-accent-500"
          />
          <Button type="submit" variant="primary" className="py-1">
            Save
          </Button>
          <Button type="button" variant="ghost" className="py-1" onClick={() => setEditing(false)}>
            Cancel
          </Button>
        </form>
      ) : (
        <>
          <Link
            to={`/library?cemetery=${c.id}`}
            className={`flex-1 hover:underline ${c.name ? "text-ink-100" : "text-ink-500 italic"}`}
          >
            {c.name ?? "Unassigned"}
          </Link>
          <span className="text-xs text-ink-400">
            {c.photos} photos{c.verified ? ` · ${c.verified} verified` : ""}
          </span>
          {c.name && (
            <button
              onClick={() => setEditing(true)}
              className="rounded p-1 text-ink-500 hover:bg-ink-800 hover:text-ink-200"
              title="Rename (renaming to an existing name merges the two)"
              aria-label={`Rename ${c.name}`}
            >
              <Pencil className="size-3.5" />
            </button>
          )}
        </>
      )}
    </li>
  );
}

function SingleFolderImport({ onDone }: { onDone: () => void }) {
  const toast = useToast();
  const [folder, setFolder] = useState("");
  const [name, setName] = useState("");
  const [recursive, setRecursive] = useState(false);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<ImportResult | null>(null);
  useEffect(() => {
    api
      .defaultFolder()
      .then((d) => setFolder(d.folder))
      .catch(() => {});
  }, []);
  const run = async () => {
    setBusy(true);
    try {
      const r = await api.importFolder({
        folder,
        recursive,
        cemetery_mode: name.trim() ? "fixed" : "folder",
        cemetery_name: name.trim() || null,
      });
      setResult(r);
      onDone();
    } catch (e) {
      toast("error", e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <details className="mt-4 rounded-xl border border-ink-800 bg-ink-900 p-5 text-sm">
      <summary className="flex cursor-pointer items-center gap-2 text-ink-200">
        <ChevronDown className="size-4" /> Import a single folder
      </summary>
      <div className="mt-3 grid grid-cols-[1fr_16rem_auto] gap-2">
        <input
          value={folder}
          onChange={(e) => setFolder(e.target.value)}
          aria-label="Folder path"
          spellCheck={false}
          className="rounded-md border border-ink-700 bg-ink-950 px-3 py-2 font-mono text-sm text-ink-100 outline-none focus:border-accent-500"
        />
        <input
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="Cemetery name (default: folder name)"
          aria-label="Cemetery name"
          className="rounded-md border border-ink-700 bg-ink-950 px-3 py-2 text-sm text-ink-100 outline-none focus:border-accent-500"
        />
        <Button onClick={run} disabled={busy || !folder.trim()}>
          {busy ? <Loader2 className="size-4 animate-spin" /> : <FolderInput className="size-4" />} Import
        </Button>
      </div>
      <label className="mt-2 flex items-center gap-1.5 text-xs text-ink-400">
        <input type="checkbox" checked={recursive} onChange={(e) => setRecursive(e.target.checked)} /> Include subfolders
      </label>
      {result && <ImportSummary r={result} />}
    </details>
  );
}

function IntegrityCard() {
  const toast = useToast();
  const [checking, setChecking] = useState(false);
  const [res, setRes] = useState<Awaited<ReturnType<typeof api.integrity>> | null>(null);
  const check = async () => {
    setChecking(true);
    try {
      setRes(await api.integrity());
    } catch (e) {
      toast("error", e instanceof Error ? e.message : String(e));
    } finally {
      setChecking(false);
    }
  };
  return (
    <Card className="mt-4">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-sm font-medium text-ink-200">Original file integrity</h2>
          <p className="text-xs text-ink-500">Re-hash every imported original and confirm it is byte-identical to import time.</p>
        </div>
        <Button onClick={check} disabled={checking}>
          {checking ? <Loader2 className="size-4 animate-spin" /> : <ShieldCheck className="size-4" />} Verify originals
        </Button>
      </div>
      {res && (
        <div className="mt-3 text-sm">
          <span className={res.missing.length || res.modified.length ? "text-amber-300" : "text-accent-300"}>
            {res.ok} of {res.checked} originals unchanged.
          </span>
          {res.missing.length > 0 && <p className="text-amber-300">Missing: {res.missing.join(", ")}</p>}
          {res.modified.length > 0 && <p className="text-red-300">Modified: {res.modified.join(", ")}</p>}
        </div>
      )}
    </Card>
  );
}
