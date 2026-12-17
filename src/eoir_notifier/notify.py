"""Process runs: per sheet, look up each case, diff, email, write to the sheet.

Steps are resumable, so a run restarted under the same id never sends a digest
twice: finished sheets are skipped, each delivery is recorded, and an emailed
sheet only writes back.
"""

from __future__ import annotations

import asyncio
import datetime as dt
from dataclasses import dataclass, field
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

import sentry_sdk
import structlog

from eoir_notifier import diff, eoir, quota, report, sheet
from eoir_notifier.config import short_id
from eoir_notifier.eoir import CaseResult, LookupStats, LookupStatus, RunCache
from eoir_notifier.mail import is_auth_error, send_email
from eoir_notifier.report import ReportRow
from eoir_notifier.runs import RunStatus, SheetRun, SheetStatus

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import eoir_api_client
    import httpx2

    from eoir_notifier.config import Config, Mode
    from eoir_notifier.db import RunStore
    from eoir_notifier.google import SheetsClient
    from eoir_notifier.settings import Settings

logger = structlog.get_logger()


class RunCancelledError(Exception):
    pass


class SendError(Exception):
    pass


@dataclass(frozen=True)
class Services:
    store: RunStore
    settings: Settings
    config: Config
    sheets: SheetsClient
    eoir: eoir_api_client.AsyncClient
    # for Mailgun
    http: httpx2.AsyncClient
    run_cache: RunCache = field(default_factory=RunCache)


@dataclass(frozen=True)
class RunContext:
    run_id: int
    services: Services
    mode: Mode


async def execute_run(
    run_id: int,
    services: Services,
    process: Callable[[RunContext, SheetRun], Awaitable[None]],
) -> RunStatus:
    """Run or resume a run; return its final status."""
    store = services.store
    with structlog.contextvars.bound_contextvars(run_id=run_id):
        run = await store.start_run(run_id)
        ctx = RunContext(run_id, services, mode=run.mode)
        services.run_cache.start(run_id)
        failed = False
        try:
            sheet_runs = await store.sheet_runs(run_id)
            logger.info(
                "run started",
                mode=str(run.mode),
                n_sheets=len(sheet_runs),
            )
            cancelled = run.cancel_requested
            if not cancelled:
                await _check_quotas(ctx, sheet_runs)
                cancelled = await _process_sheets(ctx, process)
            failed = any(
                s.status is SheetStatus.FAILED for s in await store.sheet_runs(run_id)
            )
            if cancelled:
                await store.cancel_run(run_id)
                return RunStatus.CANCELLED
            status = RunStatus.FAILED if failed else RunStatus.COMPLETED
            await store.finish_run(run_id, status)
            return status
        finally:
            # only failed sheets can be retried; otherwise nothing reuses the lookups
            if not failed:
                services.run_cache.clear()


async def _check_quotas(ctx: RunContext, sheet_runs: list[SheetRun]) -> None:
    """Skip pending sheets of organizations over a limit; a failed count skips nothing."""
    store, config = ctx.services.store, ctx.services.config
    pending = {s.spreadsheet_id for s in sheet_runs if s.status is SheetStatus.PENDING}
    # duplicates across organizations are only known when every one is counted
    seen_anywhere: set[tuple[str, str]] | None = (
        set()
        if all(s.spreadsheet_id in pending for _, s in config.sheets() if s.enabled)
        else None
    )
    for organization in config.organizations:
        group = [
            s.spreadsheet_id for s in organization.sheets if s.spreadsheet_id in pending
        ]
        if not group:
            continue
        try:
            usage = await quota.organization_usage(
                ctx.services.sheets, store, organization, seen_anywhere
            )
        except Exception:
            logger.exception(
                "failed to count organization usage",
                sheets=[short_id(spreadsheet_id) for spreadsheet_id in group],
            )
            continue
        reason = quota.skip_reason(config, organization, usage)
        if reason is None:
            continue
        for spreadsheet_id in group:
            logger.warning(
                "sheet skipped", sheet=short_id(spreadsheet_id), reason=reason
            )
            await store.mark_skipped(ctx.run_id, spreadsheet_id, reason)


