import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { History, Loader2, Search, ShieldAlert } from "lucide-react";
import { admin } from "../../api";
import type { AdminUser, AuditEntry, PhotoHistory } from "../../authTypes";
import { Button, Card, Page } from "../../components/Layout";
import { fmtDateTime } from "../../lib/format";

const inputCls =
  "rounded-md border border-ink-700 bg-ink-950 px-2.5 py-1.5 text-sm text-ink-100 outline-none focus:border-accent-500";

const GROUPS: { prefix: string; label: string }[] = [
  { prefix: "", label: "All activity" },
  { prefix: "auth.", label: "Sign-ins & passwords" },
  { prefix: "denied", label: "Refused requests" },
  { prefix: "user.", label: "Account changes" },
  { prefix: "assignment.", label: "Assignments" },
  { prefix: "review.", label: "Reviews" },
  { prefix: "backup.", label: "Backups" },
  { prefix: "request", label: "Other changes, exports & downloads" },
];

/** Readable one-line summary for an audit entry. */
function describe(e: AuditEntry): string {
  const d = e.detail ?? {};
  const bits: string[] = [];
  for (const [k, v] of Object.entries(d)) {
    if (v === undefined || v === null || v === "") continue;
    let s: string;
    if (Array.isArray(v)) s = v.length > 8 ? `${v.slice(0, 8).join(", ")}… (${v.length})` : v.join(", ");
    else if (typeof v === "object") s = JSON.stringify(v);
    else s = String(v);
    if (k === "sha256") s = `${s.slice(0, 12)}…`;
    bits.push(`${k.replace(/_/g, " ")}: ${s.length > 160 ? `${s.slice(0, 160)}…` : s}`);
  }
  return bits.join(" · ");
}

