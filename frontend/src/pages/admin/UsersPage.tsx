import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Check, ClipboardCopy, KeyRound, Loader2, LogOut, Power, UserPlus } from "lucide-react";
import { admin } from "../../api";
import { useAuth } from "../../auth";
import type { AdminUser, Role } from "../../authTypes";
import { ROLE_LABEL } from "../../authTypes";
import { Button, Card, Page } from "../../components/Layout";
import { useToast } from "../../components/Toast";
import { fmtDateTime, timeAgo } from "../../lib/format";

const inputCls =
  "rounded-md border border-ink-700 bg-ink-950 px-2.5 py-1.5 text-sm text-ink-100 outline-none focus:border-accent-500";

const ROLE_HELP: Record<Role, string> = {
  admin: "Everything, including accounts, assignments, imports, exports and backups.",
  researcher: "All research data (library, AI, benchmark, legacy, export) and reviewing; no account management.",
  annotator: "Only the photographs assigned to them. No AI output, legacy data, benchmark, file names or exports.",
};

export function UsersPage() {
  const toast = useToast();
  const { user: me } = useAuth();
  const [users, setUsers] = useState<AdminUser[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [secret, setSecret] = useState<{ username: string; password: string } | null>(null);

  const reload = useCallback(() => {
    admin.users().then(setUsers).catch((e) => setError(e.message));
  }, []);
  useEffect(() => reload(), [reload]);

  const act = async (fn: () => Promise<unknown>, ok: string) => {
    try {
      await fn();
      toast("success", ok);
      reload();
    } catch (e) {
      toast("error", e instanceof Error ? e.message : String(e));
    }
  };

  return (
    <Page title="Accounts" subtitle="There is no public registration: every account is created here by an administrator.">
      {secret && <OneTimePassword {...secret} onClose={() => setSecret(null)} />}
      <CreateUser
        onCreated={(u, pw) => {
          if (pw) setSecret({ username: u.username, password: pw });
          reload();
        }}
      />
      {error && <Card className="mt-4 text-red-300">{error}</Card>}
      {!users && !error && <Loader2 className="mt-4 size-5 animate-spin text-ink-400" />}
      {users && (
        <Card className="mt-4 overflow-x-auto p-0">
          <table className="w-full text-sm">
            <thead className="border-b border-ink-800 text-left text-xs text-ink-500">
              <tr>
                <th className="px-4 py-2.5 font-medium">Account</th>
                <th className="px-2 font-medium">Role</th>
                <th className="px-2 font-medium">Status</th>
                <th className="px-2 font-medium">Last sign-in</th>
                <th className="px-2 text-right font-medium">Open work</th>
                <th className="px-4 text-right font-medium">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-ink-800">
              {users.map((u) => {
                const self = u.id === me?.id;
                return (
                  <tr key={u.id} className={u.active ? "" : "opacity-60"}>
                    <td className="px-4 py-2.5">
                      <DisplayName user={u} onSave={(name) => act(() => admin.updateUser(u.id, { display_name: name }), "Name updated.")} />
                      <div className="text-xs text-ink-500">
                        {u.username}
                        {self && " · you"} · created {fmtDateTime(u.created_at)}
                        {u.created_by ? ` by ${u.created_by}` : ""}
                      </div>
                    </td>
                    <td className="px-2">
                      <select
                        aria-label={`Role of ${u.username}`}
                        className={inputCls}
                        value={u.role}
                        disabled={self}
                        title={self ? "You cannot change your own role" : ROLE_HELP[u.role]}
                        onChange={(e) => act(() => admin.updateUser(u.id, { role: e.target.value as Role }), "Role changed; their sessions were signed out.")}
                      >
                        {(Object.keys(ROLE_LABEL) as Role[]).map((r) => (
                          <option key={r} value={r}>
                            {ROLE_LABEL[r]}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td className="px-2 text-xs">
                      {u.active ? <span className="text-accent-300">Active</span> : <span className="text-red-300">Disabled</span>}
                      {u.must_change_password && <div className="text-amber-300">one-time password pending</div>}
                      {!!u.active_sessions && <div className="text-ink-500">{u.active_sessions} session(s)</div>}
                    </td>
                    <td className="px-2 text-xs text-ink-400" title={fmtDateTime(u.last_login_at)}>
                      {timeAgo(u.last_login_at)}
                    </td>
                    <td className="px-2 text-right font-mono text-ink-300">{u.counts?.open ?? 0}</td>
                    <td className="px-4">
                      <div className="flex justify-end gap-1">
                        <Button
                          variant="ghost"
                          className="px-2"
                          title="Reset password: issues a new one-time password and signs them out"
                          onClick={async () => {
                            try {
                              const r = await admin.resetPassword(u.id);
                              setSecret({ username: u.username, password: r.temporary_password });
                              reload();
                            } catch (e) {
                              toast("error", e instanceof Error ? e.message : String(e));
                            }
                          }}
                        >
                          <KeyRound className="size-4" />
                        </Button>
                        <Button
                          variant="ghost"
                          className="px-2"
                          title="Sign out everywhere"
                          disabled={!u.active_sessions}
                          onClick={() => act(() => admin.revokeSessions(u.id), `${u.username} was signed out.`)}
                        >
                          <LogOut className="size-4" />
                        </Button>
                        <Button
                          variant={u.active ? "ghost" : "secondary"}
                          className="px-2"
                          disabled={self}
                          title={self ? "You cannot disable yourself" : u.active ? "Disable account (keeps all their work)" : "Enable account"}
                          onClick={() => act(() => admin.updateUser(u.id, { active: !u.active }), u.active ? `${u.username} disabled.` : `${u.username} enabled.`)}
                        >
                          <Power className={`size-4 ${u.active ? "text-red-300" : "text-accent-300"}`} />
                        </Button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </Card>
      )}
      <Card className="mt-4 text-xs leading-relaxed text-ink-400">
        <h2 className="mb-2 text-sm font-medium text-ink-200">Roles</h2>
        <dl className="grid grid-cols-[8rem_1fr] gap-y-1">
          {(Object.keys(ROLE_LABEL) as Role[]).map((r) => (
            <div key={r} className="contents">
              <dt className="text-ink-200">{ROLE_LABEL[r]}</dt>
              <dd>{ROLE_HELP[r]}</dd>
            </div>
          ))}
        </dl>
        <p className="mt-3">
          Accounts are never deleted, so the authorship of every transcription and decision stays traceable. Disable an
          account instead; that signs the person out immediately.
        </p>
      </Card>
    </Page>
  );
}

function DisplayName({ user, onSave }: { user: AdminUser; onSave: (name: string) => void }) {
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(user.display_name);
  if (!editing)
    return (
      <button className="text-left text-ink-100 hover:underline" onClick={() => setEditing(true)} title="Rename">
        {user.display_name}
      </button>
    );
  return (
    <form
      className="flex gap-1"
      onSubmit={(e) => {
        e.preventDefault();
        setEditing(false);
        if (name.trim() && name.trim() !== user.display_name) onSave(name.trim());
      }}
    >
      <input autoFocus value={name} onChange={(e) => setName(e.target.value)} className={`${inputCls} py-0.5`} dir="auto" aria-label="Display name" />
      <button type="submit" className="rounded px-1.5 text-accent-400 hover:bg-ink-800" aria-label="Save name">
        <Check className="size-4" />
      </button>
    </form>
  );
}

function CreateUser({ onCreated }: { onCreated: (u: AdminUser, password: string | null) => void }) {
  const toast = useToast();
  const [username, setUsername] = useState("");
  const [name, setName] = useState("");
  const [role, setRole] = useState<Role>("annotator");
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      const r = await admin.createUser({ username: username.trim(), display_name: name.trim(), role });
      toast("success", `Account ${r.user.username} created.`);
      setUsername("");
      setName("");
      onCreated(r.user, r.temporary_password);
    } catch (err) {
      toast("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card>
      <h2 className="mb-3 flex items-center gap-2 text-sm font-medium text-ink-200">
        <UserPlus className="size-4 text-accent-400" /> New account
      </h2>
      <form onSubmit={submit} className="flex flex-wrap items-end gap-3">
        <label className="flex flex-col gap-1">
          <span className="text-xs text-ink-400">User name (for signing in)</span>
          <input
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            required
            minLength={2}
            maxLength={40}
            pattern="[A-Za-z0-9._\-]+"
            title="Letters, digits, dot, underscore and hyphen"
            autoCapitalize="none"
            spellCheck={false}
            className={inputCls}
          />
        </label>
        <label className="flex flex-1 flex-col gap-1">
          <span className="text-xs text-ink-400">Full name (shown in the app)</span>
          <input value={name} onChange={(e) => setName(e.target.value)} maxLength={120} dir="auto" className={inputCls} />
        </label>
        <label className="flex flex-col gap-1">
          <span className="text-xs text-ink-400">Role</span>
          <select className={inputCls} value={role} onChange={(e) => setRole(e.target.value as Role)}>
            {(Object.keys(ROLE_LABEL) as Role[]).map((r) => (
              <option key={r} value={r}>
                {ROLE_LABEL[r]}
              </option>
            ))}
          </select>
        </label>
        <Button type="submit" variant="primary" disabled={busy || username.trim().length < 2}>
          {busy ? <Loader2 className="size-4 animate-spin" /> : <UserPlus className="size-4" />} Create
        </Button>
      </form>
      <p className="mt-2 text-xs text-ink-500">
        A one-time password is generated and shown once. Give it to the person through a private channel; they must
        choose their own password at the first sign-in.
      </p>
    </Card>
  );
}

function OneTimePassword({ username, password, onClose }: { username: string; password: string; onClose: () => void }) {
  const [copied, setCopied] = useState(false);
  return (
    <Card className="mb-4 ring-1 ring-amber-500/40" role="alert">
      <div className="flex flex-wrap items-center gap-3">
        <KeyRound className="size-5 text-amber-400" />
        <div className="min-w-0 flex-1">
          <div className="text-sm text-ink-100">
            One-time password for <b>{username}</b>
          </div>
          <div className="text-xs text-ink-400">Shown only now. It is stored only as a hash and must be changed at the first sign-in.</div>
        </div>
        <code className="rounded bg-ink-950 px-3 py-1.5 font-mono text-base tracking-wider text-amber-200 ring-1 ring-ink-700 select-all">{password}</code>
        <Button
          variant="secondary"
          onClick={async () => {
            try {
              await navigator.clipboard.writeText(password);
              setCopied(true);
            } catch {
              /* clipboard blocked: the text is selectable */
            }
          }}
        >
          {copied ? <Check className="size-4" /> : <ClipboardCopy className="size-4" />} {copied ? "Copied" : "Copy"}
        </Button>
        <Button variant="ghost" onClick={onClose}>
          Done
        </Button>
      </div>
    </Card>
  );
}
