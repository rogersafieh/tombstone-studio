import { useEffect, useState } from "react";
import { FileJson, FileText, Loader2 } from "lucide-react";
import { api, downloadExport } from "../api";
import { LANGUAGE_LABEL } from "../lib/annotation";
import type { Cemetery, Language } from "../types";
import { Button, Card, Page } from "../components/Layout";
import { useToast } from "../components/Toast";

type Summary = Awaited<ReturnType<typeof api.exportSummary>>;

export function ExportPage() {
  const toast = useToast();
  const [summary, setSummary] = useState<Summary | null>(null);
  const [busy, setBusy] = useState<"json" | "jsonl" | null>(null);
  const [language, setLanguage] = useState<Language | "">("");
  const [cemetery, setCemetery] = useState<string>("");
  const [cemeteries, setCemeteries] = useState<Cemetery[]>([]);
  useEffect(() => {
    api.cemeteries().then(setCemeteries).catch(() => {});
  }, []);

  const refresh = () => api.exportSummary().then(setSummary).catch((e) => toast("error", e.message));
  useEffect(() => {
    void refresh();
  }, []);

  const run = async (fmt: "json" | "jsonl") => {
    setBusy(fmt);
    try {
      const { count, file } = await downloadExport(fmt, {
        language: language || null,
        cemetery: cemetery === "" ? null : Number(cemetery),
      });
      toast("success", `Exported ${count} verified record(s) to ${file}.`);
      void refresh();
    } catch (e) {
      toast("error", e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  };

  return (
    <Page title="Export ground truth" subtitle="Only manually verified annotations are exported. AI predictions are never included.">
      <Card>
        <div className="flex items-center justify-between gap-4">
          <div>
            <div className="text-3xl font-semibold text-accent-300">{summary?.verified ?? "–"}</div>
            <div className="text-sm text-ink-400">verified records ready to export</div>
          </div>
          <div className="flex gap-2">
            <Button onClick={() => run("json")} disabled={!!busy || !summary?.verified}>
              {busy === "json" ? <Loader2 className="size-4 animate-spin" /> : <FileJson className="size-4" />} JSON
            </Button>
            <Button variant="primary" onClick={() => run("jsonl")} disabled={!!busy || !summary?.verified}>
              {busy === "jsonl" ? <Loader2 className="size-4 animate-spin" /> : <FileText className="size-4" />} JSONL
            </Button>
          </div>
        </div>
        <div className="mt-4 flex flex-wrap items-center gap-3 text-sm">
          <span className="text-ink-400">Filter:</span>
          <select
            aria-label="Export language"
            value={language}
            onChange={(e) => setLanguage(e.target.value as Language | "")}
            className="rounded-md border border-ink-700 bg-ink-850 px-2 py-1 text-ink-100"
          >
            <option value="">All languages</option>
            {(["arabic", "hebrew", "mixed", "unknown"] as Language[]).map((l) => (
              <option key={l} value={l}>
                {LANGUAGE_LABEL[l]} ({summary?.verified_by_language[l] ?? 0} verified)
              </option>
            ))}
          </select>
          <select
            aria-label="Export cemetery"
            value={cemetery}
            onChange={(e) => setCemetery(e.target.value)}
            className="rounded-md border border-ink-700 bg-ink-850 px-2 py-1 text-ink-100"
          >
            <option value="">All cemeteries</option>
            {cemeteries.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name ?? "Unassigned"}
              </option>
            ))}
          </select>
        </div>
        {summary && (
          <p className="mt-3 text-xs text-ink-500">
            A copy of every export is also saved to <span className="font-mono">{summary.export_dir}</span>
          </p>
        )}
      </Card>

      <div className="mt-4 grid grid-cols-2 gap-4">
        <Card>
          <h2 className="mb-2 text-sm font-medium text-ink-200">Record format</h2>
          <ul className="space-y-1.5 text-sm text-ink-400">
            <li><b className="text-ink-200">JSONL</b>: one record per line, ready for training pipelines.</li>
            <li><b className="text-ink-200">JSON</b>: a single document with dataset metadata and a <code>records</code> array.</li>
            <li>Each record carries the image file name, relative path and SHA-256, so it is tied to the exact original.</li>
            <li>
              Records include <code>cemetery</code> and the manually set <code>language</code> (<code>arabic</code>,{" "}
              <code>hebrew</code>, <code>mixed</code>, <code>unknown</code>). Dates may use the <code>hebrew</code> calendar.
            </li>
            <li>
              Each field has a <code>value</code> and a <code>state</code> (<code>legible</code>,{" "}
              <code>partially_legible</code>, <code>unreadable</code>, <code>not_present</code>). Dates also carry a{" "}
              <code>calendar</code>.
            </li>
            <li>Unreadable or absent fields are exported as <code>value: null</code>. No text is ever filled in.</li>
            <li>Arabic text is UTF-8 and unescaped, preserved exactly as transcribed (Unicode NFC).</li>
          </ul>
        </Card>
        <Card>
          <h2 className="mb-2 text-sm font-medium text-ink-200">Previous exports</h2>
          {summary?.previous.length ? (
            <ul className="space-y-1 font-mono text-xs text-ink-300">
              {summary.previous.map((p) => (
                <li key={p.file} className="flex justify-between">
                  <span>{p.file}</span>
                  <span className="text-ink-500">{(p.bytes / 1024).toFixed(1)} KB</span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-sm text-ink-500">No exports yet.</p>
          )}
        </Card>
      </div>
    </Page>
  );
}
