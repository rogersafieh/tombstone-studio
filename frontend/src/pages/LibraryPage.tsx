import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Landmark, Loader2, Search } from "lucide-react";
import { api, filterQuery, imageUrl, parseFilter } from "../api";
import { Card, Page } from "../components/Layout";
import { StatusBadge } from "../components/StatusBadge";
import { LANGUAGE_LABEL, langTag } from "../lib/annotation";
import type { Cemetery, Language, PhotoSummary, Status } from "../types";

const FILTERS: { value: Status | ""; label: string }[] = [
  { value: "", label: "All" },
  { value: "pending", label: "Pending" },
  { value: "in_progress", label: "In progress" },
  { value: "verified", label: "Verified" },
];

export function LibraryPage() {
  const [params, setParams] = useSearchParams();
  const status = (params.get("status") ?? "") as Status | "";
  const filter = parseFilter(params);
  const hideEdited = params.get("hide_edited") === "1";
  const legacy = (params.get("legacy") ?? "") as "with" | "without" | "";
  const ai = (params.get("ai") ?? "") as "draft" | "any" | "none" | "";
  const [cemeteries, setCemeteries] = useState<Cemetery[]>([]);
  useEffect(() => {
    api.cemeteries().then(setCemeteries).catch(() => {});
  }, []);
  const [q, setQ] = useState(params.get("q") ?? "");
  const [photos, setPhotos] = useState<PhotoSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const t = setTimeout(() => {
      api
        .photos({ status, q: q.trim(), ...filter, hideEdited, legacy, ai })
        .then((p) => {
          setPhotos(p);
          setError(null);
        })
        .catch((e) => setError(e.message));
    }, 200);
    return () => clearTimeout(t);
  }, [status, q, filter.cemetery, filter.language, hideEdited, legacy, ai]);

  const setParam = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
  };
  const setFilter = (s: string) => setParam("status", s);
  const annotateHref = (id: number) => {
    const s = filterQuery(filter);
    return `/annotate/${id}${s ? `?${s}` : ""}`;
  };

  return (
    <Page title="Library" subtitle="All imported photographs. Originals are displayed read-only.">
      <div className="mb-4 flex items-center gap-3">
        <div className="flex rounded-lg bg-ink-900 p-1 ring-1 ring-ink-800">
          {FILTERS.map((f) => (
            <button
              key={f.value}
              onClick={() => setFilter(f.value)}
              className={`rounded-md px-3 py-1.5 text-sm ${
                status === f.value ? "bg-ink-700 text-ink-100" : "text-ink-400 hover:text-ink-200"
              }`}
            >
              {f.label}
            </button>
          ))}
        </div>
        <label className="relative flex-1">
          <Search className="absolute top-1/2 left-3 size-4 -translate-y-1/2 text-ink-500" />
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search file name, name, inscription or grave ID…"
            dir="auto"
            className="w-full rounded-lg border border-ink-800 bg-ink-900 py-2 pr-3 pl-9 text-sm text-ink-100 outline-none focus:border-accent-500"
          />
        </label>
        {photos && <span className="text-sm text-ink-500">{photos.length} photos</span>}
      </div>
      <div className="mb-4 flex flex-wrap items-center gap-3 text-sm">
        <select
          aria-label="Cemetery filter"
          value={filter.cemetery ?? ""}
          onChange={(e) => setParam("cemetery", e.target.value)}
          className="rounded-lg border border-ink-800 bg-ink-900 px-3 py-1.5 text-ink-100 outline-none focus:border-accent-500"
        >
          <option value="">All cemeteries</option>
          {cemeteries.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name ?? "Unassigned"} ({c.photos})
            </option>
          ))}
        </select>
        <select
          aria-label="Language filter"
          value={filter.language ?? ""}
          onChange={(e) => setParam("language", e.target.value)}
          className="rounded-lg border border-ink-800 bg-ink-900 px-3 py-1.5 text-ink-100 outline-none focus:border-accent-500"
        >
          <option value="">All languages</option>
          {(["arabic", "hebrew", "mixed", "unknown", "unset"] as Language[]).map((l) => (
            <option key={l} value={l}>
              {l === "unset" ? "Language not set yet" : LANGUAGE_LABEL[l]}
            </option>
          ))}
        </select>
        <select
          aria-label="Legacy ground truth filter"
          value={legacy}
          onChange={(e) => setParam("legacy", e.target.value)}
          className="rounded-lg border border-ink-800 bg-ink-900 px-3 py-1.5 text-ink-100 outline-none focus:border-accent-500"
        >
          <option value="">Legacy: all photos</option>
          <option value="with">With legacy annotations</option>
          <option value="without">Without legacy annotations</option>
        </select>
        <select
          aria-label="AI transcription filter"
          value={ai}
          onChange={(e) => setParam("ai", e.target.value)}
          className="rounded-lg border border-ink-800 bg-ink-900 px-3 py-1.5 text-ink-100 outline-none focus:border-accent-500"
        >
          <option value="">AI: all photos</option>
          <option value="draft">AI drafts awaiting verification</option>
          <option value="any">Any AI draft (incl. verified)</option>
          <option value="none">Without AI draft</option>
        </select>
        <label className="flex cursor-pointer items-center gap-1.5 text-ink-400">
          <input type="checkbox" checked={hideEdited} onChange={(e) => setParam("hide_edited", e.target.checked ? "1" : "")} />
          Hide iPhone edited copies
        </label>
        {(filter.cemetery != null || filter.language) && (
          <span className="text-xs text-sky-400">Prev/next in the annotator follows this cemetery and language filter.</span>
        )}
      </div>

      {error && <Card className="text-red-300">{error}</Card>}
      {!photos && !error && <Loader2 className="size-5 animate-spin text-ink-400" />}
      {photos && photos.length === 0 && (
        <Card className="text-center text-sm text-ink-400">
          No photos match. {status === "" && !q && <Link className="text-accent-400" to="/collection">Import a collection</Link>}
        </Card>
      )}

      <div className="grid grid-cols-[repeat(auto-fill,minmax(11rem,1fr))] gap-3">
        {photos?.map((p) => (
          <Link
            key={p.id}
            to={annotateHref(p.id)}
            className="group overflow-hidden rounded-lg border border-ink-800 bg-ink-900 transition hover:border-accent-500/60"
          >
            <div className="relative aspect-[3/4] bg-ink-850">
              <img
                src={imageUrl(p.id, "thumb")}
                alt={p.file_name}
                loading="lazy"
                className="size-full object-cover transition group-hover:scale-[1.02]"
              />
              <StatusBadge status={p.status} className="absolute top-2 left-2 bg-ink-950/80 backdrop-blur" />
              <span className="absolute top-2 right-2 rounded bg-ink-950/80 px-1.5 py-0.5 font-mono text-[10px] text-ink-400">
                #{p.position}
              </span>
              <div className="absolute bottom-2 left-2 flex gap-1">
                {p.language !== "unset" && (
                  <span className="rounded bg-ink-950/85 px-1.5 py-0.5 text-[10px] text-ink-200">{LANGUAGE_LABEL[p.language]}</span>
                )}
                {p.ai_draft && (
                  <span
                    className={`rounded px-1.5 py-0.5 text-[10px] ${
                      p.status === "verified" ? "bg-ink-950/85 text-ink-400" : "bg-violet-950/85 text-violet-200"
                    }`}
                    title={p.status === "verified" ? "Started as an AI draft, verified by a person" : "AI draft: not yet checked by a person"}
                  >
                    {p.status === "verified" ? "AI-assisted" : "AI draft"}
                  </span>
                )}
                {p.legacy_records > 0 && (
                  <span
                    className="rounded bg-amber-950/85 px-1.5 py-0.5 text-[10px] text-amber-200"
                    title={`${p.legacy_records} legacy record${p.legacy_records === 1 ? "" : "s"} (unverified)`}
                  >
                    Legacy{p.legacy_records > 1 ? ` ×${p.legacy_records}` : ""}
                  </span>
                )}
                {p.edit_kind === "edited" && (
                  <span className="rounded bg-sky-950/85 px-1.5 py-0.5 text-[10px] text-sky-300">Edited</span>
                )}
              </div>
            </div>
            <div className="px-2.5 py-2">
              <div className="truncate font-mono text-xs text-ink-400" dir="auto" title={p.file_name}>{p.file_name}</div>
              <div className="flex items-center gap-1 truncate text-[11px] text-ink-500">
                <Landmark className="size-3 shrink-0" />
                <span className="truncate">{p.cemetery ?? "Unassigned"}</span>
              </div>
              <div className="arabic truncate text-sm text-ink-100" dir="rtl" lang={langTag(p.language)}>
                {p.full_name || <span className="text-ink-600">—</span>}
              </div>
            </div>
          </Link>
        ))}
      </div>
    </Page>
  );
}
