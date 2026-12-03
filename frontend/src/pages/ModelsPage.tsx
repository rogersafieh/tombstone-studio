import { useCallback, useEffect, useState } from "react";
import { CheckCircle2, Cpu, Globe, HardDrive, Loader2, Power, PowerOff, ShieldCheck, XCircle } from "lucide-react";
import { api } from "../api";
import { Button, Card, Page } from "../components/Layout";
import { useToast } from "../components/Toast";
import type { AiStatus, Provider } from "../types";

const GB = 1e9;

export function ModelsPage() {
  const toast = useToast();
  const [providers, setProviders] = useState<Provider[] | null>(null);
  const [status, setStatus] = useState<AiStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [verified, setVerified] = useState<Record<string, boolean> | null>(null);

  const refresh = useCallback(async () => {
    try {
      const [p, s] = await Promise.all([api.providers(), api.aiStatus()]);
      setProviders(p);
      setStatus(s);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  useEffect(() => {
    void refresh();
    const t = setInterval(() => void refresh(), 3000);
    return () => clearInterval(t);
  }, [refresh]);

  const act = async (name: string, fn: () => Promise<unknown>, ok: string) => {
    setBusy(name);
    try {
      await fn();
      toast("success", ok);
    } catch (e) {
      toast("error", e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
      void refresh();
    }
  };

  const s = status;
  const state = s?.server.state ?? "stopped";
  const mem = s?.server.memory;

  return (
    <Page title="AI models" subtitle="Local vision-language model for AI-assisted annotation">
      <Card className="mb-4 text-sm leading-relaxed text-ink-400">
        Every AI answer is kept untouched in the separate <code>predictions</code> table. The <b>AI Transcription</b>{" "}
        page can turn answers into <i>drafts</i> (In progress, never Verified); a photo is only ever verified by a
        person. Verified or human-edited annotations are never changed by AI. This page manages the local model only:
        it runs on this computer, with no internet, API key or paid service.
      </Card>
      {error && <Card className="mb-4 text-red-300">{error}</Card>}

      {s && (
        <Card className="mb-4">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <div className="flex items-center gap-2 text-base font-medium text-ink-100">
                <Cpu className="size-5 text-violet-300" /> {s.display_name}
              </div>
              <div className="mt-1 text-xs text-ink-400">
                {s.model.name} · {s.model.quantization} · {s.model.license} · {s.engine.name} {s.engine.version}
              </div>
            </div>
            <span
              className={`rounded-full px-2.5 py-0.5 text-xs ring-1 ${
                !s.installed
                  ? "bg-amber-500/15 text-amber-300 ring-amber-500/40"
                  : state === "ready"
                    ? "bg-accent-500/15 text-accent-300 ring-accent-500/40"
                    : state === "failed"
                      ? "bg-red-500/15 text-red-300 ring-red-500/40"
                      : "bg-ink-800 text-ink-300 ring-ink-700"
              }`}
              data-testid="model-state"
            >
              {!s.installed
                ? "Not installed"
                : state === "ready"
                  ? s.server.busy
                    ? "Loaded · working"
                    : "Loaded"
                  : state === "starting"
                    ? "Loading…"
                    : state === "failed"
                      ? "Failed"
                      : "Not loaded (loads on first use)"}
            </span>
          </div>

          {!s.installed && (
            <div className="mt-3 rounded-md bg-amber-500/10 p-3 text-sm text-amber-100 ring-1 ring-amber-500/30">
              Missing: {s.missing.join(", ")}. Install once (≈{(s.download_bytes / GB).toFixed(1)} GB, every file
              verified by SHA-256):
              <pre className="mt-2 overflow-x-auto rounded bg-ink-950 p-2 font-mono text-xs text-ink-200">
                {s.install_command}
              </pre>
            </div>
          )}

          <dl className="mt-4 grid grid-cols-2 gap-x-6 gap-y-1.5 text-sm md:grid-cols-4">
            <Stat label="Engine RAM (working set)" value={mem ? `${mem.working_set_gb} GB` : "–"} />
            <Stat label="Engine private memory" value={mem ? `${mem.private_gb} GB` : "–"} />
            <Stat
              label="System RAM free"
              value={s.system_memory.free_gb != null ? `${s.system_memory.free_gb} / ${s.system_memory.total_gb} GB` : "–"}
            />
            <Stat label="Model load time" value={s.server.load_seconds != null ? `${s.server.load_seconds} s` : "–"} />
            <Stat label="CPU threads" value={String(s.settings.threads)} />
            <Stat label="Image size sent" value={`${s.settings.max_side}px long side`} />
            <Stat label="Context" value={`${s.settings.context} tokens`} />
            <Stat
              label="Auto-unload when idle"
              value={s.settings.idle_unload_seconds ? `${Math.round(s.settings.idle_unload_seconds / 60)} min` : "never"}
            />
          </dl>

          {s.server.last_error && <p className="mt-3 text-sm text-red-300">Last error: {s.server.last_error}</p>}

          <ul className="mt-4 space-y-1 text-xs text-ink-400">
            {s.files.map((f) => (
              <li key={f.role} className="flex items-center gap-1.5">
                {f.present ? (
                  <CheckCircle2 className="size-3.5 text-accent-400" />
                ) : (
                  <XCircle className="size-3.5 text-amber-400" />
                )}
                <span className="font-mono">{f.name}</span> · {(f.size / GB).toFixed(2)} GB
                {verified && f.role in verified && (
                  <span className={verified[f.role] ? "text-accent-300" : "text-red-300"}>
                    · SHA-256 {verified[f.role] ? "verified" : "MISMATCH"}
                  </span>
                )}
              </li>
            ))}
            <li className="font-mono break-all">{s.engine.path}</li>
          </ul>

          <div className="mt-4 flex flex-wrap gap-2">
            <Button
              variant="primary"
              disabled={!s.installed || state === "ready" || !!busy}
              onClick={() => act("load", api.aiLoad, "Model loaded.")}
            >
              {busy === "load" ? <Loader2 className="size-4 animate-spin" /> : <Power className="size-4" />} Load model
            </Button>
            <Button
              variant="secondary"
              disabled={state !== "ready" || !!busy}
              onClick={() => act("unload", api.aiUnload, "Model unloaded; memory released.")}
            >
              <PowerOff className="size-4" /> Unload
            </Button>
            <Button
              variant="ghost"
              disabled={!s.installed || !!busy}
              onClick={() =>
                act("verify", async () => setVerified(await api.aiVerifyFiles()), "File check finished.")
              }
            >
              {busy === "verify" ? <Loader2 className="size-4 animate-spin" /> : <ShieldCheck className="size-4" />}{" "}
              Verify files
            </Button>
          </div>
        </Card>
      )}

      <h2 className="mb-2 mt-6 text-sm font-medium text-ink-300">All providers</h2>
      <div className="grid grid-cols-3 gap-4">
        {providers?.map((p) => (
          <Card key={p.name}>
            <div className="mb-2 flex items-center justify-between">
              <Cpu className="size-5 text-ink-400" />
              <span
                className={`rounded-full px-2 py-0.5 text-xs ring-1 ${
                  p.available
                    ? "bg-accent-500/15 text-accent-300 ring-accent-500/40"
                    : "bg-ink-800 text-ink-400 ring-ink-700"
                }`}
              >
                {p.available ? "Available" : p.planned ? "Planned" : "Not installed"}
              </span>
            </div>
            <div className="font-medium text-ink-100">{p.display_name}</div>
            <p className="mt-1 text-sm text-ink-400">{p.description}</p>
            <div className="mt-3 flex items-center gap-1.5 text-xs text-ink-500">
              {p.local ? <HardDrive className="size-3.5" /> : <Globe className="size-3.5" />}
              {p.local ? "Runs locally" : "External API"}
            </div>
          </Card>
        ))}
      </div>
    </Page>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-xs text-ink-500">{label}</dt>
      <dd className="text-ink-100 tabular-nums">{value}</dd>
    </div>
  );
}
