from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
from dataclasses import dataclass
from pathlib import Path

import environs
import structlog
from litestar.logging.config import (
    LoggingConfig,
    StructLoggingConfig,
    default_structlog_standard_lib_processors,
)


@dataclass
class Settings:
    """Secrets and environment. Organizations, sheets and schedule live in config.toml."""

    google_key: dict
    eoir_api_secret: str
    mailgun_api_key: str
    mailgun_domain: str
    email_from_address: str
    eoir_api_url: str = "https://eoir.casestatus.io"
    config_path: Path = Path("config.toml")
    database_path: Path = Path("data/eoir-notifier.sqlite")
    support_url: str | None = None
    sentry_dsn: str | None = None
    log_level: int = logging.INFO
    host: str = "127.0.0.1"
    port: int = 8000
    # built UI; served when it has an index.html
    static_dir: Path = Path("frontend/dist")
    # serve the UI from Vite's dev server, with HMR
    vite_dev_mode: bool = False
    # set at image build time
    commit: str | None = None

    @classmethod
    def from_env(cls) -> Settings:
        """Read settings from the environment; raise listing every missing variable."""
        env = environs.Env(eager=False, ignore_empty=True)
        # from the working directory, not this file's
        env.read_env(".env")
        google_key_json = env.str("GOOGLE_KEY_JSON")
        settings = cls(
            google_key={},
            eoir_api_url=env.str("EOIR_API_URL", cls.eoir_api_url),
            eoir_api_secret=env.str("EOIR_API_SECRET"),
            mailgun_api_key=env.str("MAILGUN_API_KEY"),
            mailgun_domain=env.str("MAILGUN_DOMAIN"),
            email_from_address=env.str("EMAIL_FROM_ADDRESS"),
            config_path=env.path("CONFIG_PATH", cls.config_path),
            database_path=env.path("DATABASE_PATH", cls.database_path),
            support_url=env.str("SUPPORT_URL", None),
            sentry_dsn=env.str("SENTRY_DSN", None),
            log_level=env.log_level("LOG_LEVEL", logging.INFO),
            host=env.str("HOST", cls.host),
            port=env.int("PORT", cls.port),
            static_dir=env.path("STATIC_DIR", cls.static_dir),
            vite_dev_mode=env.bool("VITE_DEV_MODE", False),
            commit=env.str("GIT_COMMIT", None),
        )
        env.seal()
        settings.google_key = json.loads(
            base64.b64decode(google_key_json).decode("utf-8")
        )
        return settings

    @property
    def csrf_secret(self) -> str:
        """Derive the CSRF signing secret from the eoir-api secret."""
        return hmac.new(
            self.eoir_api_secret.encode(), b"eoir-notifier csrf", hashlib.sha256
        ).hexdigest()


def logging_config(log_level: int = logging.INFO) -> StructLoggingConfig:
    """Build the logging config: JSON lines, or pretty on a TTY; tracebacks omit locals (PII)."""
    config = StructLoggingConfig(
        wrapper_class=structlog.make_filtering_bound_logger(log_level),
        # tests reconfigure structlog to capture logs
        cache_logger_on_first_use=False,
        # app.py logs `request failed`
        log_exceptions="never",
    )
    as_json = config.as_json()
    level = logging.getLevelName(log_level)
    # stdlib loggers: uvicorn and the queue, which logs ids as `extra`
    processors = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_logger_name,
        *([structlog.processors.format_exc_info] if as_json else []),
        *default_structlog_standard_lib_processors(as_json=as_json),
    ]
    # no queue handler: it would fold tracebacks into `event` and drop contextvars
    config.standard_lib_logging_config = LoggingConfig(
        formatters={
            "standard": {
                "()": structlog.stdlib.ProcessorFormatter,
                "processors": processors,
            }
        },
        handlers={
            "console": {
                "class": "logging.StreamHandler",
                "stream": "ext://sys.stdout",
                "formatter": "standard",
            }
        },
        root={"handlers": ["console"], "level": level},
        loggers={
            "litestar": {"level": level, "propagate": True},
            # logs request URLs at INFO: full spreadsheet IDs and tab names
            "httpx2": {
                "level": logging.getLevelName(max(log_level, logging.WARNING)),
                "propagate": True,
            },
        },
    )
    return config


def configure_logging(log_level: int = logging.INFO) -> None:
    """Configure structlog and stdlib logging before or without the app."""
    config = logging_config(log_level)
    config.configure()
    if config.standard_lib_logging_config:
        config.standard_lib_logging_config.configure()
