"""JSON API for the admin UI and skills, plus health checks."""

from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING, Any

import structlog
from litestar import Controller, Response, get, post, put
from litestar.di import NamedDependency
from litestar.exceptions import NotFoundException
from litestar.openapi.datastructures import ResponseSpec
from litestar.params import FromPath, FromQuery, JSONBody
from litestar.status_codes import HTTP_503_SERVICE_UNAVAILABLE

from eoir_notifier import views
from eoir_notifier.config import schedule_config
from eoir_notifier.schemas import (
    ErrorBody,
    Health,
    RunDetail,
    RunsPage,
    RunStats,
    ScheduleEntryView,
    SchedulePage,
    ScheduleUpdate,
    SettingsView,
    SheetsPage,
    StartRun,
    SystemInfo,
    WorkerView,
)

if TYPE_CHECKING:
    from litestar_queues import QueueConfig, Worker

    from eoir_notifier.tasks import Runner

logger = structlog.get_logger()

STATS_DAYS = 30
NOT_FOUND = ResponseSpec(ErrorBody, description="Not found", generate_examples=False)
CONFLICT = ResponseSpec(
    ErrorBody,
    description="A run is active, or the run is not in a state for this",
    generate_examples=False,
)


# XXX: Not a dataclass so Litestar doesn't validate it
class AppContext:
    def __init__(self, *, runner: Runner, queue_config: QueueConfig) -> None:
        self.runner = runner
        self.queue_config = queue_config
        self.worker: Worker | None = None


class SheetsController(Controller):
    path = "/api/sheets"
    tags = ["sheets"]

    @get(operation_id="listSheets")
    async def list_sheets(self, ctx: NamedDependency[AppContext]) -> SheetsPage:
        """List organizations and their sheets with counts and limits."""
        return views.sheets_page(
            ctx.runner.config, await ctx.runner.store.sheet_counts()
        )

    @post("/refresh-counts", operation_id="refreshSheetCounts", status_code=200)
    async def refresh_counts(self, ctx: NamedDependency[AppContext]) -> SheetsPage:
        """Recount every sheet's cases and recipients through the Sheets API, with no lookups."""
        errors = await ctx.runner.count_sheets()
        return views.sheets_page(
            ctx.runner.config, await ctx.runner.store.sheet_counts(), errors
        )


class RunsController(Controller):
    path = "/api/runs"
    tags = ["runs"]

    @get(operation_id="listRuns")
    async def list_runs(
        self, ctx: NamedDependency[AppContext], limit: FromQuery[int] = 100
    ) -> RunsPage:
        """List recent runs, newest first, and the active run."""
        at = dt.datetime.now(dt.UTC)
        data = await ctx.runner.store.runs(limit=max(1, min(limit, 500)))
        summaries = {
            run.id: views.run_summary(run, data.sheets[run.id], data.counts, at=at)
            for run in data.runs
        }
        return RunsPage(
            runs=list(summaries.values()),
            active=summaries[data.active.id] if data.active else None,
        )

    @get("/stats", operation_id="getRunStats")
    async def run_stats(self, ctx: NamedDependency[AppContext]) -> RunStats:
        """Return the total case count, the 30-day average daily run time and the run-time chart series."""
        since = dt.datetime.now(dt.UTC) - dt.timedelta(days=STATS_DAYS)
        store = ctx.runner.store
        runs, sheets = await store.finished_since(since)
        config, counts = ctx.runner.config, await store.sheet_counts()
        return views.run_stats(
            runs,
            sheets,
            since=since,
            total_cases=views.total_cases(config, counts),
            unique_cases=views.unique_cases(config, counts),
        )

    @get("/{run_id:int}", operation_id="getRun", responses={404: NOT_FOUND})
    async def get_run(
        self, ctx: NamedDependency[AppContext], run_id: FromPath[int]
    ) -> RunDetail:
        """Return a run with per-sheet status, progress and a time estimate."""
        return await _run_detail(ctx, run_id)

    @post(operation_id="startRun", responses={404: NOT_FOUND, 409: CONFLICT})
    async def start_run(
        self, ctx: NamedDependency[AppContext], data: JSONBody[StartRun]
    ) -> RunDetail:
        """Queue a manual run of one sheet or every enabled sheet."""
        run_id = await ctx.runner.start(
            spreadsheet_id=data.spreadsheet_id, mode=data.mode, refresh=data.refresh
        )
        return await _run_detail(ctx, run_id)

    @post(
        "/{run_id:int}/cancel",
        operation_id="cancelRun",
        status_code=200,
        responses={404: NOT_FOUND, 409: CONFLICT},
    )
    async def cancel_run(
        self, ctx: NamedDependency[AppContext], run_id: FromPath[int]
    ) -> RunDetail:
        """Cancel a run: a running one stops after the current case."""
        await ctx.runner.cancel(run_id)
        return await _run_detail(ctx, run_id)

    @post(
        "/{run_id:int}/sheets/{spreadsheet_id:str}/retry",
        operation_id="retrySheet",
        status_code=200,
        responses={404: NOT_FOUND, 409: CONFLICT},
    )
    async def retry_sheet(
        self,
        ctx: NamedDependency[AppContext],
        run_id: FromPath[int],
        spreadsheet_id: FromPath[str],
    ) -> RunDetail:
        """Retry a failed sheet in the same run; recipients already emailed are skipped."""
        await ctx.runner.retry(run_id, spreadsheet_id)
        return await _run_detail(ctx, run_id)

    @post(
        "/{run_id:int}/retry-failed",
        operation_id="retryFailedSheets",
        status_code=200,
        responses={404: NOT_FOUND, 409: CONFLICT},
    )
    async def retry_failed(
        self, ctx: NamedDependency[AppContext], run_id: FromPath[int]
    ) -> RunDetail:
        """Retry every failed sheet in the same run. Recipients already emailed are skipped."""
        await ctx.runner.retry(run_id, None)
        return await _run_detail(ctx, run_id)


