import { useQuery } from "@tanstack/react-query";
import { Pause, Play } from "lucide-react";
import type { ReactNode } from "react";
import { scheduleQuery, useSetPaused } from "../api/queries";

/** Render a page's heading row, then the paused-schedule banner when scheduled runs are paused. */
export function PageHead({ children }: { children: ReactNode }) {
  return (
    <>
      <div className="page-head cluster">{children}</div>
      <PausedBanner />
    </>
  );
}

function PausedBanner() {
  const paused = useQuery({ ...scheduleQuery(), select: (s) => s.paused }).data;
  const setPaused = useSetPaused();
  if (!paused) return null;
  return (
    <div className="banner cluster" role="status">
      <Pause className="icon" aria-hidden="true" />
      <span className="banner__text">
        <strong>Schedule paused.</strong> Scheduled runs won't start. Manual runs still work.
      </span>
      <button
        type="button"
        className="btn"
        disabled={setPaused.isPending}
        onClick={() => setPaused.mutate({ body: { paused: false } })}
      >
        <Play className="icon" aria-hidden="true" />
        Resume
      </button>
    </div>
  );
}
