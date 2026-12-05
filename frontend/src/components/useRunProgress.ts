import type { RunSummary } from "../api/gen";
import { formatLeft, secondsSince } from "../lib/format";
import { useNow } from "./useNow";

/** Return a run's elapsed seconds (ticking while it runs), rough time left and percent of cases done. */
export function useRunProgress(run: RunSummary) {
  const running = run.status === "running";
  const now = useNow(running);
  return {
    running,
    elapsed: running ? secondsSince(run.started_at, now) : run.duration_seconds,
    left: running ? formatLeft(run.seconds_left) : null,
    percent: run.cases_total ? (run.cases_done / run.cases_total) * 100 : null,
  };
}
