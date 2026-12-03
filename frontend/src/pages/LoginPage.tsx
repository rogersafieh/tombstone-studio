import { useState, type FormEvent, type ReactNode } from "react";
import { AlertTriangle, Eye, EyeOff, KeyRound, Loader2, LockKeyhole, LogIn, ShieldCheck } from "lucide-react";
import { ApiError, auth as authApi } from "../api";
import { useAuth } from "../auth";
import { BrandMark } from "../components/Layout";

const inputCls =
  "w-full rounded-md border border-ink-700 bg-ink-950 px-3 py-2.5 text-sm text-ink-100 outline-none transition placeholder:text-ink-600 focus:border-accent-500 focus:ring-2 focus:ring-accent-500/20";

function errorText(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.status === 429) return e.message;
    return e.message;
  }
  return e instanceof Error ? e.message : String(e);
}

export function PasswordInput({
  id,
  value,
  onChange,
  autoComplete,
  autoFocus,
  label,
}: {
  id: string;
  value: string;
  onChange: (v: string) => void;
  autoComplete: string;
  autoFocus?: boolean;
  label: string;
}) {
  const [show, setShow] = useState(false);
  return (
    <div>
      <label htmlFor={id} className="mb-1.5 block text-xs font-medium text-ink-300">
        {label}
      </label>
      <div className="relative">
        <input
          id={id}
          type={show ? "text" : "password"}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          autoComplete={autoComplete}
          autoFocus={autoFocus}
          required
          className={`${inputCls} pr-10`}
        />
        <button
          type="button"
          onClick={() => setShow((s) => !s)}
          className="absolute top-1/2 right-2 -translate-y-1/2 rounded p-1 text-ink-500 hover:text-ink-200"
          aria-label={show ? "Hide password" : "Show password"}
        >
          {show ? <EyeOff className="size-4" /> : <Eye className="size-4" />}
        </button>
      </div>
    </div>
  );
}

function AuthShell({ children, footer }: { children: ReactNode; footer?: ReactNode }) {
  return (
    <div className="relative grid min-h-full place-items-center overflow-y-auto bg-ink-950 px-4 py-10">
      <div
        aria-hidden
        className="pointer-events-none absolute inset-0 bg-[radial-gradient(ellipse_at_top,rgba(16,185,129,0.10),transparent_60%)]"
      />
      <div className="relative w-full max-w-sm">
        <div className="mb-7 flex flex-col items-center text-center">
          <BrandMark size="lg" />
          <h1 className="mt-4 text-xl font-semibold tracking-tight text-ink-100">Tombstone Studio</h1>
          <p className="mt-1 text-sm text-ink-400">Ground-truth transcription of tombstone inscriptions</p>
        </div>
        <div className="rounded-xl border border-ink-800 bg-ink-900/95 p-6 shadow-2xl shadow-black/40">{children}</div>
        {footer && <div className="mt-5 text-center text-xs leading-relaxed text-ink-500">{footer}</div>}
      </div>
    </div>
  );
}

