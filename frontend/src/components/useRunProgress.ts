import type { RunSummary } from "../api/gen";
import { formatLeft } from "../lib/format";
import { activeSeconds, casesPercent } from "../lib/runs";
import { useNow } from "./useNow";

/** Return a run's elapsed seconds (ticking while it runs), rough time left and percent of cases done. */
export function useRunProgress(run: RunSummary) {
  const running = run.status === "running";
  const now = useNow(running);
  return {
    running,
    elapsed: running ? activeSeconds(run, now) : run.duration_seconds,
    left: running ? formatLeft(run.seconds_left) : null,
    percent: casesPercent(run),
  };
}
