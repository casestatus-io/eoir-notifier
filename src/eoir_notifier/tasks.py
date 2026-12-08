"""Queue tasks and run control.

A scheduled run is keyed by the id of its queue task; a queued run is
created first and passed to its task. Either way a task requeued on shutdown
or recovered after a crash resumes the same run.
"""

from __future__ import annotations

import asyncio
import datetime as dt
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Any
from uuid import UUID

import sentry_sdk
import structlog
from litestar.exceptions import ClientException, NotFoundException
from litestar.status_codes import HTTP_409_CONFLICT
from litestar_queues import (
    NonRetryableError,
    get_scheduled_tasks,
    get_task_registry,
    require_current_task_context,
    task,
)

from eoir_notifier import quota
from eoir_notifier.config import SCHEDULE_PREFIX, scheduled_sheets, short_id
from eoir_notifier.notify import execute_run
from eoir_notifier.runs import RunStatus, SheetStatus, Totals, Trigger

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from litestar_queues import QueuedTaskRecord, QueueService

    from eoir_notifier.config import Config, Mode
    from eoir_notifier.db import RunStore
    from eoir_notifier.notify import RunContext, Services
    from eoir_notifier.runs import Run, SheetRun

logger = structlog.get_logger()

RUN_TASK = "notify-run"
CLEANUP_TASK = "cleanup"
CLEANUP_CRON = "23 3 * * *"
RUN_TIMEOUT = 20 * 60 * 60
# error type of a run whose queue task went stale; no exception to name
TASK_DIED = "TaskDied"


class RunConflictError(ClientException):
    status_code = HTTP_409_CONFLICT


def is_run_task(task_name: str) -> bool:
    return task_name.startswith(SCHEDULE_PREFIX) or task_name == RUN_TASK


