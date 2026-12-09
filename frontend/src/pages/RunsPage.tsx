import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { Calendar, CalendarClock, RefreshCw } from "lucide-react";
import { lazy, Suspense, useState } from "react";
import type { RunSummary } from "../api/gen";
import { runsQuery, scheduleQuery, statsQuery, useRefreshCounts } from "../api/queries";
import { Badge } from "../components/Badge";
import { CancelDialog } from "../components/CancelDialog";
import { EmptyState } from "../components/EmptyState";
import { PercentMeter } from "../components/Meter";
import { NewRunButton } from "../components/NewRunDialog";
import { PageHead } from "../components/PageHead";
import { RunMeter } from "../components/RunMeter";
import { Status } from "../components/Status";
import { useRunProgress } from "../components/useRunProgress";
import { formatCount, formatDateTime, formatDuration, formatPercent, formatUpcoming, timezoneName, unit } from "../lib/format";
import { casesPercent, displayStatus, isDaily, runBadge, sheetsSummary } from "../lib/runs";

const RunChart = lazy(() => import("./RunChart"));

export function RunsPage() {
  const runs = useQuery(runsQuery());
  const active = runs.data?.active;
  const empty = runs.data != null && !active && !runs.data.runs.length;
  return (
    <div className="flow">
      <PageHead>
        <h1 className="page-title grow">Runs</h1>
        {!empty && <NextRun />}
      </PageHead>
      {active && <ActiveRun run={active} />}
      {!empty && <RunStats active={active} />}
      {runs.isError && !runs.data && <EmptyState>Couldn't load runs.</EmptyState>}
      {empty ? <NoRuns /> : runs.data && <RunsTable runs={runs.data.runs} />}
    </div>
  );
}

function useNextRun(): string | null {
  const schedule = useQuery(scheduleQuery()).data;
  if (!schedule || schedule.paused) return null;
  const next = schedule.entries
    .map((e) => e.next_run_at)
    .filter((at): at is string => at != null)
    .sort()[0];
  return next ? formatUpcoming(next) : null;
}

function NextRun() {
  const next = useNextRun();
  if (!next) return null;
  return (
    <span className="with-icon muted">
      <Calendar className="icon" aria-hidden="true" />
      Next run {next}
    </span>
  );
}

function NoRuns() {
  const next = useNextRun();
  return (
    <EmptyState
      icon={<CalendarClock className="icon" data-size="xlarge" aria-hidden="true" />}
      title="No runs yet"
      action={<NewRunButton />}
    >
      {next ? `The first scheduled run starts ${next}.` : "No runs are scheduled."}
    </EmptyState>
  );
}

function ActiveRun({ run }: { run: RunSummary }) {
  const [confirming, setConfirming] = useState(false);
  const status = displayStatus(run);
  const progress = useRunProgress(run);
  const { percent } = progress;
  return (
    <section className="run-strip flow tabular" data-space="small" aria-label="Active run">
      <div className="cluster">
        <Link to="/runs/$runId" params={{ runId: String(run.id) }} className="run-strip__status" aria-live="polite">
          <Status status={status} />
        </Link>
        {percent != null && <span className="strong">{formatPercent(percent)}</span>}
        <span className="muted grow">
          {formatCount(run.cases_done)}
          {run.cases_total == null ? " cases" : ` of ${formatCount(run.cases_total)} cases`}
        </span>
        {status !== "cancelling" && (
          <button type="button" className="btn" data-variant="ghost" onClick={() => setConfirming(true)}>
            Cancel
          </button>
        )}
      </div>
      <RunMeter progress={progress} />
      <CancelDialog run={run} open={confirming} onClose={() => setConfirming(false)} />
    </section>
  );
}

function RunStats({ active }: { active: RunSummary | null | undefined }) {
  const stats = useQuery(statsQuery()).data;
  const refresh = useRefreshCounts();
  // the live bar of a scheduled run
  const live = active && isDaily(active) ? active : null;
  return (
    <div className="stats-row">
      <div className="stat">
        <span className="stat__label with-icon" data-space="small">
          Total cases
          <button
            type="button"
            className="stat__action"
            aria-label="Refresh counts"
            disabled={refresh.isPending}
            aria-busy={refresh.isPending}
            onClick={() => refresh.mutate({})}
          >
            <RefreshCw className="icon" data-size="small" data-spin={refresh.isPending || undefined} aria-hidden="true" />
          </button>
        </span>
        <span className="stat__value">{formatCount(stats?.total_cases)}</span>
        {stats?.unique_cases != null && stats.unique_cases !== stats.total_cases && (
          <span className="stat__note">{formatCount(stats.unique_cases)} unique</span>
        )}
      </div>
      {stats?.average_daily_seconds != null && (
        <div className="stat">
          <span className="stat__label">Avg scheduled run, 30 days</span>
          <span className="stat__value">{formatDuration(stats.average_daily_seconds)}</span>
        </div>
      )}
      <Suspense fallback={<div className="chart" />}>
        <RunChart series={stats?.series} live={live} />
      </Suspense>
    </div>
  );
}

function RunsTable({ runs }: { runs: RunSummary[] }) {
  return (
    <div className="table-scroll bleed">
      <table className="table" data-narrow="runs">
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
            const percent = run.status === "running" ? casesPercent(run) : null;
            return (
              <tr key={run.id}>
                <td>
                  <Status status={displayStatus(run)} />
                  {badge && <Badge>{badge}</Badge>}
                </td>
                <td>
                  <Link to="/runs/$runId" params={{ runId: String(run.id) }} className="table__link">
                    {formatDateTime(run.started_at ?? run.created_at)}
                  </Link>
                </td>
                {percent == null ? (
                  <td className="numeric" data-muted={run.duration_seconds == null || undefined}>
                    {formatDuration(run.duration_seconds)}
                  </td>
                ) : (
                  <td className="numeric">
                    <PercentMeter percent={percent} />
                  </td>
                )}
                <td className="numeric">
                  {formatCount(run.cases_done)}
                  <span className="unit"> {unit(run.cases_done, "case")}</span>
                </td>
                <td className="numeric" data-tone={sheets.failed ? "danger" : undefined}>
                  {sheets.text}
                  {!sheets.failed && <span className="unit"> {unit(run.n_sheets, "sheet")}</span>}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
