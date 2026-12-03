import { useCallback, useEffect, useState } from "react";
import { DatabaseBackup, Download, Loader2, ShieldCheck, Terminal } from "lucide-react";
import { admin } from "../../api";
import type { BackupInfo, BackupList } from "../../authTypes";
import { Button, Card, Page } from "../../components/Layout";
import { useToast } from "../../components/Toast";
import { fmtBytes, fmtDateTime } from "../../lib/format";

export function BackupsPage() {
  const toast = useToast();
  const [list, setList] = useState<BackupList | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [last, setLast] = useState<BackupInfo | null>(null);

  const reload = useCallback(() => {
    admin.backups().then(setList).catch((e) => setError(e.message));
  }, []);
  useEffect(() => reload(), [reload]);

  const create = async () => {
    setBusy(true);
    try {
      const b = await admin.createBackup("manual");
      setLast(b);
      toast("success", `Backup created and checked (integrity ${b.integrity}).`);
      reload();
    } catch (e) {
      toast("error", e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Page
      title="Backups"
      subtitle="Consistent copies of the central database (annotations, accounts, assignments, audit log, benchmarks, legacy data)."
      actions={
        <Button variant="primary" onClick={create} disabled={busy}>
          {busy ? <Loader2 className="size-4 animate-spin" /> : <DatabaseBackup className="size-4" />} Back up now
        </Button>
      }
    >
      {last && (
        <Card className="mb-4 ring-1 ring-accent-500/40">
          <div className="flex items-start gap-3 text-sm">
            <ShieldCheck className="mt-0.5 size-5 text-accent-400" />
            <div className="min-w-0">
              <div className="font-mono text-ink-100">{last.name}</div>
              <div className="text-xs text-ink-400">
                {fmtBytes(last.bytes)} · integrity {last.integrity} · SHA-256 <span className="font-mono">{last.sha256?.slice(0, 16)}…</span>
              </div>
              {last.counts && (
                <div className="mt-1 text-xs text-ink-400">
                  {Object.entries(last.counts)
                    .map(([k, v]) => `${k.replace("_", " ")} ${v ?? "–"}`)
                    .join(" · ")}
                </div>
              )}
            </div>
          </div>
        </Card>
      )}
      {error && <Card className="text-red-300">{error}</Card>}
      {!list && !error && <Loader2 className="size-5 animate-spin text-ink-400" />}
      {list && (
        <>
          <Card className="text-sm text-ink-300">
            <p>
              {list.automatic.interval_hours > 0 ? (
                <>
                  An automatic backup is made every <b>{list.automatic.interval_hours} h</b> while the server runs; the newest{" "}
                  <b>{list.automatic.keep}</b> automatic backups are kept. Manual, migration and pre-restore backups are never
                  deleted automatically.
                </>
              ) : (
                <>Automatic backups are switched off (TOMBSTONE_BACKUP_INTERVAL_HOURS=0).</>
              )}{" "}
              Every backup is made with SQLite's online backup API (safe while people are working) and checked with{" "}
              <code>PRAGMA integrity_check</code>.
            </p>
            <div className="mt-3 rounded-md bg-ink-950 p-3 text-xs ring-1 ring-ink-800">
              <div className="mb-1 flex items-center gap-1.5 font-medium text-ink-200">
                <Terminal className="size-3.5" /> Restoring
              </div>
              <p className="text-ink-400">
                Restoring replaces the live database, so it is not possible from the browser. Stop the server, then run on the
                server machine (a safety copy of the current database is made first):
              </p>
              <code className="mt-1 block font-mono break-all text-amber-200 select-all">{list.restore_command}</code>
            </div>
            <p className="mt-3 text-xs text-ink-500">
              Downloaded backups contain all research data and account password hashes. Store them encrypted and never in a
              public place.
            </p>
          </Card>
          <Card className="mt-4 overflow-x-auto p-0">
            <table className="w-full text-sm">
              <thead className="border-b border-ink-800 text-left text-xs text-ink-500">
                <tr>
                  <th className="px-4 py-2.5 font-medium">File</th>
                  <th className="px-2 font-medium">Kind</th>
                  <th className="px-2 font-medium">Created</th>
                  <th className="px-2 text-right font-medium">Size</th>
                  <th className="px-2 font-medium">SHA-256</th>
                  <th className="px-4" />
                </tr>
              </thead>
              <tbody className="divide-y divide-ink-800">
                {list.backups.map((b) => (
                  <tr key={b.name}>
                    <td className="px-4 py-2 font-mono text-xs text-ink-200">{b.name}</td>
                    <td className="px-2 text-xs text-ink-400">{b.kind}</td>
                    <td className="px-2 text-xs whitespace-nowrap text-ink-400">{fmtDateTime(b.created_at)}</td>
                    <td className="px-2 text-right font-mono text-xs text-ink-400">{fmtBytes(b.bytes)}</td>
                    <td className="px-2 font-mono text-[11px] text-ink-500" title={b.sha256 ?? ""}>
                      {b.sha256 ? `${b.sha256.slice(0, 12)}…` : "—"}
                    </td>
                    <td className="px-4 text-right">
                      <a href={admin.backupUrl(b.name)} className="inline-flex items-center gap-1 rounded px-2 py-1 text-xs text-accent-400 hover:bg-ink-800" download>
                        <Download className="size-3.5" /> Download
                      </a>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {list.backups.length === 0 && <p className="p-4 text-sm text-ink-500">No backups yet.</p>}
          </Card>
        </>
      )}
    </Page>
  );
}
