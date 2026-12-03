import { useEffect, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { CheckCircle2, Inbox, Loader2, MessageSquareWarning, Send } from "lucide-react";
import { imageUrl, work } from "../api";
import { useAuth } from "../auth";
import type { AssignmentRow, ReviewQueue } from "../authTypes";
import { Card, Page } from "../components/Layout";
import { fmtDateTime, timeAgo } from "../lib/format";

export function ReviewPage() {
  const { user } = useAuth();
  const [q, setQ] = useState<ReviewQueue | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    work.queue().then(setQ).catch((e) => setError(e.message));
  }, []);

  return (
    <Page
      title="Review"
      subtitle="Submitted transcriptions waiting for a second person. Approving verifies the ground truth; you cannot approve your own work."
    >
      {error && <Card className="text-red-300">{error}</Card>}
      {!q && !error && <Loader2 className="size-5 animate-spin text-ink-400" />}
      {q && (
        <div className="space-y-6">
          <Section
            title="Waiting for review"
            icon={<Send className="size-4 text-sky-400" />}
            rows={q.submitted}
            empty="Nothing is waiting for review."
            when={(r) => `submitted ${timeAgo(r.submitted_at)}`}
            mine={user?.id}
          />
          <Section
            title="Returned for correction"
            icon={<MessageSquareWarning className="size-4 text-orange-400" />}
            rows={q.returned}
            empty="No open corrections."
            when={(r) => `returned ${timeAgo(r.reviewed_at)} by ${r.reviewer ?? "?"}`}
            note
          />
          <Section
            title="Recently approved"
            icon={<CheckCircle2 className="size-4 text-accent-400" />}
            rows={q.recently_approved}
            empty="Nothing approved yet."
            when={(r) => `approved ${fmtDateTime(r.reviewed_at)} by ${r.reviewer ?? "?"}`}
          />
        </div>
      )}
    </Page>
  );
}

function Section({
  title,
  icon,
  rows,
  empty,
  when,
  note,
  mine,
}: {
  title: string;
  icon: ReactNode;
  rows: AssignmentRow[];
  empty: string;
  when: (r: AssignmentRow) => string;
  note?: boolean;
  mine?: number;
}) {
  return (
    <Card>
      <h2 className="mb-3 flex items-center gap-2 text-sm font-medium text-ink-200">
        {icon} {title} <span className="text-ink-500">{rows.length}</span>
      </h2>
      {rows.length === 0 ? (
        <p className="flex items-center gap-2 text-sm text-ink-500">
          <Inbox className="size-4" /> {empty}
        </p>
      ) : (
        <ul className="divide-y divide-ink-800">
          {rows.map((r) => (
            <li key={r.id}>
              <Link to={`/annotate/${r.photo_id}`} className="flex items-center gap-3 rounded px-1 py-2 hover:bg-ink-800">
                <img src={imageUrl(r.photo_id, "thumb")} alt="" loading="lazy" className="size-12 shrink-0 rounded object-cover ring-1 ring-ink-700" />
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2 text-sm">
                    <span className="truncate font-mono text-ink-200" dir="auto">
                      {r.file_name}
                    </span>
                    <span className="text-xs text-ink-500">#{r.photo_id}</span>
                  </div>
                  <div className="truncate text-xs text-ink-400">
                    {r.cemetery ?? "No cemetery"} · <b className="font-medium text-ink-300">{r.assignee}</b> · {when(r)}
                  </div>
                  {note && r.review_note && (
                    <div className="mt-0.5 truncate text-xs text-orange-300" dir="auto">
                      “{r.review_note}”
                    </div>
                  )}
                </div>
                {mine !== undefined && r.user_id === mine && (
                  <span className="rounded bg-ink-800 px-1.5 py-0.5 text-[11px] text-ink-400" title="Someone else must review your own work">
                    your submission
                  </span>
                )}
              </Link>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
