"""Build API responses from run records, counts and config."""

from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING

from eoir_notifier import quota
from eoir_notifier.config import Mode
from eoir_notifier.runs import RunStatus, Totals, Trigger
from eoir_notifier.schemas import (
    OrganizationView,
    RunDetail,
    RunPoint,
    RunStats,
    RunSummary,
    SheetRunView,
    SheetsPage,
    SheetState,
    SheetView,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from eoir_notifier.config import Config
    from eoir_notifier.runs import Run, SheetCount, SheetRun

# before this, a run's own rate is too noisy; recent runs' rate is used instead
RATE_WARMUP = dt.timedelta(minutes=5)


def sheets_page(
    config: Config,
    counts: Mapping[str, SheetCount],
    count_errors: Mapping[str, str] | None = None,
) -> SheetsPage:
    count_errors = count_errors or {}
    organizations = []
    for organization in config.organizations:
        sheets = []
        for sheet in organization.sheets:
            count = counts.get(sheet.key)
            sheets.append(
                SheetView(
                    key=sheet.key,
                    label=sheet.label,
                    enabled=sheet.enabled,
                    case_count=count.case_count if count else None,
                    recipient_count=count.recipient_count if count else None,
                    counted_at=count.counted_at if count else None,
                    count_error_type=count_errors.get(sheet.key),
                )
            )
        usage = quota.Usage.of(
            counts[s.key] for s in organization.sheets if s.enabled and s.key in counts
        )
        reason = quota.skip_reason(config, organization, usage)
        organizations.append(
            OrganizationView(
                name=organization.name,
                case_limit=organization.case_limit,
                recipient_limit=config.recipient_limit(organization),
                cases=usage.cases,
                recipients=usage.recipients,
                blocked=reason is not None,
                block_reason=reason,
                sheets=sheets,
            )
        )
    return SheetsPage(
        organizations=organizations,
        case_limit_grace=config.settings.case_limit_grace,
        counted_at=max((c.counted_at for c in counts.values()), default=None),
    )


def run_summary(
    run: Run,
    sheets: Sequence[SheetRun],
    counts: Mapping[str, SheetCount],
    *,
    at: dt.datetime,
    fallback_rate: float | None = None,
) -> RunSummary:
    return RunSummary(**_summary_fields(run, sheets, counts, at, fallback_rate))


def run_detail(
    run: Run,
    sheets: Sequence[SheetRun],
    counts: Mapping[str, SheetCount],
    config: Config,
    *,
    at: dt.datetime,
    fallback_rate: float | None = None,
) -> RunDetail:
    fields = _summary_fields(run, sheets, counts, at, fallback_rate)
    rate = _rate(run, sheets, at, fallback_rate)
    current = _current_sheet(run, sheets)
    labels = {s.key: s.label for _, s in config.sheets()}
    names = {s.key: c.name for c, s in config.sheets()}
    views = []
    for sheet in sheets:
        running = sheet is current
        left = None
        if running and rate and sheet.cases_total is not None:
            left = max(sheet.cases_total - sheet.cases_done, 0) / rate
        views.append(
            SheetRunView(
                position=sheet.position,
                sheet_key=sheet.sheet_key,
                label=labels.get(sheet.sheet_key),
                organization_name=names.get(sheet.sheet_key),
                state=SheetState.RUNNING
                if running
                else SheetState(sheet.status)
                if sheet.status.finished
                else SheetState.PENDING,
                skip_reason=sheet.skip_reason,
                error_type=sheet.error_type,
                cases_total=_cases_total(sheet, counts),
                cases_done=sheet.cases_done,
                n_changes=sheet.n_changes,
                n_errors=sheet.n_errors,
                emails_sent=sheet.emails_sent,
                started_at=sheet.started_at,
                finished_at=sheet.finished_at,
                duration_seconds=sheet.duration_seconds,
                seconds_left=left,
            )
        )
    return RunDetail(**fields, sheets=views)


def run_stats(
    runs: Sequence[Run],
    sheets: Mapping[int, Sequence[SheetRun]],
    *,
    since: dt.datetime,
) -> RunStats:
    series = []
    daily = []
    for run in runs:
        duration = run.duration_seconds
        if run.started_at is None or duration is None:
            continue
        series.append(
            RunPoint(
                id=run.id,
                started_at=run.started_at,
                duration_seconds=duration,
                cases=Totals.of(sheets.get(run.id, [])).cases_done,
                status=run.status,
                trigger=run.trigger,
                schedule_name=run.schedule_name,
                mode=run.mode,
            )
        )
        if (
            run.status is RunStatus.COMPLETED
            and run.trigger is Trigger.SCHEDULE
            and run.mode is Mode.NORMAL
        ):
            daily.append(duration)
    return RunStats(
        since=since,
        average_daily_seconds=sum(daily) / len(daily) if daily else None,
        n_daily_runs=len(daily),
        series=series,
    )


def average_rate(
    runs: Sequence[Run], sheets: Mapping[int, Sequence[SheetRun]]
) -> float | None:
    """Return cases per second over finished runs."""
    cases = sum(s.cases_done for run in runs for s in sheets.get(run.id, ()))
    elapsed = sum(run.duration_seconds or 0 for run in runs)
    return cases / elapsed if cases and elapsed else None


def _summary_fields(
    run: Run,
    sheets: Sequence[SheetRun],
    counts: Mapping[str, SheetCount],
    at: dt.datetime,
    fallback_rate: float | None,
) -> dict:
    totals = Totals.of(sheets)
    known = [t for s in sheets if (t := _cases_total(s, counts)) is not None]
    return {
        "id": run.id,
        "status": run.status,
        "trigger": run.trigger,
        "schedule_name": run.schedule_name,
        "mode": run.mode,
        "refresh": run.refresh,
        "cancel_requested": run.cancel_requested,
        "error_type": run.error_type,
        "created_at": run.created_at,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "duration_seconds": run.duration_seconds,
        "cases_done": totals.cases_done,
        "cases_total": sum(known) if known else None,
        "n_sheets": totals.n_sheets,
        "n_done": totals.n_done,
        "n_failed": totals.n_failed,
        "n_skipped": totals.n_skipped,
        "n_cancelled": totals.n_cancelled,
        "n_changes": totals.n_changes,
        "n_errors": totals.n_errors,
        "emails_sent": totals.emails_sent,
        "seconds_left": _seconds_left(run, sheets, counts, at, fallback_rate),
    }


def _seconds_left(
    run: Run,
    sheets: Sequence[SheetRun],
    counts: Mapping[str, SheetCount],
    at: dt.datetime,
    fallback_rate: float | None,
) -> float | None:
    """Estimate seconds left: the running sheet's remaining cases plus pending sheets' counts, over the run's rate."""
    if run.status is not RunStatus.RUNNING:
        return None
    current = _current_sheet(run, sheets)
    remaining = 0
    for sheet in sheets:
        if sheet.status.finished:
            continue
        if sheet is current and sheet.cases_total is not None:
            remaining += max(sheet.cases_total - sheet.cases_done, 0)
        else:
            remaining += _cases_total(sheet, counts) or 0
    rate = _rate(run, sheets, at, fallback_rate)
    if not remaining:
        return 0.0
    return remaining / rate if rate else None


def needs_fallback_rate(run: Run, sheets: Sequence[SheetRun], at: dt.datetime) -> bool:
    """Say whether a run's estimate needs recent runs' rate: running, but still warming up."""
    return run.status is RunStatus.RUNNING and _own_rate(run, sheets, at) is None


def _rate(
    run: Run, sheets: Sequence[SheetRun], at: dt.datetime, fallback: float | None
) -> float | None:
    return _own_rate(run, sheets, at) or fallback


def _own_rate(run: Run, sheets: Sequence[SheetRun], at: dt.datetime) -> float | None:
    if run.started_at is None:
        return None
    elapsed = at - run.started_at
    done = Totals.of(sheets).cases_done
    if elapsed < RATE_WARMUP or not done:
        return None
    return done / elapsed.total_seconds()


def _current_sheet(run: Run, sheets: Sequence[SheetRun]) -> SheetRun | None:
    """Return the sheet being processed: the first unfinished one, in run order."""
    if run.status is not RunStatus.RUNNING:
        return None
    return next((s for s in sheets if not s.status.finished), None)


def _cases_total(sheet: SheetRun, counts: Mapping[str, SheetCount]) -> int | None:
    if sheet.cases_total is not None:
        return sheet.cases_total
    count = counts.get(sheet.sheet_key)
    return count.case_count if count else None
