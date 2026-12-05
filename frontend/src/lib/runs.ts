import type {
  Mode,
  RunPoint,
  RunStatus,
  RunSummary,
  SheetState,
} from "../api/gen";
import { formatCount } from "./format";

const APP_NAME = "EOIR Notifier Admin";

export const MODE_LABELS: Record<Mode, string> = {
  normal: "Normal",
  dry_run: "Dry run",
  silent: "Silent",
};

export type DisplayStatus = RunStatus | "cancelling";

export const STATUS_LABELS: Record<DisplayStatus | SheetState, string> = {
  queued: "Queued",
  pending: "Pending",
  running: "Running",
  completed: "Done",
  done: "Done",
  failed: "Failed",
  skipped: "Skipped",
  cancelled: "Cancelled",
  cancelling: "Cancelling…",
};

export function isActive(status: RunStatus): boolean {
  return status === "queued" || status === "running";
}

export function isDaily(run: Pick<RunPoint, "trigger" | "mode">): boolean {
  return run.trigger === "schedule" && run.mode === "normal";
}

/** Return the status to show: an active run with a cancel request shows as cancelling. */
export function displayStatus(
  run: Pick<RunSummary, "status" | "cancel_requested">,
): DisplayStatus {
  return isActive(run.status) && run.cancel_requested
    ? "cancelling"
    : run.status;
}

/** Return the run's one badge: its mode when not normal, else "Manual" for a manual run. */
export function runBadge(
  run: Pick<RunSummary, "mode" | "trigger">,
): string | null {
  if (run.mode !== "normal") return MODE_LABELS[run.mode];
  return run.trigger === "manual" ? "Manual" : null;
}

/** Return the percent of cases done, or null while the total is unknown. */
export function casesPercent(item: { cases_done: number; cases_total?: number | null }): number | null {
  return item.cases_total ? (item.cases_done / item.cases_total) * 100 : null;
}

function finishedSheets(run: RunSummary): number {
  return run.n_done + run.n_failed + run.n_skipped + run.n_cancelled;
}

/** Return sheets that won't start if the run is cancelled now. */
export function sheetsLeft(run: RunSummary): number {
  const left = run.n_sheets - finishedSheets(run);
  return run.status === "running" ? Math.max(left - 1, 0) : left;
}

/** Summarize a run's sheets for the history table: "6", "4 of 6", "2 of 6 failed". */
export function sheetsSummary(run: RunSummary): {
  text: string;
  failed: boolean;
} {
  const total = formatCount(run.n_sheets);
  if (isActive(run.status))
    return {
      text: `${formatCount(finishedSheets(run))} of ${total}`,
      failed: false,
    };
  if (run.n_failed)
    return {
      text: `${formatCount(run.n_failed)} of ${total} failed`,
      failed: true,
    };
  if (run.n_done === run.n_sheets) return { text: total, failed: false };
  return { text: `${formatCount(run.n_done)} of ${total}`, failed: false };
}

/** Return the tab title, carrying the active run's status, such as "Running 4/6". */
export function tabTitle(active: RunSummary | null | undefined): string {
  if (!active) return APP_NAME;
  const status = displayStatus(active);
  const progress =
    status === "running" && active.n_sheets
      ? ` ${finishedSheets(active)}/${active.n_sheets}`
      : "";
  return `${STATUS_LABELS[status].replace("…", "")}${progress} - ${APP_NAME}`;
}

/** Describe a run's failure outside any sheet. */
export function runErrorLabel(errorType: string): string {
  return errorType === "TaskDied" ? "The worker stopped" : errorType;
}