async def _run_detail(ctx: AppContext, run_id: int) -> RunDetail:
    data = await ctx.runner.store.run(run_id)
    if data is None:
        raise NotFoundException("run not found")
    (run,) = data.runs
    return views.run_detail(
        run,
        data.sheets[run_id],
        data.counts,
        ctx.runner.config,
        attempts=data.attempts,
        at=dt.datetime.now(dt.UTC),
    )


class ScheduleController(Controller):
    path = "/api/schedule"
    tags = ["schedule"]

    @get(operation_id="getSchedule")
    async def get_schedule(self, ctx: NamedDependency[AppContext]) -> SchedulePage:
        """Return the scheduled runs with their next run times, and whether they are paused."""
        return await _schedule_page(ctx)

    @put(operation_id="updateSchedule")
    async def update_schedule(
        self, ctx: NamedDependency[AppContext], data: JSONBody[ScheduleUpdate]
    ) -> SchedulePage:
        """Pause or resume scheduled runs. Manual runs still start while paused."""
        await ctx.runner.store.set_paused(paused=data.paused)
        logger.info("schedule paused" if data.paused else "schedule resumed")
        return await _schedule_page(ctx)


async def _schedule_page(ctx: AppContext) -> SchedulePage:
    schedule = ctx.runner.config.schedule
    page = await ctx.runner.queue.list_tasks(
        status=("pending", "scheduled"), limit=1000
    )
    queued = {r.task_name: r.scheduled_at or r.queued_at for r in page.items}
    entries = [
        ScheduleEntryView(
            name=entry.name,
            cron=entry.cron,
            mode=entry.mode,
            next_run_at=queued.get(entry.task_name)
            or schedule_config(entry, schedule.timezone).get_next_run(),
        )
        for entry in schedule.runs
    ]
    return SchedulePage(
        paused=await ctx.runner.store.paused(),
        timezone=schedule.timezone,
        entries=entries,
    )


@get("/api/system", operation_id="getSystem", tags=["system"])
async def get_system(ctx: NamedDependency[AppContext]) -> SystemInfo:
    """Return what the running app loaded: schedule, settings and build."""
    options = ctx.runner.config.settings
    settings = ctx.runner.services.settings
    sheets = [s for _, s in ctx.runner.config.sheets()]
    return SystemInfo(
        schedule=await _schedule_page(ctx),
        settings=SettingsView(
            default_recipient_limit=options.default_recipient_limit,
            case_limit_grace=options.case_limit_grace,
            run_retention_days=options.run_retention_days,
            lookup_concurrency=options.lookup_concurrency,
        ),
        n_organizations=len(ctx.runner.config.organizations),
        n_sheets=len(sheets),
        n_enabled_sheets=sum(s.enabled for s in sheets),
        eoir_api_url=settings.eoir_api_url,
        mailgun_domain=settings.mailgun_domain,
        commit=settings.commit,
        started_at=ctx.runner.started_at,
        worker=await _worker_view(ctx),
    )


async def _worker_view(ctx: AppContext) -> WorkerView:
    page = await ctx.runner.queue.list_tasks(status="running", limit=10)
    heartbeats = [r.heartbeat_at for r in page.items if r.heartbeat_at is not None]
    return WorkerView(
        running=ctx.worker is not None and ctx.worker.is_running,
        heartbeat_at=min(heartbeats, default=None),
    )


@get(
    "/health",
    operation_id="health",
    tags=["health"],
    responses={
        503: ResponseSpec(Health, description="Unhealthy", generate_examples=False)
    },
)
async def health(ctx: NamedDependency[AppContext]) -> Response[Health]:
    """Check the app, the database and the worker; 503 when any fails."""
    checks: dict[str, Any] = {}
    try:
        await ctx.runner.store.paused()
        checks["database"] = "ok"
    except Exception:
        logger.exception("health check failed", check="database")
        checks["database"] = "error"
    worker = "error"
    try:
        view = await _worker_view(ctx)
        stale_after = ctx.queue_config.worker.stale_after
        fresh = (
            view.heartbeat_at is None
            or stale_after is None
            or dt.datetime.now(dt.UTC) - view.heartbeat_at
            < dt.timedelta(seconds=stale_after)
        )
        worker = "ok" if view.running and fresh else "error"
    except Exception:
        logger.exception("health check failed", check="worker")
    checks["worker"] = worker
    ok = all(v == "ok" for v in checks.values())
    return Response(
        Health(status="ok" if ok else "error", checks=checks),
        status_code=200 if ok else HTTP_503_SERVICE_UNAVAILABLE,
    )


ROUTE_HANDLERS = [
    SheetsController,
    RunsController,
    ScheduleController,
    get_system,
    health,
]