@dataclass
class Runner:
    """Start, cancel and retry runs, and run them for queue tasks; one per app."""

    services: Services
    process_sheet: Callable[[RunContext, SheetRun], Awaitable[None]]
    started_at: dt.datetime = field(default_factory=lambda: dt.datetime.now(dt.UTC))
    # set once the queue service is open
    service: QueueService | None = None
    # serializes the active-run check with enqueueing
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    @property
    def queue(self) -> QueueService:
        if self.service is None:
            raise RuntimeError("queue service is not open")
        return self.service

    @property
    def store(self) -> RunStore:
        return self.services.store

    @property
    def config(self) -> Config:
        return self.services.config

    ##### Control #####

    async def start(
        self, *, spreadsheet_id: str | None, mode: Mode, refresh: bool
    ) -> int:
        """Queue a manual run of one sheet, or of every enabled sheet; return its id."""
        if spreadsheet_id is None:
            sheets = scheduled_sheets(self.config)
        # a disabled sheet can be run by hand
        elif self.config.organization_of(spreadsheet_id):
            sheets = [spreadsheet_id]
        else:
            raise NotFoundException("sheet not in config")
        async with self.lock:
            await self._refuse_if_busy()
            run_id = await self.store.create_run(
                trigger=Trigger.MANUAL,
                mode=mode,
                refresh=refresh,
                sheets=sheets,
            )
            await self._enqueue(run_id)
        logger.info("run queued", run_id=run_id, mode=str(mode), trigger="manual")
        return run_id

    async def cancel(self, run_id: int) -> None:
        """Ask a run to stop; a running one stops after the current case."""
        run = await self._get_run(run_id)
        if run.status not in {RunStatus.QUEUED, RunStatus.RUNNING}:
            raise RunConflictError("run is not active")
        await self.store.request_cancel(run_id)
        logger.info("run cancel requested", run_id=run_id)

    async def retry(self, run_id: int, spreadsheet_id: str | None) -> None:
        """Requeue a run's failed sheets, or one of them; recipients already emailed are skipped."""
        await self._get_run(run_id)
        sheets = await self.store.sheet_runs(run_id)
        if spreadsheet_id is not None and all(
            s.spreadsheet_id != spreadsheet_id for s in sheets
        ):
            raise NotFoundException("sheet not in run")
        failed = [
            s.spreadsheet_id
            for s in sheets
            if s.status is SheetStatus.FAILED
            and spreadsheet_id in {None, s.spreadsheet_id}
        ]
        if not failed:
            raise RunConflictError("no failed sheets to retry")
        async with self.lock:
            await self._refuse_if_busy()
            await self.store.retry_sheets(run_id, failed)
            await self._enqueue(run_id)
        logger.info("run retry queued", run_id=run_id, n_sheets=len(failed))

    async def count_sheets(self) -> dict[str, str]:
        """Recount every sheet's cases and recipients; return error types by spreadsheet ID."""
        errors: dict[str, str] = {}
        seen_anywhere: set[tuple[str, str]] = set()
        for organization in self.config.organizations:
            seen: set[tuple[str, str]] = set()
            for target in organization.sheets:
                spreadsheet_id = target.spreadsheet_id
                try:
                    await quota.count_sheet(
                        self.services.sheets,
                        self.store,
                        spreadsheet_id,
                        seen if target.enabled else set(),
                        seen_anywhere if target.enabled else set(),
                    )
                except Exception as exc:
                    logger.exception(
                        "sheet count failed",
                        sheet=short_id(spreadsheet_id),
                        error_type=type(exc).__name__,
                    )
                    errors[spreadsheet_id] = type(exc).__name__
        return errors

    async def _get_run(self, run_id: int) -> Run:
        run = await self.store.get_run(run_id)
        if run is None:
            raise NotFoundException("run not found")
        return run

    async def _refuse_if_busy(self) -> None:
        if await self.store.active_run() is not None:
            raise RunConflictError("a run is active")
        # a scheduled run claimed by the worker but not yet recorded
        page = await self.queue.list_tasks(status=("pending", "running"), limit=100)
        if any(is_run_task(record.task_name) for record in page.items):
            raise RunConflictError("a run is active")

    async def _enqueue(self, run_id: int) -> None:
        try:
            result = await self.queue.enqueue(RUN_TASK, run_id=run_id)
        except Exception as exc:
            # nothing will run it; don't let it block new runs
            await self.store.finish_run(run_id, RunStatus.FAILED, type(exc).__name__)
            raise
        await self.store.set_task_id(run_id, str(result.id))

    ##### Queue tasks #####

    async def scheduled(self, *, schedule_name: str, mode: Mode) -> None:
        task_id = require_current_task_context().task_id
        run_id = await self.store.run_for_task(task_id)
        if run_id is None:
            if reason := await self._skip_reason(task_id):
                logger.info(
                    "scheduled run skipped", schedule=schedule_name, reason=reason
                )
                return
            run_id = await self.store.create_run(
                trigger=Trigger.SCHEDULE,
                mode=mode,
                refresh=False,
                sheets=scheduled_sheets(self.config),
                task_id=task_id,
                schedule_name=schedule_name,
            )
        await self.run(run_id)

    async def run(self, run_id: int) -> None:
        """Run or resume a run."""
        run = await self.store.get_run(run_id)
        if run is None:
            logger.error("run failed", run_id=run_id, reason="run not found")
            return
        with structlog.contextvars.bound_contextvars(
            run_id=run_id, trigger=str(run.trigger), schedule=run.schedule_name
        ):
            try:
                async with asyncio.timeout(RUN_TIMEOUT):
                    await self._execute(run_id)
            except TimeoutError:
                await self.store.cancel_run(run_id)
                logger.warning("run interrupted")
                raise NonRetryableError("TimeoutError") from None
            except asyncio.CancelledError:
                # the queue requeues the task; the next process resumes the run
                logger.info("run interrupted by shutdown")
                raise

    async def _execute(self, run_id: int) -> None:
        """Execute the run, then log its outcome and totals."""
        try:
            status = await execute_run(run_id, self.services, self.process_sheet)
        except Exception as exc:
            await self.store.finish_run(run_id, RunStatus.FAILED, type(exc).__name__)
            sentry_sdk.capture_exception(exc)
            logger.exception(
                "run failed",
                error_type=type(exc).__name__,
                **await self._summary(run_id),
            )
            # the run is recorded as failed; a queue retry would run it again
            raise NonRetryableError(type(exc).__name__) from exc
        event, log = {
            RunStatus.COMPLETED: ("run completed", logger.info),
            RunStatus.CANCELLED: ("run cancelled", logger.info),
        }.get(status, ("run failed", logger.error))
        log(event, status=str(status), **await self._summary(run_id))

    async def task_died(self, record: QueuedTaskRecord) -> None:
        """Fail the run of a task the queue gave up on after stale heartbeats."""
        if run_id := await self.store.fail_task_run(str(record.id), TASK_DIED):
            logger.error("run failed", run_id=run_id, reason="queue task ended")

    async def cleanup(self) -> None:
        """Delete run history past the retention period; the worker prunes queue records."""
        before = dt.datetime.now(dt.UTC) - dt.timedelta(
            days=self.config.settings.run_retention_days
        )
        n_runs = await self.store.prune(before)
        logger.info("history pruned", n_runs=n_runs)

    async def _summary(self, run_id: int) -> dict[str, Any]:
        run = await self.store.get_run(run_id)
        sheets = await self.store.sheet_runs(run_id)
        totals = Totals.of(sheets)
        duration = None
        if run and run.started_at:
            end = run.finished_at or dt.datetime.now(dt.UTC)
            duration = round((end - run.started_at).total_seconds())
        return {
            "mode": str(run.mode) if run else None,
            "duration_seconds": duration,
            "n_sheets": totals.n_sheets,
            "n_cases": totals.cases_done,
            "n_changes": totals.n_changes,
            "n_errors": totals.n_errors,
            "n_emails_sent": totals.emails_sent,
            "n_failed": totals.n_failed,
            "n_skipped": totals.n_skipped,
            "failed_sheets": [
                short_id(s.spreadsheet_id)
                for s in sheets
                if s.status is SheetStatus.FAILED
            ],
        }

    async def _skip_reason(self, task_id: str) -> str | None:
        if await self.store.paused():
            return "paused"
        record = await self.queue.get_task(UUID(task_id))
        # a run missed while the app was down is skipped, not run late
        if record and record.scheduled_at and record.scheduled_at < self.started_at:
            return "missed while down"
        return None


