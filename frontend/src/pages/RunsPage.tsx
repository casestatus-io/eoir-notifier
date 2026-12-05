import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { Calendar, Pause } from "lucide-react";
import { lazy, Suspense, useState } from "react";
import type { RunSummary } from "../api/gen";
import { runsQuery, scheduleQuery, statsQuery, useSetPaused } from "../api/queries";
import { Badge } from "../components/Badge";
import { CancelDialog } from "../components/CancelDialog";
import { EmptyState } from "../components/EmptyState";
import { Meter } from "../components/Meter";
import { PageHead } from "../components/PageHead";
import { Status } from "../components/Status";
import { useRunProgress } from "../components/useRunProgress";
import { formatClock, formatCount, formatDateTime, formatDuration, formatUpcoming, timezoneName } from "../lib/format";
import { displayStatus, isDaily, runBadge, sheetsSummary } from "../lib/runs";

const RunChart = lazy(() => import("./RunChart"));

export function RunsPage() {
  const runs = useQuery(runsQuery());
  const active = runs.data?.active;
  return (
    <div className="flow">
      <PageHead>
        <h1 className="page-title grow">Runs</h1>
        <NextRun />
      </PageHead>
      {active && <ActiveRun run={active} />}
      <RunStats active={active} />
      {runs.isError && !runs.data && <EmptyState>Couldn't load runs.</EmptyState>}
      {runs.data && <RunsTable runs={runs.data.runs} />}
    </div>
  );
}

function NextRun() {
  const schedule = useQuery(scheduleQuery()).data;
  const setPaused = useSetPaused();
  if (!schedule || schedule.paused || !schedule.entries.length) return null;
  const next = schedule.entries
    .map((e) => e.next_run_at)
    .filter((at): at is string => at != null)
    .sort()[0];
  return (
    <>
      <span className="with-icon muted">
        <Calendar className="icon" aria-hidden="true" />
        Next run {formatUpcoming(next)}
      </span>
      <button
        type="button"
        className="btn"
        data-shape="square"
        aria-label="Pause schedule"
        title="Pause schedule"
        disabled={setPaused.isPending}
        onClick={() => setPaused.mutate({ body: { paused: true } })}
      >
        <Pause className="icon" aria-hidden="true" />
      </button>
    </>
  );
}

function ActiveRun({ run }: { run: RunSummary }) {
  const [confirming, setConfirming] = useState(false);
  const status = displayStatus(run);
  const { elapsed, left, percent } = useRunProgress(run);
  return (
    <section className="run-strip cluster tabular" aria-label="Active run">
      <Link to="/runs/$runId" params={{ runId: String(run.id) }} className="run-strip__status" aria-live="polite">
        <Status status={status} />
      </Link>
      {elapsed != null && <span className="run-strip__clock">{formatClock(elapsed)}</span>}
      {left && <span className="muted">{left}</span>}
      <div className="grow run-strip__meter">
        {percent != null && <Meter percent={percent} />}
      </div>
      <span className="muted">
        {formatCount(run.cases_done)}
        {run.cases_total == null ? " cases" : ` of ${formatCount(run.cases_total)} cases`}
      </span>
      {status !== "cancelling" && (
        <button type="button" className="run-strip__cancel" onClick={() => setConfirming(true)}>
          Cancel
        </button>
      )}
      <CancelDialog run={run} open={confirming} onClose={() => setConfirming(false)} />
    </section>
  );
}

function RunStats({ active }: { active: RunSummary | null | undefined }) {
  const stats = useQuery(statsQuery()).data;
  // the live bar of a daily run
  const live = active && isDaily(active) ? active : null;
  return (
    <div className="stats-row">
      <div className="stat">
        <span className="stat__label">Avg daily run, 30 days</span>
        <span className="stat__value">{formatDuration(stats?.average_daily_seconds)}</span>
      </div>
      <Suspense fallback={<div className="chart" />}>
        <RunChart series={stats?.series} liveId={live?.id} liveStartedAt={live?.started_at} />
      </Suspense>
    </div>
  );
}

function RunsTable({ runs }: { runs: RunSummary[] }) {
  if (!runs.length) return <EmptyState>No runs yet.</EmptyState>;
  return (
    <div className="table-scroll">
      <table className="table">
        <thead>
          <tr>
            <th>Status</th>
            <th>Started ({timezoneName()})</th>
            <th className="numeric">Duration</th>
            <th className="numeric">Cases</th>
            <th className="numeric">Sheets</th>
          </tr>
        </thead>
        <tbody>
          {runs.map((run) => {
            const badge = runBadge(run);
            const sheets = sheetsSummary(run);
            return (
              <tr key={run.id}>
                <td>
                  <Link to="/runs/$runId" params={{ runId: String(run.id) }} className="table__link">
                    <Status status={displayStatus(run)} />
                  </Link>
                  {badge && <Badge>{badge}</Badge>}
                </td>
                <td>
                  <Link to="/runs/$runId" params={{ runId: String(run.id) }} className="table__link">
                    {formatDateTime(run.started_at ?? run.created_at)}
                  </Link>
                </td>
                <td className="numeric" data-muted={run.duration_seconds == null || undefined}>
                  {formatDuration(run.duration_seconds)}
                </td>
                <td className="numeric">{formatCount(run.cases_done)}</td>
                <td className="numeric" data-tone={sheets.failed ? "danger" : undefined}>
                  {sheets.text}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
