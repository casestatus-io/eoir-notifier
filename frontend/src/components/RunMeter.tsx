import { formatDurationPrecise } from "../lib/format";
import { Meter } from "./Meter";
import type { useRunProgress } from "./useRunProgress";

/** Show a running run's bar with elapsed time under its start and time left under its end. */
export function RunMeter({ progress }: { progress: ReturnType<typeof useRunProgress> }) {
  const { running, percent, elapsed, left } = progress;
  if (!running) return null;
  return (
    <div className="flow" data-space="small">
      {percent != null && <Meter percent={percent} />}
      <div className="cluster small muted" data-justify="between">
        <span>{elapsed != null && `${formatDurationPrecise(elapsed)} elapsed`}</span>
        <span>{left}</span>
      </div>
    </div>
  );
}
