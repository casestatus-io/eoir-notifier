"""Build API responses from run records, counts and config."""

from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING

import msgspec

from eoir_notifier import quota
from eoir_notifier.config import Mode, short_id
from eoir_notifier.runs import RunStatus, Totals, Trigger
from eoir_notifier.schemas import (
    OrganizationView,
    RunDetail,
    RunPoint,
    RunStats,
    RunSummary,
    SheetAttemptView,
    SheetRunView,
    SheetsPage,
    SheetState,
    SheetView,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from eoir_notifier.config import Config
    from eoir_notifier.runs import Run, SheetAttempt, SheetCount, SheetRun

# before this, a run's rate is too noisy to estimate from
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
            count = counts.get(sheet.spreadsheet_id)
            sheets.append(
                SheetView(
                    spreadsheet_id=sheet.spreadsheet_id,
                    label=sheet.label
                    or (count.title if count else None)
                    or sheet.display_label,
                    enabled=sheet.enabled,
                    case_count=count.case_count if count else None,
                    recipient_count=count.recipient_count if count else None,
                    counted_at=count.counted_at if count else None,
                    count_error_type=count_errors.get(sheet.spreadsheet_id),
                )
            )
        usage = quota.Usage.of(
            counts[s.spreadsheet_id]
            for s in organization.sheets
            if s.enabled and s.spreadsheet_id in counts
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
) -> RunSummary:
    totals = Totals.of(sheets)
    known = [
        t
        for s in sheets
        if not (s.status.finished and s.cases_total is None)
        and (t := _cases_total(s, counts)) is not None
    ]
    return RunSummary(
        id=run.id,
        status=run.status,
        trigger=run.trigger,
        schedule_name=run.schedule_name,
        mode=run.mode,
        refresh=run.refresh,
        cancel_requested=run.cancel_requested,
        error_type=run.error_type,
        created_at=run.created_at,
        started_at=run.started_at,
        finished_at=run.finished_at,
        duration_seconds=run.duration_seconds,
        idle_seconds=run.idle_seconds,
        cases_done=totals.cases_done,
        cases_total=sum(known) if known else None,
        n_sheets=totals.n_sheets,
        n_done=totals.n_done,
        n_failed=totals.n_failed,
        n_skipped=totals.n_skipped,
        n_cancelled=totals.n_cancelled,
        n_changes=totals.n_changes,
        n_errors=totals.n_errors,
        emails_sent=totals.emails_sent,
        seconds_left=_seconds_left(run, sheets, counts, at),
    )


def run_detail(
    run: Run,
    sheets: Sequence[SheetRun],
    counts: Mapping[str, SheetCount],
    config: Config,
    *,
    attempts: Mapping[str, Sequence[SheetAttempt]],
    at: dt.datetime,
) -> RunDetail:
    summary = run_summary(run, sheets, counts, at=at)
    rate = _rate(sheets, at)
    current = _current_sheet(run, sheets)
    labels = {s.spreadsheet_id: s.label for _, s in config.sheets()}
    names = {s.spreadsheet_id: c.name for c, s in config.sheets()}
    views = []
    for sheet in sheets:
        running = sheet is current
        left = None
        if running and rate and sheet.cases_total is not None:
            left = max(sheet.cases_total - sheet.cases_done, 0) / rate
        views.append(
            SheetRunView(
                position=sheet.position,
                spreadsheet_id=sheet.spreadsheet_id,
                label=_label(sheet.spreadsheet_id, labels, counts),
                organization_name=names.get(sheet.spreadsheet_id),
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
                attempts=[
                    SheetAttemptView(error_type=a.error_type, finished_at=a.finished_at)
                    for a in attempts.get(sheet.spreadsheet_id, [])
                ],
            )
        )
    return RunDetail(**msgspec.structs.asdict(summary), sheets=views)


def run_stats(
    runs: Sequence[Run],
    sheets: Mapping[int, Sequence[SheetRun]],
    *,
    since: dt.datetime,
    total_cases: int | None,
    unique_cases: int | None,
) -> RunStats:
    series = []
    daily = []
    for run in runs:
        duration = run.duration_seconds
        if run.started_at is None or duration is None:
            continue
        cases = Totals.of(sheets.get(run.id, [])).cases_done
        series.append(
            RunPoint(
                id=run.id,
                started_at=run.started_at,
                duration_seconds=duration,
                cases=cases,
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
            and cases
        ):
            daily.append(duration)
    return RunStats(
        since=since,
        total_cases=total_cases,
        unique_cases=unique_cases,
        average_daily_seconds=sum(daily) / len(daily) if daily else None,
        n_daily_runs=len(daily),
        series=series,
    )


def _enabled_counts(
    config: Config, counts: Mapping[str, SheetCount]
) -> list[SheetCount]:
    return [
        counts[s.spreadsheet_id]
        for _, s in config.sheets()
        if s.enabled and s.spreadsheet_id in counts
    ]


def total_cases(config: Config, counts: Mapping[str, SheetCount]) -> int | None:
    known = _enabled_counts(config, counts)
    return sum(c.case_count for c in known) if known else None


def unique_cases(config: Config, counts: Mapping[str, SheetCount]) -> int | None:
    """Sum enabled sheets' cases, counting a case on several sheets once."""
    known = _enabled_counts(config, counts)
    if not known:
        return None
    return sum(c.case_count - c.overall_duplicate_case_count for c in known)


def _seconds_left(
    run: Run,
    sheets: Sequence[SheetRun],
    counts: Mapping[str, SheetCount],
    at: dt.datetime,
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
            total = _cases_total(sheet, counts)
            if total is None:
                return None
            remaining += total
    rate = _rate(sheets, at)
    if not remaining:
        return 0.0
    return remaining / rate if rate else None


def _rate(sheets: Sequence[SheetRun], at: dt.datetime) -> float | None:
    """Return the cases per second of the sheets' current attempts. None while it warms up."""
    done, elapsed = 0, 0.0
    for sheet in sheets:
        # a retry resets a sheet's cases and start, so the failed attempt's time is left out
        if sheet.started_at is None:
            continue
        done += sheet.cases_done
        elapsed += ((sheet.finished_at or at) - sheet.started_at).total_seconds()
    if elapsed < RATE_WARMUP.total_seconds() or not done:
        return None
    return done / elapsed


def _current_sheet(run: Run, sheets: Sequence[SheetRun]) -> SheetRun | None:
    if run.status is not RunStatus.RUNNING:
        return None
    return next((s for s in sheets if not s.status.finished), None)


def _label(
    spreadsheet_id: str,
    labels: Mapping[str, str | None],
    counts: Mapping[str, SheetCount],
) -> str | None:
    if label := labels.get(spreadsheet_id):
        return label
    if count := counts.get(spreadsheet_id):
        return count.title
    return short_id(spreadsheet_id) if spreadsheet_id in labels else None


def _cases_total(sheet: SheetRun, counts: Mapping[str, SheetCount]) -> int | None:
    if sheet.cases_total is not None:
        return sheet.cases_total
    count = counts.get(sheet.spreadsheet_id)
    return count.case_count if count else None
