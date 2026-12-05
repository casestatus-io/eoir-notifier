"""Service commands: serve and migrate."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import sys

import environs
import uvicorn
from litestar_vite import VitePlugin

from eoir_notifier.config import ConfigError, load_config
from eoir_notifier.settings import Settings, configure_logging


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="eoir-notifier")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("serve", help="run the web app and the worker")
    commands.add_parser("migrate", help="apply database migrations")
    args = parser.parse_args(argv)

    try:
        settings = Settings.from_env()
        configure_logging(settings.log_level)
        config = load_config(settings.config_path)
    except (environs.EnvValidationError, ConfigError) as exc:
        sys.exit(f"error: {exc}")
    if args.command == "migrate":
        from eoir_notifier.app import migrate  # noqa: PLC0415

        asyncio.run(migrate(settings, config))
        return

    from eoir_notifier.app import create_app  # noqa: PLC0415

    app = create_app(settings, config)
    vite = app.plugins.get(VitePlugin)
    # starts Vite in dev mode, as `litestar run` would
    with (
        vite.server_lifespan(app)
        if settings.vite_dev_mode
        else contextlib.nullcontext()
    ):
        uvicorn.run(
            app,
            host=settings.host,
            port=settings.port,
            log_config=None,
            # request paths hold full sheet keys
            access_log=False,
            # the worker requeues a run on shutdown; give it the time it needs
            timeout_graceful_shutdown=30,
        )