async def _process_sheets(
    ctx: RunContext, process: Callable[[RunContext, SheetRun], Awaitable[None]]
) -> bool:
    """Process the run's unfinished sheets in order. Return whether the run was cancelled."""
    store, run_id = ctx.services.store, ctx.run_id
    for sheet_run in await store.sheet_runs(run_id):
        if sheet_run.status.finished:
            continue
        if await store.cancel_requested(run_id):
            return True
        spreadsheet_id = sheet_run.spreadsheet_id
        with structlog.contextvars.bound_contextvars(sheet=short_id(spreadsheet_id)):
            try:
                await process(ctx, sheet_run)
            except RunCancelledError:
                logger.info("run cancelled")
                return True
            except Exception as exc:
                logger.exception("sheet failed", error_type=type(exc).__name__)
                sentry_sdk.capture_exception(exc)
                await store.mark_failed(run_id, spreadsheet_id, type(exc).__name__)
    return False


async def process_sheet(ctx: RunContext, sheet_run: SheetRun) -> None:
    run_id, spreadsheet_id = ctx.run_id, sheet_run.spreadsheet_id
    store, sheets = ctx.services.store, ctx.services.sheets
    already_emailed = sheet_run.status is SheetStatus.EMAILED
    data = await sheet.read(sheets, spreadsheet_id)
    if not data.recipients:
        raise RuntimeError(
            f"no recipients found in the {sheet.NOTIFICATIONS_WORKSHEET!r} worksheet; "
            "expected email addresses in the first column, below a header row"
        )
    rows = data.cases
    await store.sheet_started(run_id, spreadsheet_id, cases_total=len(rows))
    logger.info(
        "processing spreadsheet", n_rows=len(rows), already_emailed=already_emailed
    )

    now = dt.datetime.now(tz=ZoneInfo(ctx.services.config.schedule.timezone))
    stats = LookupStats()
    report_rows = await _look_up(
        ctx,
        spreadsheet_id,
        rows,
        stats,
        # finish an emailed sheet: its writeback is all that's left
        cancellable=not already_emailed,
    )

    # Raising fails the sheet and skips email and writeback: the digest would
    # list every case as failed, and tomorrow's run should diff against today's.
    attempted = [r for r in report_rows if r.result.status is not LookupStatus.INVALID]
    if attempted and all(r.result.status.temporary for r in attempted):
        raise RuntimeError(
            f"all {len(attempted)} lookups failed; eoir-api down or key rejected"
        )

    case_report = report.Report.build(
        title=data.spreadsheet.title,
        spreadsheet_url=data.spreadsheet.url,
        rows=report_rows,
        now=now,
        support_url=ctx.services.settings.support_url,
    )
    if already_emailed:
        logger.info("already emailed; skipping email")
    else:
        await _deliver(ctx, spreadsheet_id, case_report, data.recipients)
        await store.mark_emailed(run_id, spreadsheet_id)

    if ctx.mode.writes_back:
        columns = await sheet.ensure_writeback_columns(
            sheets, spreadsheet_id, data.header
        )
        cases_sheet_id = data.spreadsheet.sheet_ids[sheet.CASES_WORKSHEET]
        await sheet.ensure_writeback_formats(
            sheets, spreadsheet_id, cases_sheet_id, columns
        )
        updates = [
            update
            for report_row in report_rows
            for update in sheet.build_row_update(
                report_row.row, report_row.result, columns, checked_at=now
            )
        ]
        await sheet.apply_updates(sheets, spreadsheet_id, updates)
    else:
        logger.info("skipping writeback")
    n_changes = sum(1 for r in report_rows if r.counts_as_change)
    n_errors = sum(1 for r in report_rows if r.has_reportable_error)
    await store.mark_done(
        run_id, spreadsheet_id, n_changes=n_changes, n_errors=n_errors
    )
    logger.info(
        "spreadsheet processed",
        n_rows=len(report_rows),
        n_changed=n_changes,
        n_errored=n_errors,
        n_lookups=stats.n_lookups,
        n_cached=stats.n_cached,
        n_captchas=stats.n_captchas,
        n_queue_full=stats.n_queue_full,
        n_upstream=stats.n_upstream,
        n_network=stats.n_network,
        backoff_seconds=round(stats.backoff_seconds),
    )


