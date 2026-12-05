import { useQuery } from "@tanstack/react-query";
import { getRouteApi, Link } from "@tanstack/react-router";
import { ArrowLeft, RotateCcw } from "lucide-react";
import { useState } from "react";
import type { RunDetail, SheetRunView } from "../api/gen";
import { runQuery, useRetryFailed, useRetrySheet, useRunBlocked } from "../api/queries";
import { Badge } from "../components/Badge";
import { CancelDialog } from "../components/CancelDialog";
import { EmptyState } from "../components/EmptyState";
import { MutationError } from "../components/MutationError";
import { PageHead } from "../components/PageHead";
import { RunMeter } from "../components/RunMeter";
import { SheetLink } from "../components/SheetLink";
import { Status } from "../components/Status";
import { useRunProgress } from "../components/useRunProgress";
import {
  DASH,
  formatCount,
  formatDateTime,
  formatDuration,
  formatDurationPrecise,
  formatLeft,
  formatPercent,
  plural,
} from "../lib/format";
import { statusOf } from "../lib/errors";
import { casesPercent, displayStatus, isActive, runBadge, runErrorLabel } from "../lib/runs";

const route = getRouteApi("/runs/$runId");

export function RunPage() {
  const { runId } = route.useParams();
  const run = useQuery(runQuery(Number(runId)));
  if (run.data) return <RunView run={run.data} />;
  if (run.isError) {
    return (
      <EmptyState>
        {statusOf(run.error) === 404 ? "Run not found." : "Couldn't load the run."} <Link to="/">Back to runs</Link>
      </EmptyState>
    );
  }
  return null;
}

function RunView({ run }: { run: RunDetail }) {
  const [confirming, setConfirming] = useState(false);
  const retrySheet = useRetrySheet();
  const retryFailed = useRetryFailed();
  // a retry is refused while any run is active
  const blocked = useRunBlocked(retrySheet.isPending || retryFailed.isPending);
  const active = isActive(run.status);
  const status = displayStatus(run);
  const badge = runBadge(run);
  const failed = run.sheets.filter((s) => s.state === "failed");
  const path = { run_id: run.id };
  return (
    <div className="flow">
      <PageHead>
        <Link to="/" className="icon-link page-head__back" aria-label="Back to runs">
          <ArrowLeft className="icon" data-size="large" aria-hidden="true" />
        </Link>
        <h1 className="page-title">{formatDateTime(run.started_at ?? run.created_at)}</h1>
        <span className="cluster grow" data-space="small" aria-live="polite">
          <Status status={status} />
          {badge && <Badge>{badge}</Badge>}
        </span>
        {!active && run.n_failed > 1 && (
          <button type="button" className="btn" {...blocked} onClick={() => retryFailed.mutate({ path })}>
            <RotateCcw className="icon" aria-hidden="true" />
            Retry failed
          </button>
        )}
        {active && status !== "cancelling" && (
          <button type="button" className="btn" data-tone="danger" onClick={() => setConfirming(true)}>
            Cancel
          </button>
        )}
      </PageHead>
      <CancelDialog run={run} open={confirming} onClose={() => setConfirming(false)} />
      <MutationError mutation={retryFailed} />
      <MutationError mutation={retrySheet} />
      <Progress run={run} />
      {failed.length > 0 && <Failures sheets={failed} />}
      {run.sheets.length ? (
        <SheetTable
          run={run}
          canRetry={!active}
          blocked={blocked}
          onRetry={(key) => retrySheet.mutate({ path: { ...path, spreadsheet_id: key } })}
        />
      ) : run.status === "failed" && run.error_type ? (
        <RunFailure errorType={run.error_type} />
      ) : (
        <EmptyState>{emptyMessage(run)}</EmptyState>
      )}
    </div>
  );
}

function emptyMessage(run: RunDetail): string {
  if (isActive(run.status)) return "Sheets appear when the run starts.";
  if (run.status === "failed") return "The run failed before any sheet started.";
  return "This run had no sheets.";
}

