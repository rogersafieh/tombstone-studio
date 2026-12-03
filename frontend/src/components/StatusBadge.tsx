import { CheckCircle2, Circle, CircleDashed } from "lucide-react";
import { STATUS_LABEL } from "../lib/annotation";
import type { Status } from "../types";

const STYLE: Record<Status, string> = {
  pending: "bg-ink-800 text-ink-300 ring-ink-600",
  in_progress: "bg-amber-500/15 text-amber-300 ring-amber-500/40",
  verified: "bg-accent-500/15 text-accent-300 ring-accent-500/40",
};

export function StatusBadge({ status, className = "" }: { status: Status; className?: string }) {
  const Icon = status === "verified" ? CheckCircle2 : status === "in_progress" ? CircleDashed : Circle;
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ring-1 ${STYLE[status]} ${className}`}
    >
      <Icon className="size-3" />
      {STATUS_LABEL[status]}
    </span>
  );
}

export const STATUS_COLOR: Record<Status, string> = {
  pending: "bg-ink-600",
  in_progress: "bg-amber-400",
  verified: "bg-accent-500",
};