async def _look_up(
    ctx: RunContext,
    spreadsheet_id: str,
    rows: list[sheet.CaseRow],
    stats: LookupStats,
    *,
    cancellable: bool,
) -> list[ReportRow]:
    """Look up every row, recording progress in row order; raise RunCancelledError between cases."""
    limit = asyncio.Semaphore(ctx.services.config.settings.lookup_concurrency)

    async def lookup_row(row: sheet.CaseRow) -> CaseResult:
        a_number = row.a_number
        if a_number is None or not row.nationality:
            return CaseResult(status=LookupStatus.INVALID)
        with structlog.contextvars.bound_contextvars(row_number=row.row_number):
            async with limit:
                try:
                    return await eoir.lookup(
                        ctx.services.eoir,
                        a_number,
                        row.nationality,
                        stats=stats,
                        cache=ctx.services.run_cache,
                    )
                except Exception:
                    logger.exception("lookup crashed")
                    return CaseResult(status=LookupStatus.ERROR)

    # tasks copy the context, so lookups log the run id and sheet
    tasks = [asyncio.create_task(lookup_row(row)) for row in rows]
    report_rows = []
    try:
        for row, task in zip(rows, tasks, strict=True):
            result = await task
            report_row = ReportRow(
                row=row, result=result, change=diff.diff(row.prior, result)
            )
            logger.info(
                "case looked up",
                row_number=row.row_number,
                status=result.status.name,
                change=report_row.kind.name if report_row.kind else None,
            )
            report_rows.append(report_row)
            cancel = await ctx.services.store.update_progress(
                ctx.run_id, spreadsheet_id, len(report_rows)
            )
            if cancellable and cancel:
                raise RunCancelledError
    finally:
        # stop pending lookups after a cancel or crash
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    return report_rows


async def _deliver(
    ctx: RunContext,
    spreadsheet_id: str,
    case_report: report.Report,
    recipients: list[sheet.Recipient],
) -> None:
    subject = case_report.subject
    if not ctx.mode.sends:
        logger.info("not sending email", subject=subject)
        return
    wanted = [r for r in recipients if case_report.should_send or r.send_if_no_changes]
    if not wanted:
        logger.info("nothing to send", subject=subject)
        return
    store = ctx.services.store
    delivered = await store.delivered_rows(ctx.run_id, spreadsheet_id)
    html = report.render_html(case_report)
    text = report.render_text(case_report)
    pending = []
    for recipient in wanted:
        if recipient.row_number in delivered:
            logger.info("already emailed", recipient_row=recipient.row_number)
        else:
            pending.append(recipient)
    n_sent = 0
    for recipient in pending:
        try:
            await send_email(
                ctx.services.http,
                settings=ctx.services.settings,
                subject=subject,
                html=html,
                text=text,
                recipient=recipient.address,
            )
        except Exception as exc:
            logger.exception("send failed", recipient_row=recipient.row_number)
            if is_auth_error(exc):
                # every send would fail the same way
                break
        else:
            # a crash before this commits re-sends to this one recipient
            await store.record_delivery(
                ctx.run_id, spreadsheet_id, recipient.row_number
            )
            logger.info(
                "email sent", subject=subject, recipient_row=recipient.row_number
            )
            n_sent += 1
    # raising skips the writeback, so a rerun emails only the failed recipients
    # and tomorrow's run re-fires for everyone
    if n_failed := len(pending) - n_sent:
        raise SendError(f"{n_failed} of {len(wanted)} emails failed to send")