def register_tasks(runner: Runner) -> None:
    """Register one task per schedule entry, plus the run and cleanup tasks.

    Replaces an earlier app's tasks in this process, so removed entries are not scheduled.
    """
    registry, schedules = get_task_registry(), get_scheduled_tasks()
    for name in list(registry):
        if is_run_task(name) or name == CLEANUP_TASK:
            registry.pop(name)
            schedules.pop(name, None)
    timezone = runner.config.schedule.timezone
    run_options: dict[str, Any] = {
        # stale recovery spends a retry; with 0 a crashed run is marked failed
        "retries": 1,
        "requeue_on_shutdown": True,
        "unique_by": "task",
        "on_stale_failure": runner.task_died,
    }
    for entry in runner.config.schedule.runs:
        task(entry.task_name, cron=entry.cron, timezone=timezone, **run_options)(
            partial(runner.scheduled, schedule_name=entry.name, mode=entry.mode)
        )
    task(RUN_TASK, **run_options)(runner.run)
    task(
        CLEANUP_TASK, cron=CLEANUP_CRON, timezone=timezone, retries=1, unique_by="task"
    )(runner.cleanup)


async def cancel_removed_schedules(service: QueueService, config: Config) -> int:
    """Cancel queued occurrences of schedule entries no longer in the config."""
    wanted = {entry.task_name for entry in config.schedule.runs}
    page = await service.list_tasks(status=("pending", "scheduled"), limit=1000)
    n_cancelled = 0
    for record in page.items:
        if (
            record.task_name.startswith(SCHEDULE_PREFIX)
            and record.task_name not in wanted
            and await service.cancel_task(record.id)
        ):
            logger.info("removed schedule cancelled", task=record.task_name)
            n_cancelled += 1
    return n_cancelled
