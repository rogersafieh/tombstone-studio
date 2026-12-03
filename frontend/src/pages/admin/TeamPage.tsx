import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { Loader2, ShieldAlert, Trash2, UserPlus, Users } from "lucide-react";
import { admin, api } from "../../api";
import type { AssignResult, AssignmentRow, TeamProgress } from "../../authTypes";
import { ASSIGNMENT_LABEL, ROLE_LABEL } from "../../authTypes";
import { Button, Card, Page } from "../../components/Layout";
import { useToast } from "../../components/Toast";
import { fmtDateTime, parseIdList, timeAgo } from "../../lib/format";
import type { Cemetery } from "../../types";
import { AssignmentChip } from "../AnnotatePage";

const inputCls =
  "rounded-md border border-ink-700 bg-ink-950 px-2.5 py-1.5 text-sm text-ink-100 outline-none focus:border-accent-500";

export function TeamPage() {
  const toast = useToast();
  const [progress, setProgress] = useState<TeamProgress | null>(null);
  const [rows, setRows] = useState<AssignmentRow[] | null>(null);
  const [cemeteries, setCemeteries] = useState<Cemetery[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [filterUser, setFilterUser] = useState<number | "">("");
  const [filterStatus, setFilterStatus] = useState("active");
  const [selected, setSelected] = useState<Set<number>>(new Set());

  const reload = useCallback(() => {
    admin.progress().then(setProgress).catch((e) => setError(e.message));
    admin
      .assignments({ user_id: filterUser === "" ? undefined : filterUser, status: filterStatus, limit: 1000 })
      .then((r) => {
        setRows(r);
        setSelected(new Set());
      })
      .catch((e) => setError(e.message));
  }, [filterUser, filterStatus]);

  useEffect(() => reload(), [reload]);
  useEffect(() => {
    api.cemeteries().then(setCemeteries).catch(() => {});
  }, []);

  const revoke = async () => {
    if (!selected.size) return;
    try {
      const r = await admin.revoke([...selected]);
      toast("success", `${r.revoked} assignment(s) revoked. The annotations themselves are kept.`);
      reload();
    } catch (e) {
      toast("error", e instanceof Error ? e.message : String(e));
    }
  };

  const t = progress?.totals;
  const people = progress?.users.filter((u) => u.active) ?? [];
  const revocable = (rows ?? []).filter((r) => r.status !== "approved" && r.status !== "revoked");

  return (
    <Page title="Team & assignments" subtitle="Who works on which photographs, and how far each person is.">
      {error && <Card className="mb-4 text-red-300">{error}</Card>}
      {!progress && !error && <Loader2 className="size-5 animate-spin text-ink-400" />}

      {t && (
        <div className="grid grid-cols-2 gap-4 lg:grid-cols-6">
          <Mini label="Photographs" value={t.photos} />
          <Mini label="Actively assigned" value={t.actively_assigned} />
          <Mini label="Submitted" value={t.submitted} tone="text-sky-300" />
          <Mini label="Returned" value={t.returned} tone="text-orange-300" />
          <Mini label="Approved" value={t.approved} tone="text-accent-300" />
          <Mini label="Verified (all)" value={t.verified} tone="text-accent-300" />
        </div>
      )}

      {progress && (
        <Card className="mt-4 overflow-x-auto p-0">
          <table className="w-full text-sm">
            <thead className="border-b border-ink-800 text-left text-xs text-ink-500">
              <tr>
                <th className="px-4 py-2.5 font-medium">Person</th>
                <th className="px-2 font-medium">Role</th>
                {(["assigned", "in_progress", "submitted", "returned", "approved"] as const).map((s) => (
                  <th key={s} className="px-2 text-right font-medium">
                    {ASSIGNMENT_LABEL[s]}
                  </th>
                ))}
                <th className="px-2 font-medium">Progress</th>
                <th className="px-4 font-medium">Last activity</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-ink-800">
              {progress.users.map((u) => {
                const c = u.counts;
                return (
                  <tr key={u.user_id} className={u.active ? "" : "opacity-50"}>
                    <td className="px-4 py-2">
                      <button className="text-left hover:underline" onClick={() => setFilterUser(u.user_id)} title="Show this person's assignments">
                        <div className="text-ink-100">{u.display_name}</div>
                        <div className="text-xs text-ink-500">
                          {u.username}
                          {!u.active && " · disabled"}
                        </div>
                      </button>
                    </td>
                    <td className="px-2 text-ink-300">{ROLE_LABEL[u.role]}</td>
                    {(["assigned", "in_progress", "submitted", "returned", "approved"] as const).map((s) => (
                      <td key={s} className={`px-2 text-right font-mono ${c[s] ? "text-ink-100" : "text-ink-600"}`}>
                        {c[s]}
                      </td>
                    ))}
                    <td className="w-40 px-2">
                      {c.total > 0 ? (
                        <div className="flex h-2 overflow-hidden rounded-full bg-ink-800" title={`${c.approved}/${c.total} approved`}>
                          <div className="bg-accent-500" style={{ width: `${(c.approved / c.total) * 100}%` }} />
                          <div className="bg-sky-500" style={{ width: `${(c.submitted / c.total) * 100}%` }} />
                          <div className="bg-amber-400" style={{ width: `${((c.in_progress + c.returned) / c.total) * 100}%` }} />
                        </div>
                      ) : (
                        <span className="text-xs text-ink-600">no work assigned</span>
                      )}
                    </td>
                    <td className="px-4 text-xs text-ink-400" title={fmtDateTime(u.last_activity_at)}>
                      {u.last_activity_at ? `saved ${timeAgo(u.last_activity_at)}` : u.last_login_at ? `signed in ${timeAgo(u.last_login_at)}` : "never signed in"}
                      {u.revisions > 0 && <span className="text-ink-600"> · {u.revisions} saves</span>}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </Card>
      )}

      {progress && <AssignPanel people={people} cemeteries={cemeteries} onDone={reload} />}

      <Card className="mt-4">
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <h2 className="mr-auto text-sm font-medium text-ink-200">Assignments</h2>
          <select aria-label="Filter by person" className={inputCls} value={filterUser} onChange={(e) => setFilterUser(e.target.value ? Number(e.target.value) : "")}>
            <option value="">Everyone</option>
            {progress?.users.map((u) => (
              <option key={u.user_id} value={u.user_id}>
                {u.display_name}
              </option>
            ))}
          </select>
          <select aria-label="Filter by status" className={inputCls} value={filterStatus} onChange={(e) => setFilterStatus(e.target.value)}>
            <option value="active">Active (not approved)</option>
            {(["assigned", "in_progress", "submitted", "returned", "approved", "revoked"] as const).map((s) => (
              <option key={s} value={s}>
                {ASSIGNMENT_LABEL[s]}
              </option>
            ))}
            <option value="">All, including history</option>
          </select>
          <Button variant="danger" disabled={!selected.size} onClick={revoke} title="Take the photographs back; work done so far is kept">
            <Trash2 className="size-4" /> Revoke {selected.size || ""}
          </Button>
        </div>
        {!rows && <Loader2 className="size-5 animate-spin text-ink-400" />}
        {rows && rows.length === 0 && <p className="text-sm text-ink-500">No assignments match.</p>}
        {rows && rows.length > 0 && (
          <div className="max-h-[32rem] overflow-y-auto">
            <table className="w-full text-sm">
              <thead className="sticky top-0 bg-ink-900 text-left text-xs text-ink-500">
                <tr>
                  <th className="w-8 py-2">
                    <input
                      type="checkbox"
                      aria-label="Select all revocable"
                      checked={revocable.length > 0 && revocable.every((r) => selected.has(r.id))}
                      onChange={(e) => setSelected(e.target.checked ? new Set(revocable.map((r) => r.id)) : new Set())}
                    />
                  </th>
                  <th className="font-medium">Photo</th>
                  <th className="font-medium">Assigned to</th>
                  <th className="font-medium">Status</th>
                  <th className="font-medium">Updated</th>
                  <th className="font-medium">Reviewer / note</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-ink-800">
                {rows.map((r) => (
                  <tr key={r.id}>
                    <td className="py-1.5">
                      <input
                        type="checkbox"
                        aria-label={`Select assignment ${r.id}`}
                        disabled={r.status === "approved" || r.status === "revoked"}
                        checked={selected.has(r.id)}
                        onChange={(e) => {
                          const next = new Set(selected);
                          if (e.target.checked) next.add(r.id);
                          else next.delete(r.id);
                          setSelected(next);
                        }}
                      />
                    </td>
                    <td>
                      <Link to={`/annotate/${r.photo_id}`} className="font-mono text-xs text-ink-200 hover:text-accent-300" dir="auto">
                        #{r.photo_id} {r.file_name}
                      </Link>
                      <div className="text-[11px] text-ink-500">{r.cemetery ?? "No cemetery"}</div>
                    </td>
                    <td className="text-ink-300">{r.assignee}</td>
                    <td>
                      <AssignmentChip status={r.status} label={r.status_label} />
                    </td>
                    <td className="text-xs text-ink-400" title={fmtDateTime(r.updated_at)}>
                      {timeAgo(r.updated_at)}
                    </td>
                    <td className="max-w-56 truncate text-xs text-ink-400" dir="auto" title={r.review_note}>
                      {r.reviewer ?? ""}
                      {r.review_note && ` · ${r.review_note}`}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </Page>
  );
}

function Mini({ label, value, tone = "text-ink-100" }: { label: string; value: number; tone?: string }) {
  return (
    <Card className="py-3">
      <div className="text-xs text-ink-400">{label}</div>
      <div className={`mt-1 text-xl font-semibold ${tone}`}>{value}</div>
    </Card>
  );
}

function AssignPanel({
  people,
  cemeteries,
  onDone,
}: {
  people: TeamProgress["users"];
  cemeteries: Cemetery[];
  onDone: () => void;
}) {
  const toast = useToast();
  const [userId, setUserId] = useState<number | "">("");
  const [mode, setMode] = useState<"batch" | "ids">("batch");
  const [count, setCount] = useState(20);
  const [cemeteryId, setCemeteryId] = useState<number | "">("");
  const [onlyPending, setOnlyPending] = useState(true);
  const [idText, setIdText] = useState("");
  const [reassign, setReassign] = useState(false);
  const [available, setAvailable] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<AssignResult | null>(null);
  const target = people.find((p) => p.user_id === userId);
  const parsed = useMemo(() => parseIdList(idText), [idText]);

  useEffect(() => {
    setAvailable(null);
    if (userId === "" || mode !== "batch") return;
    admin
      .assignable(userId, cemeteryId === "" ? null : cemeteryId, onlyPending)
      .then((r) => setAvailable(r.count))
      .catch(() => setAvailable(null));
  }, [userId, cemeteryId, onlyPending, mode]);

  const assign = async () => {
    if (userId === "") return;
    setBusy(true);
    setResult(null);
    try {
      const r =
        mode === "batch"
          ? await admin.assign({ user_id: userId, count, cemetery_id: cemeteryId === "" ? null : cemeteryId, only_pending: onlyPending })
          : await admin.assign({ user_id: userId, photo_ids: parsed.ids, reassign });
      setResult(r);
      toast(r.assigned.length ? "success" : "info", `${r.assigned.length} photograph(s) assigned to ${target?.display_name}.`);
      onDone();
    } catch (e) {
      toast("error", e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card className="mt-4">
      <h2 className="mb-1 flex items-center gap-2 text-sm font-medium text-ink-200">
        <UserPlus className="size-4 text-accent-400" /> Assign photographs
      </h2>
      <p className="mb-3 flex items-start gap-1.5 text-xs text-ink-500">
        <ShieldAlert className="mt-0.5 size-3.5 shrink-0 text-amber-400" />
        Annotators never receive benchmark photographs (draft or frozen, with their same-grave and catalogue siblings),
        verified photographs, or photographs that already carry AI or legacy values. The server skips them and says why.
      </p>
      <div className="flex flex-wrap items-end gap-3 text-sm">
        <label className="flex flex-col gap-1">
          <span className="text-xs text-ink-400">Person</span>
          <select className={inputCls} value={userId} onChange={(e) => setUserId(e.target.value ? Number(e.target.value) : "")}>
            <option value="">Choose…</option>
            {people.map((p) => (
              <option key={p.user_id} value={p.user_id}>
                {p.display_name} ({ROLE_LABEL[p.role]})
              </option>
            ))}
          </select>
        </label>
        <div className="flex rounded-lg bg-ink-950 p-1 ring-1 ring-ink-800">
          {(["batch", "ids"] as const).map((m) => (
            <button
              key={m}
              onClick={() => setMode(m)}
              className={`rounded-md px-3 py-1 text-sm ${mode === m ? "bg-ink-700 text-ink-100" : "text-ink-400 hover:text-ink-200"}`}
            >
              {m === "batch" ? "Next batch" : "Specific photos"}
            </button>
          ))}
        </div>
        {mode === "batch" ? (
          <>
            <label className="flex flex-col gap-1">
              <span className="text-xs text-ink-400">How many</span>
              <input type="number" min={1} max={500} value={count} onChange={(e) => setCount(Math.max(1, Math.min(500, Number(e.target.value) || 1)))} className={`${inputCls} w-24`} />
            </label>
            <label className="flex flex-col gap-1">
              <span className="text-xs text-ink-400">Cemetery</span>
              <select className={inputCls} value={cemeteryId} onChange={(e) => setCemeteryId(e.target.value ? Number(e.target.value) : "")}>
                <option value="">Any cemetery</option>
                {cemeteries.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name ?? "Unassigned"} ({c.photos})
                  </option>
                ))}
              </select>
            </label>
            <label className="flex items-center gap-1.5 pb-2 text-ink-300">
              <input type="checkbox" checked={onlyPending} onChange={(e) => setOnlyPending(e.target.checked)} /> Untouched photos only
            </label>
          </>
        ) : (
          <>
            <label className="flex min-w-64 flex-1 flex-col gap-1">
              <span className="text-xs text-ink-400">Photo numbers (e.g. 12, 15, 40-55)</span>
              <input value={idText} onChange={(e) => setIdText(e.target.value)} className={inputCls} placeholder="12, 15, 40-55" />
            </label>
            <label className="flex items-center gap-1.5 pb-2 text-ink-300" title="Move photos that are assigned to someone else">
              <input type="checkbox" checked={reassign} onChange={(e) => setReassign(e.target.checked)} /> Take over from others
            </label>
          </>
        )}
        <Button
          variant="primary"
          disabled={busy || userId === "" || (mode === "ids" && (!parsed.ids.length || parsed.invalid.length > 0))}
          onClick={assign}
        >
          {busy ? <Loader2 className="size-4 animate-spin" /> : <Users className="size-4" />} Assign
        </Button>
      </div>
      <div className="mt-2 text-xs text-ink-500">
        {mode === "batch" && available !== null && target && (
          <>
            {available} photograph(s) can currently be assigned to {target.display_name}
            {target.role === "annotator" ? " (annotator rules applied)" : ""}.
          </>
        )}
        {mode === "ids" && parsed.invalid.length > 0 && <span className="text-red-400">Not understood: {parsed.invalid.join(", ")}</span>}
        {mode === "ids" && !parsed.invalid.length && parsed.ids.length > 0 && <>{parsed.ids.length} photo number(s).</>}
      </div>
      {result && result.skipped.length > 0 && (
        <details className="mt-3 rounded-md bg-ink-950 p-2 text-xs text-ink-400 ring-1 ring-ink-800" open={result.skipped.length <= 10}>
          <summary className="cursor-pointer text-amber-300">{result.skipped.length} skipped</summary>
          <ul className="mt-1 max-h-40 space-y-0.5 overflow-y-auto">
            {result.skipped.map((s) => (
              <li key={s.photo_id}>
                <span className="font-mono text-ink-300">#{s.photo_id}</span> {s.reason}
              </li>
            ))}
          </ul>
        </details>
      )}
    </Card>
  );
}
