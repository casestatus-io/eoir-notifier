"""Litestar app: JSON API, health checks, the built UI, and the in-process queue worker."""

from __future__ import annotations

import importlib.metadata
import tempfile
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import eoir_api_client
import httpx2
import sentry_sdk
import structlog
from litestar import Litestar
from litestar.config.csrf import CSRFConfig
from litestar.di import Provide
from litestar.exceptions import HTTPException, NotFoundException
from litestar.exceptions.responses import create_exception_response
from litestar.openapi import OpenAPIConfig
from litestar.openapi.plugins import JsonRenderPlugin, ScalarRenderPlugin
from litestar.plugins import InitPlugin
from litestar.plugins.structlog import StructlogConfig, StructlogPlugin
from litestar_queues import QueueConfig, QueuePlugin, WorkerConfig
from litestar_queues.backends.sqlspec import SQLSpecBackendConfig
from litestar_vite import (
    PathConfig,
    RuntimeConfig,
    TypeGenConfig,
    ViteConfig,
    VitePlugin,
)
from sentry_sdk.integrations.litestar import LitestarIntegration

from eoir_notifier import db, google
from eoir_notifier.api import ROUTE_HANDLERS, AppContext
from eoir_notifier.config import Config, load_config
from eoir_notifier.notify import Services, process_sheet
from eoir_notifier.settings import Settings, logging_config
from eoir_notifier.tasks import Runner, cancel_removed_schedules, register_tasks

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping

    from litestar.config.app import AppConfig
    from litestar.types import Scope
    from sentry_sdk._types import DataCollectionUserOptions
    from sqlspec.adapters.aiosqlite import AiosqliteConfig

    from eoir_notifier.notify import RunContext
    from eoir_notifier.runs import SheetRun

logger = structlog.get_logger()

# relative to the working directory, like STATIC_DIR
FRONTEND_DIR = Path("frontend")
# Litestar appends a charset again

DAY = 24 * 60 * 60
# eoir-api client's default
HTTP_TIMEOUT = 120

# no request bodies or local variables: they can hold PII
SENTRY_DATA_COLLECTION: DataCollectionUserOptions = {
    "http_bodies": [],
    "stack_frame_variables": False,
    "user_info": False,
}


def build_queue_config(
    db_config: AiosqliteConfig,
    config: Config,
    worker: Mapping[str, Any] | None = None,
) -> QueueConfig:
    return QueueConfig(
        # the queue stores the exception type, not the message
        error_sanitizer=lambda exc, _record: type(exc).__name__,
        queue_backend=SQLSpecBackendConfig(
            sqlspec_config=db_config,
            # SQLite has no push wakeups; the worker polls
            worker_wakeups=None,
        ),
        worker=replace(
            WorkerConfig(
                # one worker inside the app process
                placement="asgi",
                # scheduled and manual runs never overlap
                max_concurrency=1,
                # recovers a run after a crash or hard kill; must exceed 2 heartbeat intervals
                stale_after=120,
                stale_check_interval=30,
                heartbeat_interval=30,
                requeue_on_shutdown=True,
                # a run never finishes in time, so don't wait long before requeueing it
                graceful_shutdown_timeout=10,
                # the longest a queued manual run waits for the worker to notice it
                poll_backoff_max=2,
                # retention is off by default
                terminal_retention=config.settings.run_retention_days * DAY,
            ),
            **(worker or {}),
        ),
    )


async def migrate(settings: Settings, config: Config) -> None:
    db_config = db.create_config(settings.database_path)
    queue_config = build_queue_config(db_config, config)
    backend = queue_config.queue_backend
    if isinstance(backend, SQLSpecBackendConfig):
        backend.configure_migrations(queue_config)
    try:
        await db.migrate(db_config)
    finally:
        await db_config.close_pool()