export function ActivityPage() {
  const [users, setUsers] = useState<AdminUser[]>([]);
  const [userId, setUserId] = useState<number | "">("");
  const [group, setGroup] = useState("");
  const [entries, setEntries] = useState<AuditEntry[] | null>(null);
  const [next, setNext] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);

  useEffect(() => {
    admin.users().then(setUsers).catch(() => {});
  }, []);

  const load = useCallback(
    async (before?: number) => {
      try {
        const page = await admin.audit({ user_id: userId === "" ? undefined : userId, action: group || undefined, before_id: before, limit: 200 });
        setEntries((cur) => (before && cur ? [...cur, ...page.entries] : page.entries));
        setNext(page.next_before_id);
        setError(null);
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    },
    [userId, group],
  );
  useEffect(() => {
    setEntries(null);
    void load();
  }, [load]);

  return (
    <Page title="Activity log" subtitle="Append-only record of sign-ins, refused requests, account changes, assignments, reviews, exports and backups.">
      <PhotoLookup />
      <Card className="mt-4">
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <select aria-label="Kind of activity" className={inputCls} value={group} onChange={(e) => setGroup(e.target.value)}>
            {GROUPS.map((g) => (
              <option key={g.prefix} value={g.prefix}>
                {g.label}
              </option>
            ))}
          </select>
          <select aria-label="Person" className={inputCls} value={userId} onChange={(e) => setUserId(e.target.value ? Number(e.target.value) : "")}>
            <option value="">Everyone</option>
            {users.map((u) => (
              <option key={u.id} value={u.id}>
                {u.display_name} ({u.username})
              </option>
            ))}
          </select>
          <span className="ml-auto text-xs text-ink-500">Autosaves are recorded per photo (see photo history) rather than here.</span>
        </div>
        {error && <p className="text-sm text-red-300">{error}</p>}
        {!entries && !error && <Loader2 className="size-5 animate-spin text-ink-400" />}
        {entries && entries.length === 0 && <p className="text-sm text-ink-500">No activity recorded.</p>}
        {entries && entries.length > 0 && (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="text-left text-xs text-ink-500">
                <tr>
                  <th className="py-2 font-medium">When</th>
                  <th className="font-medium">Who</th>
                  <th className="font-medium">Action</th>
                  <th className="font-medium">Target</th>
                  <th className="font-medium">Details</th>
                  <th className="font-medium">Address</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-ink-800">
                {entries.map((e) => {
                  const bad = e.action === "denied" || e.action.endsWith("failed") || e.action.endsWith("blocked");
                  return (
                    <tr key={e.id} className="align-top">
                      <td className="py-1.5 pr-3 text-xs whitespace-nowrap text-ink-400">{fmtDateTime(e.at)}</td>
                      <td className="pr-3 text-ink-200">{e.username ?? <span className="text-ink-600">anonymous</span>}</td>
                      <td className={`pr-3 font-mono text-xs ${bad ? "text-red-300" : "text-ink-300"}`}>
                        {bad && <ShieldAlert className="mr-1 inline size-3" />}
                        {e.action}
                        {e.status_code && e.status_code >= 400 ? <span className="text-ink-500"> {e.status_code}</span> : null}
                      </td>
                      <td className="pr-3 font-mono text-xs text-ink-400">
                        {e.target_type === "photo" && e.target_id ? (
                          <Link to={`/annotate/${e.target_id}`} className="hover:text-accent-300">
                            photo #{e.target_id}
                          </Link>
                        ) : (
                          [e.target_type, e.target_id].filter(Boolean).join(" ")
                        )}
                      </td>
                      <td className="max-w-80 pr-3 text-xs break-words text-ink-400" dir="auto">
                        {describe(e)}
                      </td>
                      <td className="font-mono text-[11px] text-ink-500">{e.ip}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        {next && (
          <Button
            variant="secondary"
            className="mt-3"
            disabled={loadingMore}
            onClick={async () => {
              setLoadingMore(true);
              await load(next);
              setLoadingMore(false);
            }}
          >
            {loadingMore && <Loader2 className="size-4 animate-spin" />} Older entries
          </Button>
        )}
      </Card>
    </Page>
  );
}

function PhotoLookup() {
  const [id, setId] = useState("");
  const [history, setHistory] = useState<PhotoHistory | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [shownId, setShownId] = useState<number | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const n = Number(id);
    if (!Number.isInteger(n) || n <= 0) return;
    try {
      setHistory(await admin.photoHistory(n));
      setShownId(n);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <Card>
      <form onSubmit={submit} className="flex flex-wrap items-center gap-2">
        <History className="size-4 text-accent-400" />
        <h2 className="mr-2 text-sm font-medium text-ink-200">Photo history</h2>
        <input value={id} onChange={(e) => setId(e.target.value)} inputMode="numeric" placeholder="Photo number" aria-label="Photo number" className={`${inputCls} w-36`} />
        <Button type="submit" variant="secondary">
          <Search className="size-4" /> Show
        </Button>
        {error && <span className="text-sm text-red-300">{error}</span>}
      </form>
      {history && shownId && (
        <div className="mt-3 grid gap-4 text-xs md:grid-cols-2">
          <div>
            <div className="mb-1 text-ink-300">
              Every saved version of <Link className="text-accent-400 hover:underline" to={`/annotate/${shownId}`}>photo #{shownId}</Link>
            </div>
            {history.revisions.length === 0 ? (
              <p className="text-ink-500">Never edited.</p>
            ) : (
              <ul className="max-h-60 space-y-0.5 overflow-y-auto">
                {history.revisions.map((r) => (
                  <li key={r.version} className="flex gap-2 text-ink-400">
                    <span className="w-8 font-mono text-ink-500">v{r.version}</span>
                    <span className="w-36">{fmtDateTime(r.saved_at)}</span>
                    <span className="text-ink-200">{r.username ?? "before accounts existed"}</span>
                    <span>{r.action ?? "save"}</span>
                    <span className="text-ink-500">→ {r.status}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
          <div>
            <div className="mb-1 text-ink-300">Assignments & decisions</div>
            {history.assignments.length === 0 && history.events.length === 0 && <p className="text-ink-500">None.</p>}
            <ul className="max-h-60 space-y-0.5 overflow-y-auto">
              {history.assignments.map((a) => (
                <li key={`a${a.id}`} className="text-ink-400">
                  <span className="text-ink-200">{a.assignee}</span> · {a.status_label} · assigned {fmtDateTime(a.assigned_at)}
                  {a.reviewer && ` · reviewed by ${a.reviewer}`}
                </li>
              ))}
              {history.events.map((e) => (
                <li key={`e${e.id}`} className="text-ink-400">
                  <span className="w-36">{fmtDateTime(e.at)}</span> <span className="text-ink-200">{e.username}</span>{" "}
                  <span className="font-mono">{e.action}</span>
                </li>
              ))}
            </ul>
          </div>
        </div>
      )}
    </Card>
  );
}
