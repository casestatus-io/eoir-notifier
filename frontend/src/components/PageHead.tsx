import { useQuery } from "@tanstack/react-query";
import { Play } from "lucide-react";
import type { ReactNode } from "react";
import { scheduleQuery, useSetPaused } from "../api/queries";

/** Render the paused-schedule banner when scheduled runs are paused, then a page's heading row under its `back` link. */
export function PageHead({ back, children }: { back?: ReactNode; children: ReactNode }) {
  const head = <div className="page-head cluster">{children}</div>;
  return (
    <>
      <PausedBanner />
      {back ? (
        <div className="flow" data-space="small">
          {back}
          {head}
        </div>
      ) : (
        head
      )}
    </>
  );
}

function PausedBanner() {
  const paused = useQuery({ ...scheduleQuery(), select: (s) => s.paused }).data;
  const setPaused = useSetPaused();
  if (!paused) return null;
  return (
    <div className="banner cluster" role="status">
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