def create_app(
    settings: Settings | None = None,
    config: Config | None = None,
    *,
    process: Callable[[RunContext, SheetRun], Awaitable[None]] = process_sheet,
    transport: httpx2.MockTransport | None = None,
    worker: Mapping[str, Any] | None = None,
) -> Litestar:
    settings = settings or Settings.from_env()
    config = config or load_config(settings.config_path)
    if settings.sentry_dsn:
        sentry_sdk.init(
            settings.sentry_dsn,
            data_collection=SENTRY_DATA_COLLECTION,
            release=settings.commit,
            integrations=[LitestarIntegration()],
        )

    db_config = db.create_config(settings.database_path)
    http = httpx2.AsyncClient(timeout=HTTP_TIMEOUT, transport=transport)
    # google-auth refreshes tokens synchronously
    auth_http = httpx2.Client(timeout=HTTP_TIMEOUT, transport=transport)
    token = google.TokenSource(settings.google_key, google.AuthRequest(auth_http))
    services = Services(
        store=db.RunStore(db_config),
        settings=settings,
        config=config,
        sheets=google.SheetsClient(http, token),
        eoir=eoir_api_client.AsyncClient(
            settings.eoir_api_url, settings.eoir_api_secret, http_client=http
        ),
        http=http,
    )
    runner = Runner(services, process)
    register_tasks(runner)
    queue_config = build_queue_config(db_config, config, worker)
    ctx = AppContext(runner=runner, queue_config=queue_config)

    @asynccontextmanager
    async def resources(_app: Litestar) -> AsyncGenerator[None]:
        # before the queue opens: it needs its tables
        await db.migrate(db_config)
        try:
            yield
        finally:
            await http.aclose()
            auth_http.close()
            await db_config.close_pool()

    return Litestar(
        route_handlers=ROUTE_HANDLERS,
        dependencies={"ctx": Provide(lambda: ctx, sync_to_thread=False)},
        csrf_config=csrf_config(settings),
        after_exception=[_log_exception],
        # VitePlugin's handler returns an empty body
        exception_handlers={NotFoundException: create_exception_response},
        lifespan=[resources],
        plugins=[
            # QueuePlugin must go before RunnerPlugin
            QueuePlugin(queue_config),
            RunnerPlugin(ctx),
            VitePlugin(vite_config(settings)),
            StructlogPlugin(
                StructlogConfig(
                    structlog_logging_config=logging_config(settings.log_level),
                    # logs headers, cookies and bodies
                    enable_middleware_logging=False,
                )
            ),
        ],
        openapi_config=OpenAPIConfig(
            title="EOIR Notifier Admin",
            version=importlib.metadata.version("eoir-notifier"),
            use_handler_docstrings=True,
            render_plugins=[
                ScalarRenderPlugin(
                    options={
                        "agent": {"disabled": True},
                        "showToolbar": "never",
                        "mcp": {"disabled": True},
                        "hideClientButton": True,
                    },
                ),
                JsonRenderPlugin(),
            ],
        ),
    )


class RunnerPlugin(InitPlugin):
    """Wire the runner to the open queue."""

    def __init__(self, ctx: AppContext) -> None:
        self.ctx = ctx

    def on_app_init(self, app_config: AppConfig) -> AppConfig:
        app_config.lifespan.append(self._lifespan)
        return app_config

    @asynccontextmanager
    async def _lifespan(self, app: Litestar) -> AsyncGenerator[None]:
        ctx = self.ctx
        ctx.runner.service = ctx.queue_config.get_service(app.state)
        ctx.worker = app.state.get(ctx.queue_config.worker_state_key)
        await cancel_removed_schedules(ctx.service, ctx.runner.config)
        logger.info(
            "app started",
            n_organizations=len(ctx.runner.config.organizations),
            schedules=[entry.name for entry in ctx.runner.config.schedule.runs],
        )
        try:
            yield
        finally:
            logger.info("app stopping")


def csrf_config(settings: Settings) -> CSRFConfig:
    """Build the CSRF config: a double-submit cookie the UI echoes in a header."""
    return CSRFConfig(
        secret=settings.csrf_secret,
        # http in dev mode
        cookie_secure=not settings.vite_dev_mode,
        # the UI reads it
        cookie_httponly=False,
        cookie_samesite="lax",
    )


def vite_config(settings: Settings) -> ViteConfig:
    """Build the UI config: Vite's dev server behind the app in dev mode, else the built UI."""
    dev = settings.vite_dev_mode
    return ViteConfig(
        mode="spa",
        dev_mode=dev,
        enabled=dev or (settings.static_dir / "index.html").is_file(),
        paths=PathConfig(
            root=FRONTEND_DIR.resolve(),
            bundle_dir=settings.static_dir.resolve(),
            static_dir="public",
            asset_url="/static/",
        ),
        runtime=RuntimeConfig(
            # writes .litestar.json, which the dev server reads; the image is read-only
            set_environment=dev,
            # an unknown API path is a 404, not the UI
            extra_route_prefixes=("/api",),
        ),
        # `mise run types`: openapi.json, then hey-api with openapi-ts.config.ts
        types=TypeGenConfig(
            output=Path("src/api"),
            generate_routes=False,
            generate_schemas=False,
            generate_page_props=False,
            generate_channels=False,
        ),
    )


def schema_app() -> Litestar:
    """Create the app with placeholder settings, to export the schema without the environment."""
    settings = Settings(
        google_key={},
        eoir_api_url="http://eoir-api.invalid",
        eoir_api_secret="",
        mailgun_api_key="",
        mailgun_domain="",
        email_from_address="",
        database_path=Path(tempfile.gettempdir()) / "eoir-notifier-schema.sqlite",
    )
    return create_app(settings, Config())


async def _log_exception(exc: Exception, scope: Scope) -> None:
    if isinstance(exc, HTTPException) and exc.status_code < 500:
        return
    logger.error(
        "request failed",
        error_type=type(exc).__name__,
        method=scope.get("method"),
        exc_info=exc,
    )