function Progress({ run }: { run: RunDetail }) {
  const progress = useRunProgress(run);
  const { running, elapsed, percent } = progress;
  const cases =
    running && run.cases_total != null
      ? `${formatCount(run.cases_done)} of ${formatCount(run.cases_total)} cases`
      : plural(run.cases_done, "case");
  let lead = elapsed == null ? DASH : `Finished in ${formatDuration(elapsed)}`;
  if (running) lead = percent == null ? "" : formatPercent(percent);
  return (
    <div className="flow tabular" data-space="small">
      <div className="progress-line cluster">
        <span className="progress-line__lead grow">{lead}</span>
        {run.mode === "normal" && !running && <span className="muted">{plural(run.emails_sent, "email")}</span>}
        <span className="muted">{cases}</span>
      </div>
      <RunMeter progress={progress} />
    </div>
  );
}

function RunFailure({ errorType }: { errorType: string }) {
  return (
    <section className="alert" aria-label="Failures">
      <div className="alert__title">
        {runErrorLabel(errorType)}
      </div>
    </section>
  );
}

function Failures({ sheets }: { sheets: SheetRunView[] }) {
  return (
    <section className="alert flow" data-space="small" aria-label="Failures">
      <div className="alert__title">
        {plural(sheets.length, "sheet")} failed
      </div>
      <dl className="alert__list">
        {sheets.map((s) => (
          <div key={s.spreadsheet_id} className="alert__item">
            <dt>{s.label ?? s.spreadsheet_id}</dt>
            <dd>{s.error_type ?? "Unknown error"}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

/** Return a sheet's cases cell, or null when unknown. */
function sheetCases(s: SheetRunView): string | null {
  if (s.cases_total == null) {
    return s.state === "pending" || s.state === "skipped" || s.state === "cancelled" ? null : formatCount(s.cases_done);
  }
  if (s.state !== "pending" && (s.state === "running" || s.cases_done < s.cases_total)) {
    return `${formatCount(s.cases_done)} of ${formatCount(s.cases_total)}`;
  }
  return formatCount(s.cases_total);
}

function SheetTable({
  run,
  canRetry,
  blocked,
  onRetry,
}: {
  run: RunDetail;
  canRetry: boolean;
  blocked: ReturnType<typeof useRunBlocked>;
  onRetry: (spreadsheetId: string) => void;
}) {
  const sends = run.mode === "normal";
  return (
    <div className="table-scroll">
      <table className="table" data-density="compact">
        <thead>
          <tr>
            <th>Sheet</th>
            <th>Status</th>
            <th className="numeric">Cases</th>
            <th className="numeric">Emails</th>
            <th className="numeric">Time</th>
            <th className="table__action">
              <span className="visually-hidden">Actions</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {run.sheets.map((s) => {
            const finished = s.state === "done" || s.state === "failed";
            const cases = sheetCases(s);
            const running = s.state === "running";
            const percent = running ? casesPercent(s) : null;
            return (
              <tr key={s.spreadsheet_id} data-current={running || undefined}>
                <td>
                  <div className="with-icon" data-space="small">
                    <span className="strong">{s.label ?? "Removed sheet"}</span>
                    <SheetLink spreadsheetId={s.spreadsheet_id} label={s.label ?? "removed sheet"} />
                  </div>
                  {s.organization_name && <div className="small muted">{s.organization_name}</div>}
                </td>
                <td>
                  <Status status={s.state} title={s.skip_reason ?? undefined} percent={percent} />
                </td>
                <td className="numeric" data-muted={cases == null || undefined}>
                  {cases ?? DASH}
                </td>
                <td className="numeric" data-muted={!(sends && finished) || undefined}>
                  {sends && finished ? formatCount(s.emails_sent) : DASH}
                </td>
                <td className="numeric" data-muted={running || s.duration_seconds == null || undefined}>
                  {running ? (formatLeft(s.seconds_left) ?? DASH) : formatDurationPrecise(s.duration_seconds)}
                </td>
                <td className="numeric table__action">
                  {canRetry && s.state === "failed" && (
                    <button
                      type="button"
                      className="btn"
                      data-size="small"
                      {...blocked}
                      onClick={() => onRetry(s.spreadsheet_id)}
                      aria-label={`Retry ${s.label ?? "sheet"}`}
                    >
                      Retry
                    </button>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
