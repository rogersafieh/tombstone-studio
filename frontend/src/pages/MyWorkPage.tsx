import { useEffect, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { ArrowRight, CheckCircle2, CircleDashed, Inbox, ListTodo, Loader2, MessageSquareWarning, Send } from "lucide-react";
import { imageUrl, work } from "../api";
import { useAuth } from "../auth";
import type { AssignmentState, MyAssignment, MyProgress } from "../authTypes";
import { Card, Page } from "../components/Layout";
import { LANGUAGE_LABEL, langTag } from "../lib/annotation";
import { timeAgo } from "../lib/format";
import type { Language } from "../types";
import { AssignmentChip } from "./AnnotatePage";

const TABS: { key: "open" | "submitted" | "approved" | "all"; label: string; states: AssignmentState[] | null }[] = [
  { key: "open", label: "To do", states: ["returned", "assigned", "in_progress"] },
  { key: "submitted", label: "Submitted", states: ["submitted"] },
  { key: "approved", label: "Approved", states: ["approved"] },
  { key: "all", label: "All", states: null },
];
const ORDER: Record<string, number> = { returned: 0, in_progress: 1, assigned: 2, submitted: 3, approved: 4 };

export function MyWorkPage() {
  const { user } = useAuth();
  const [items, setItems] = useState<MyAssignment[] | null>(null);
  const [progress, setProgress] = useState<MyProgress | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<(typeof TABS)[number]["key"]>("open");

  useEffect(() => {
    Promise.all([work.myAssignments(), work.myProgress()])
      .then(([a, p]) => {
        setItems(a);
        setProgress(p);
      })
      .catch((e) => setError(e.message));
  }, []);

  const c = progress?.counts;
  const states = TABS.find((t) => t.key === tab)!.states;
  const shown = (items ?? [])
    .filter((i) => !states || (i.assignment && states.includes(i.assignment.status)))
    .sort((a, b) => (ORDER[a.assignment?.status ?? ""] ?? 9) - (ORDER[b.assignment?.status ?? ""] ?? 9) || a.position - b.position);
  const pct = c && c.total ? Math.round((c.approved / c.total) * 100) : 0;

  return (
    <Page
      title={`Welcome, ${user?.display_name ?? ""}`}
      subtitle="The photographs assigned to you. Everything you type is saved automatically."
      actions={
        progress?.next_photo_id && (
          <Link
            to={`/annotate/${progress.next_photo_id}`}
            className="inline-flex items-center gap-2 rounded-md bg-accent-600 px-4 py-2 text-sm font-medium text-white hover:bg-accent-500"
          >
            {c && c.in_progress + c.returned > 0 ? "Continue" : "Start"} transcribing <ArrowRight className="size-4" />
          </Link>
        )
      }
    >
      {error && <Card className="text-red-300">{error}</Card>}
      {!items && !error && <Loader2 className="size-5 animate-spin text-ink-400" />}

      {c && (
        <>
          <div className="grid grid-cols-2 gap-4 md:grid-cols-4">
            <Stat label="To do" value={c.open} icon={<ListTodo className="size-4 text-ink-400" />} />
            <Stat label="Returned to you" value={c.returned} icon={<MessageSquareWarning className="size-4 text-orange-400" />} highlight={c.returned > 0} />
            <Stat label="Waiting for review" value={c.submitted} icon={<Send className="size-4 text-sky-400" />} />
            <Stat label="Approved" value={c.approved} icon={<CheckCircle2 className="size-4 text-accent-400" />} />
          </div>
          {c.total > 0 && (
            <Card className="mt-4">
              <div className="mb-2 flex items-baseline justify-between text-sm">
                <span className="text-ink-200">Your progress</span>
                <span className="text-ink-400">
                  {c.approved} of {c.total} approved · <b className="text-accent-300">{pct}%</b>
                </span>
              </div>
              <div className="flex h-2.5 overflow-hidden rounded-full bg-ink-800">
                <div className="bg-accent-500" style={{ width: `${(c.approved / c.total) * 100}%` }} />
                <div className="bg-sky-500" style={{ width: `${(c.submitted / c.total) * 100}%` }} />
                <div className="bg-amber-400" style={{ width: `${((c.in_progress + c.returned) / c.total) * 100}%` }} />
              </div>
            </Card>
          )}
        </>
      )}

      {items && items.length === 0 && (
        <Card className="mt-4 py-12 text-center">
          <Inbox className="mx-auto mb-3 size-8 text-ink-500" />
          <p className="text-ink-300">No photographs are assigned to you yet.</p>
          <p className="mt-1 text-sm text-ink-500">Your project administrator will assign work to you.</p>
        </Card>
      )}

      {items && items.length > 0 && (
        <>
          <div className="mt-6 mb-3 flex rounded-lg bg-ink-900 p-1 ring-1 ring-ink-800 w-fit" role="tablist">
            {TABS.map((t) => {
              const n = (items ?? []).filter((i) => !t.states || (i.assignment && t.states.includes(i.assignment.status))).length;
              return (
                <button
                  key={t.key}
                  role="tab"
                  aria-selected={tab === t.key}
                  onClick={() => setTab(t.key)}
                  className={`rounded-md px-3 py-1.5 text-sm ${tab === t.key ? "bg-ink-700 text-ink-100" : "text-ink-400 hover:text-ink-200"}`}
                >
                  {t.label} <span className="text-ink-500">{n}</span>
                </button>
              );
            })}
          </div>
          {shown.length === 0 && <p className="text-sm text-ink-500">Nothing here.</p>}
          <div className="grid grid-cols-[repeat(auto-fill,minmax(11rem,1fr))] gap-3">
            {shown.map((i) => (
              <Link
                key={i.photo_id}
                to={`/annotate/${i.photo_id}`}
                className="group overflow-hidden rounded-lg border border-ink-800 bg-ink-900 transition hover:border-accent-500/60"
              >
                <div className="relative aspect-[3/4] bg-ink-850">
                  <img src={imageUrl(i.photo_id, "thumb")} alt={`Photo ${i.photo_id}`} loading="lazy" className="size-full object-cover transition group-hover:scale-[1.02]" />
                  {i.assignment && (
                    <span className="absolute top-2 left-2 rounded-full bg-ink-950/85 backdrop-blur">
                      <AssignmentChip status={i.assignment.status} label={i.assignment.status_label} />
                    </span>
                  )}
                  <span className="absolute top-2 right-2 rounded bg-ink-950/80 px-1.5 py-0.5 font-mono text-[10px] text-ink-400">#{i.position}</span>
                  {i.language !== "unset" && (
                    <span className="absolute bottom-2 left-2 rounded bg-ink-950/85 px-1.5 py-0.5 text-[10px] text-ink-200">
                      {LANGUAGE_LABEL[i.language as Language]}
                    </span>
                  )}
                </div>
                <div className="px-2.5 py-2">
                  <div className="truncate text-xs text-ink-400">{i.cemetery ?? "Cemetery not set"}</div>
                  <div className="arabic truncate text-sm text-ink-100" dir="rtl" lang={langTag(i.language as Language)}>
                    {i.full_name || <span className="text-ink-600">—</span>}
                  </div>
                  <div className="flex items-center gap-1 text-[11px] text-ink-500">
                    <CircleDashed className="size-3" /> {i.assignment?.status === "assigned" ? "not started" : `edited ${timeAgo(i.updated_at)}`}
                  </div>
                </div>
              </Link>
            ))}
          </div>
        </>
      )}
    </Page>
  );
}

function Stat({ label, value, icon, highlight }: { label: string; value: number; icon: ReactNode; highlight?: boolean }) {
  return (
    <Card className={highlight ? "ring-1 ring-orange-500/40" : ""}>
      <div className="flex items-center justify-between text-xs text-ink-400">
        {label}
        {icon}
      </div>
      <div className="mt-2 text-2xl font-semibold text-ink-100">{value}</div>
    </Card>
  );
}
