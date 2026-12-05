import { Ban, CircleCheck, CircleMinus, CircleX, Clock, LoaderCircle, type LucideIcon } from "lucide-react";
import type { SheetState } from "../api/gen";
import { type DisplayStatus, STATUS_LABELS } from "../lib/runs";

type AnyStatus = DisplayStatus | SheetState;

const ICONS: Record<AnyStatus, LucideIcon> = {
  queued: Clock,
  pending: Clock,
  running: LoaderCircle,
  completed: CircleCheck,
  done: CircleCheck,
  failed: CircleX,
  cancelled: Ban,
  cancelling: Ban,
  skipped: CircleMinus,
};

/** Show a status as an icon and one word; only Running animates. */
export function Status({ status, label, title }: { status: AnyStatus; label?: string; title?: string }) {
  const Icon = ICONS[status];
  return (
    <span className="status with-icon" data-status={status} title={title}>
      <Icon className="icon" aria-hidden="true" />
      {label ?? STATUS_LABELS[status]}
    </span>
  );
}
