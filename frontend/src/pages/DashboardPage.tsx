import { useEffect, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { ArchiveRestore, ArrowRight, CheckCircle2, CircleDashed, Circle, Images, Loader2 } from "lucide-react";
import { api } from "../api";
import { Card, Page } from "../components/Layout";
import { STATUS_COLOR, StatusBadge } from "../components/StatusBadge";
import { FIELD_LABELS, FIELD_ORDER, LANGUAGE_LABEL, STATE_OPTIONS } from "../lib/annotation";
import type { Language } from "../types";
import type { Dashboard, LegacySummary } from "../types";

export function DashboardPage() {
  const [d, setD] = useState<Dashboard | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.dashboard().then(setD).catch((e) => setError(e.message));
  }, []);

  if (error) return <Page title="Dashboard"><Card className="text-red-300">{error}</Card></Page>;
  if (!d)
    return (
      <Page title="Dashboard">
        <Loader2 className="size-5 animate-spin text-ink-400" />
      </Page>
    );

  if (d.total === 0)
    return (
      <Page title="Dashboard" subtitle="Annotation progress for the ground-truth dataset">
        <Card className="py-12 text-center">
          <Images className="mx-auto mb-3 size-8 text-ink-500" />
          <p className="text-ink-300">No photographs imported yet.</p>
          <Link to="/collection" className="mt-3 inline-flex items-center gap-1 text-accent-400 hover:underline">
            Scan and import your collection <ArrowRight className="size-4" />
          </Link>
        </Card>
      </Page>
    );

  const pct = (n: number) => (d.total ? (n / d.total) * 100 : 0);
  const annotated = d.counts.in_progress + d.counts.verified;

  return (
    <Page
      title="Dashboard"
      subtitle="Annotation progress for the ground-truth dataset"
      actions={
        d.next_photo_id && (
          <Link
            to={`/annotate/${d.next_photo_id}`}
            className="inline-flex items-center gap-2 rounded-md bg-accent-600 px-4 py-2 text-sm font-medium text-white hover:bg-accent-500"
          >
            Continue annotating <ArrowRight className="size-4" />
          </Link>
        )
      }
    >
      <div className="grid grid-cols-4 gap-4">
        <Stat label="Total photographs" value={d.total} icon={<Images className="size-4 text-ink-400" />} />
        <Stat label="Verified" value={d.counts.verified} icon={<CheckCircle2 className="size-4 text-accent-400" />} />
        <Stat label="In progress" value={d.counts.in_progress} icon={<CircleDashed className="size-4 text-amber-400" />} />
        <Stat label="Pending" value={d.counts.pending} icon={<Circle className="size-4 text-ink-400" />} />
      </div>

      <Card className="mt-4">
        <div className="mb-3 flex items-baseline justify-between">
          <h2 className="text-sm font-medium text-ink-200">Overall progress</h2>
          <span className="text-2xl font-semibold text-accent-300">{d.percent_verified}%</span>
        </div>
        <div className="flex h-3 overflow-hidden rounded-full bg-ink-800" role="img" aria-label="Progress by status">
          {(["verified", "in_progress", "pending"] as const).map((s) => (
            <div key={s} className={STATUS_COLOR[s]} style={{ width: `${pct(d.counts[s])}%` }} title={`${s}: ${d.counts[s]}`} />
          ))}
        </div>
        <div className="mt-2 flex gap-4 text-xs text-ink-400">
          {(["verified", "in_progress", "pending"] as const).map((s) => (
            <span key={s} className="flex items-center gap-1.5">
              <span className={`size-2 rounded-full ${STATUS_COLOR[s]}`} />
              <StatusLabel s={s} /> {d.counts[s]}
            </span>
          ))}
        </div>
      </Card>

      <LegacyCoverage
        s={d.legacy}
        onImported={() => api.dashboard().then(setD).catch((e) => setError(e.message))}
      />

      <div className="mt-4 grid grid-cols-5 gap-4">
        <Card className="col-span-3">
          <h2 className="mb-3 text-sm font-medium text-ink-200">Progress by cemetery</h2>
          <div className="max-h-80 space-y-2 overflow-y-auto pr-1">
            {d.by_cemetery.map((c) => (
              <Link
                key={c.id}
                to={`/library?cemetery=${c.id}`}
                className="grid grid-cols-[minmax(0,14rem)_1fr_5.5rem] items-center gap-3 rounded px-1 py-0.5 text-sm hover:bg-ink-800"
              >
                <span className={`truncate ${c.name ? "text-ink-200" : "text-ink-500 italic"}`}>{c.name ?? "Unassigned"}</span>
                <div className="flex h-2 overflow-hidden rounded-full bg-ink-800">
                  <div className="bg-accent-500" style={{ width: `${(c.verified / c.total) * 100}%` }} />
                  <div className="bg-amber-400" style={{ width: `${(c.in_progress / c.total) * 100}%` }} />
                </div>
                <span className="text-right font-mono text-xs text-ink-400">
                  {c.verified}/{c.total}
                </span>
              </Link>
            ))}
          </div>
        </Card>
        <Card className="col-span-2">
          <h2 className="mb-3 text-sm font-medium text-ink-200">Inscription language</h2>
          <ul className="space-y-1.5 text-sm">
            {(["arabic", "hebrew", "mixed", "unknown", "unset"] as Language[]).map((l) => (
              <li key={l}>
                <Link to={`/library?language=${l}`} className="flex justify-between rounded px-1 hover:bg-ink-800">
                  <span className={l === "unset" ? "text-ink-500" : "text-ink-200"}>
                    {l === "unset" ? "Not set yet" : LANGUAGE_LABEL[l]}
                  </span>
                  <span className="font-mono text-ink-300">{d.languages[l] ?? 0}</span>
                </Link>
              </li>
            ))}
          </ul>
          <p className="mt-3 text-xs text-ink-500">Set manually per photo while annotating. Never auto-classified.</p>
        </Card>
      </div>

      <div className="mt-4 grid grid-cols-5 gap-4">
        <Card className="col-span-3">
          <h2 className="mb-1 text-sm font-medium text-ink-200">Field readability</h2>
          <p className="mb-3 text-xs text-ink-500">Across {annotated} started or verified annotations</p>
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-xs text-ink-500">
                <th className="pb-2 font-normal">Field</th>
                {STATE_OPTIONS.map((o) => (
                  <th key={o.value} className="pb-2 text-right font-normal">
                    {o.label}
                  </th>
                ))}
                <th className="pb-2 text-right font-normal">Unset</th>
              </tr>
            </thead>
            <tbody>
              {FIELD_ORDER.map((f) => (
                <tr key={f} className="border-t border-ink-800">
                  <td className="py-2 text-ink-200">{FIELD_LABELS[f].en}</td>
                  {STATE_OPTIONS.map((o) => (
                    <td key={o.value} className="py-2 text-right font-mono text-ink-300">
                      {d.field_states[f]?.[o.value] ?? 0}
                    </td>
                  ))}
                  <td className="py-2 text-right font-mono text-ink-500">{d.field_states[f]?.unset ?? 0}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>

        <Card className="col-span-2">
          <h2 className="mb-3 text-sm font-medium text-ink-200">Recent activity</h2>
          {d.recent.length === 0 ? (
            <p className="text-sm text-ink-500">Nothing annotated yet.</p>
          ) : (
            <ul className="space-y-1">
              {d.recent.map((r) => (
                <li key={r.id}>
                  <Link
                    to={`/annotate/${r.id}`}
                    className="flex items-center justify-between gap-2 rounded-md px-2 py-1.5 hover:bg-ink-800"
                  >
                    <span className="min-w-0">
                      <span className="block font-mono text-xs text-ink-300">{r.file_name}</span>
                      {r.full_name && (
                        <span className="arabic block truncate text-sm text-ink-100" dir="rtl" lang="ar">
                          {r.full_name}
                        </span>
                      )}
                    </span>
                    <StatusBadge status={r.status} />
                  </Link>
                </li>
              ))}
            </ul>
          )}
          {d.verified_per_day.length > 0 && (
            <div className="mt-4 border-t border-ink-800 pt-3">
              <h3 className="mb-2 text-xs text-ink-500">Verified per day</h3>
              {d.verified_per_day.map((v) => (
                <div key={v.day} className="flex items-center gap-2 text-xs">
                  <span className="w-20 font-mono text-ink-400">{v.day}</span>
                  <div className="h-2 rounded bg-accent-500" style={{ width: `${Math.min(100, (v.n / d.total) * 300)}%` }} />
                  <span className="text-ink-300">{v.n}</span>
                </div>
              ))}
            </div>
          )}
        </Card>
      </div>
    </Page>
  );
}

/** Legacy ground-truth coverage. Legacy data is unverified metadata: it never counts as progress above. */
export function LegacyCoverage({ s, onImported }: { s: LegacySummary; onImported: () => void }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const run = async () => {
    setBusy(true);
    setErr(null);
    try {
      await api.importLegacy();
      onImported();
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Card className="mt-4" data-testid="legacy-coverage">
      <div className="mb-3 flex items-baseline justify-between">
        <h2 className="flex items-center gap-2 text-sm font-medium text-ink-200">
          <ArchiveRestore className="size-4 text-amber-300" /> Legacy ground-truth coverage
          <span className="rounded bg-amber-500/15 px-1.5 text-[10px] font-normal text-amber-200 ring-1 ring-amber-600/40">
            unverified · separate from verified progress
          </span>
        </h2>
        {s.imported && <span className="text-2xl font-semibold text-amber-300">{s.coverage_percent}%</span>}
      </div>
      {!s.imported ? (
        <div className="flex items-center justify-between gap-4 text-sm text-ink-400">
          <span>The legacy file has not been imported yet. A database backup is written first.</span>
          <button
            type="button"
            onClick={() => void run()}
            disabled={busy}
            className="inline-flex items-center gap-2 rounded-md bg-ink-800 px-3 py-1.5 text-ink-100 ring-1 ring-ink-700 hover:bg-ink-700 disabled:opacity-50"
          >
            {busy && <Loader2 className="size-4 animate-spin" />} Import legacy file
          </button>
        </div>
      ) : (
        <>
          <div className="flex h-3 overflow-hidden rounded-full bg-ink-800" role="img" aria-label="Photos with legacy annotations">
            <div className="bg-amber-400" style={{ width: `${s.coverage_percent}%` }} />
          </div>
          <div className="mt-3 grid grid-cols-4 gap-3 text-xs text-ink-400">
            <Link to="/library?legacy=with" className="rounded px-1 hover:bg-ink-800">
              <div className="text-lg font-semibold text-ink-100">{s.photos_with}</div>photos with legacy annotations
            </Link>
            <Link to="/library?legacy=without" className="rounded px-1 hover:bg-ink-800">
              <div className="text-lg font-semibold text-ink-100">{s.photos_without}</div>photos without
            </Link>
            <div>
              <div className="text-lg font-semibold text-ink-100">{s.photos_with_contradictions ?? 0}</div>photos with contradictions
            </div>
            <div>
              <div className="text-lg font-semibold text-ink-100">{s.photos_with_multiple_records ?? 0}</div>photos with several records
            </div>
          </div>
          <p className="mt-3 text-xs text-ink-500">
            {s.records} records ({s.records_matched} matched, {s.records_unmatched} without a photo) from {s.batch?.source_name}. Your decisions:{" "}
            {s.decisions?.accepted ?? 0} accepted, {s.decisions?.edited ?? 0} edited, {s.decisions?.rejected ?? 0} rejected.{" "}
            {s.protected_photos ?? 0} photos are held out with the benchmark and their legacy values are hidden.
          </p>
        </>
      )}
      {err && <p className="mt-2 text-xs text-red-300">{err}</p>}
    </Card>
  );
}

function StatusLabel({ s }: { s: "verified" | "in_progress" | "pending" }) {
  return <>{s === "in_progress" ? "In progress" : s[0].toUpperCase() + s.slice(1)}</>;
}

function Stat({ label, value, icon }: { label: string; value: number; icon: ReactNode }) {
  return (
    <Card>
      <div className="flex items-center justify-between text-xs text-ink-400">
        {label}
        {icon}
      </div>
      <div className="mt-2 text-3xl font-semibold text-ink-100">{value}</div>
    </Card>
  );
}