export function LoginPage() {
  const { login } = useAuth();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(username.trim(), password);
    } catch (err) {
      setError(errorText(err));
      setPassword("");
    } finally {
      setBusy(false);
    }
  };

  return (
    <AuthShell
      footer={
        <>
          Access is by invitation only. Ask your project administrator for an account.
          <br />
          Signed-in sessions end after a period of inactivity.
        </>
      }
    >
      <form onSubmit={submit} className="space-y-4" aria-label="Sign in">
        <div className="flex items-center gap-2 text-sm font-medium text-ink-100">
          <LockKeyhole className="size-4 text-accent-400" /> Sign in
        </div>
        {error && (
          <div role="alert" className="flex gap-2 rounded-md bg-red-950/50 p-2.5 text-sm text-red-200 ring-1 ring-red-800/70">
            <AlertTriangle className="mt-0.5 size-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}
        <div>
          <label htmlFor="username" className="mb-1.5 block text-xs font-medium text-ink-300">
            User name
          </label>
          <input
            id="username"
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            autoComplete="username"
            autoCapitalize="none"
            spellCheck={false}
            autoFocus
            required
            className={inputCls}
          />
        </div>
        <PasswordInput id="password" label="Password" value={password} onChange={setPassword} autoComplete="current-password" />
        <button
          type="submit"
          disabled={busy || !username || !password}
          className="inline-flex w-full items-center justify-center gap-2 rounded-md bg-accent-600 px-4 py-2.5 text-sm font-medium text-white transition hover:bg-accent-500 disabled:cursor-not-allowed disabled:bg-ink-700 disabled:text-ink-400"
        >
          {busy ? <Loader2 className="size-4 animate-spin" /> : <LogIn className="size-4" />} Sign in
        </button>
      </form>
    </AuthShell>
  );
}

/** Shown on top of the page when the session ends mid-work; the page (and any unsaved edits) stay. */
export function ReauthDialog() {
  const { user, login, logout } = useAuth();
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (!user) return null;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(user.username, password);
    } catch (err) {
      setError(errorText(err));
      setPassword("");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-[60] grid place-items-center bg-ink-950/80 p-4 backdrop-blur-sm" role="dialog" aria-modal="true" aria-labelledby="reauth-title">
      <form onSubmit={submit} className="w-full max-w-sm space-y-4 rounded-xl border border-ink-700 bg-ink-900 p-6 shadow-2xl">
        <div>
          <h2 id="reauth-title" className="flex items-center gap-2 text-base font-semibold text-ink-100">
            <KeyRound className="size-4 text-amber-400" /> Your session has ended
          </h2>
          <p className="mt-1 text-sm text-ink-400">
            Sign in again as <b className="text-ink-200">{user.display_name}</b> to continue. Your unsaved changes are kept
            on this page and saved as soon as you are back.
          </p>
        </div>
        {error && (
          <div role="alert" className="rounded-md bg-red-950/50 p-2.5 text-sm text-red-200 ring-1 ring-red-800/70">
            {error}
          </div>
        )}
        <PasswordInput id="reauth-password" label="Password" value={password} onChange={setPassword} autoComplete="current-password" autoFocus />
        <div className="flex gap-2">
          <button
            type="button"
            onClick={() => void logout()}
            className="flex-1 rounded-md px-3 py-2 text-sm text-ink-300 ring-1 ring-ink-700 hover:bg-ink-800"
          >
            Sign out
          </button>
          <button
            type="submit"
            disabled={busy || !password}
            className="inline-flex flex-1 items-center justify-center gap-2 rounded-md bg-accent-600 px-3 py-2 text-sm font-medium text-white hover:bg-accent-500 disabled:bg-ink-700 disabled:text-ink-400"
          >
            {busy && <Loader2 className="size-4 animate-spin" />} Continue
          </button>
        </div>
      </form>
    </div>
  );
}

export function ChangePasswordForm({ forced, onDone }: { forced?: boolean; onDone?: () => void }) {
  const { passwordChanged } = useAuth();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);
  const mismatch = confirm.length > 0 && next !== confirm;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (next !== confirm) return;
    setBusy(true);
    setError(null);
    try {
      await authApi.changePassword(current, next);
      setDone(true);
      setCurrent("");
      setNext("");
      setConfirm("");
      await passwordChanged();
      onDone?.();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} className="space-y-4" aria-label="Change password">
      {forced && (
        <p className="rounded-md bg-amber-500/10 p-2.5 text-sm text-amber-200 ring-1 ring-amber-500/30">
          You signed in with a one-time password. Choose your own password to continue.
        </p>
      )}
      {error && (
        <div role="alert" className="rounded-md bg-red-950/50 p-2.5 text-sm text-red-200 ring-1 ring-red-800/70">
          {error}
        </div>
      )}
      {done && !forced && (
        <p role="status" className="rounded-md bg-accent-500/10 p-2.5 text-sm text-accent-200 ring-1 ring-accent-500/30">
          Password changed. Your other sessions were signed out.
        </p>
      )}
      <PasswordInput id="current-password" label={forced ? "One-time password" : "Current password"} value={current} onChange={setCurrent} autoComplete="current-password" autoFocus={forced} />
      <PasswordInput id="new-password" label="New password" value={next} onChange={setNext} autoComplete="new-password" />
      <PasswordInput id="confirm-password" label="Repeat new password" value={confirm} onChange={setConfirm} autoComplete="new-password" />
      {mismatch && <p className="text-xs text-red-400">The two new passwords differ.</p>}
      <p className="text-xs leading-relaxed text-ink-500">
        At least 10 characters, not containing your user name. A short sentence or several words work well; any script
        (Latin, Arabic, Hebrew) is fine.
      </p>
      <button
        type="submit"
        disabled={busy || !current || next.length < 10 || mismatch}
        className="inline-flex w-full items-center justify-center gap-2 rounded-md bg-accent-600 px-4 py-2.5 text-sm font-medium text-white hover:bg-accent-500 disabled:cursor-not-allowed disabled:bg-ink-700 disabled:text-ink-400"
      >
        {busy ? <Loader2 className="size-4 animate-spin" /> : <ShieldCheck className="size-4" />} Change password
      </button>
    </form>
  );
}

export function ForcedPasswordChangePage() {
  const { logout, user } = useAuth();
  return (
    <AuthShell
      footer={
        <button onClick={() => void logout()} className="text-ink-400 underline-offset-2 hover:text-ink-200 hover:underline">
          Sign out ({user?.username})
        </button>
      }
    >
      <div className="mb-4 flex items-center gap-2 text-sm font-medium text-ink-100">
        <ShieldCheck className="size-4 text-accent-400" /> Choose a new password
      </div>
      <ChangePasswordForm forced />
    </AuthShell>
  );
}
