from __future__ import annotations

import base64
import json
import logging
import sys

import environs
import httpx2
import pytest
import structlog

from eoir_notifier.settings import Settings, configure_logging

REQUIRED_ENV = {
    "GOOGLE_KEY_JSON": base64.b64encode(
        json.dumps({"type": "service_account"}).encode()
    ).decode(),
    "EOIR_API_SECRET": "secret",
    "MAILGUN_API_KEY": "mg-key",
    "MAILGUN_DOMAIN": "mg.example.com",
    "EMAIL_FROM_ADDRESS": "eoir@example.com",
}


@pytest.fixture
def required_env(monkeypatch):
    # ignore a developer's .env
    monkeypatch.setattr(environs.Env, "read_env", lambda *args, **kwargs: None)
    for name, value in REQUIRED_ENV.items():
        monkeypatch.setenv(name, value)


class TestFromEnv:
    def test_minimal(self, required_env):
        settings = Settings.from_env()
        assert settings.google_key == {"type": "service_account"}
        assert settings.eoir_api_url == "https://eoir.casestatus.io"
        assert settings.sentry_dsn is None

    @pytest.mark.parametrize("name", sorted(REQUIRED_ENV))
    def test_missing_required_variable_refuses_to_start(
        self, required_env, monkeypatch, name
    ):
        monkeypatch.delenv(name)
        with pytest.raises(environs.EnvValidationError, match=name):
            Settings.from_env()

    @pytest.mark.parametrize("name", sorted(REQUIRED_ENV))
    def test_blank_required_variable_refuses_to_start(
        self, required_env, monkeypatch, name
    ):
        monkeypatch.setenv(name, "")
        with pytest.raises(environs.EnvValidationError, match=name):
            Settings.from_env()

    def test_blank_optional_variables_use_defaults(self, required_env, monkeypatch):
        # an unset repo var reaches the workflow env as ""
        for name in ("SUPPORT_URL", "EOIR_API_URL", "CONFIG_PATH", "PORT", "LOG_LEVEL"):
            monkeypatch.setenv(name, " ")
        settings = Settings.from_env()
        assert settings.support_url is None
        assert settings.eoir_api_url == Settings.eoir_api_url
        assert settings.config_path == Settings.config_path
        assert settings.port == Settings.port
        assert settings.log_level == logging.INFO


# built rather than written out, so rich's source-snippet rendering can't be
# what puts it in the output
SENSITIVE = "A" + "".join(str(digit) for digit in range(9))


def lookup(a_number):
    raise RuntimeError("kaboom")


class TestConfigureLogging:
    @pytest.fixture(autouse=True)
    def _restore_defaults(self):
        yield
        structlog.reset_defaults()
        logging.getLogger().handlers.clear()

    def test_console_tracebacks_omit_locals(self, capsys, monkeypatch):
        monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
        configure_logging()
        try:
            lookup(SENSITIVE)
        except RuntimeError:
            structlog.get_logger().exception("lookup crashed")

        out = capsys.readouterr().out
        assert "kaboom" in out
        assert SENSITIVE not in out

    def test_json_tracebacks_omit_locals(self, capsys):
        configure_logging()
        try:
            lookup(SENSITIVE)
        except RuntimeError:
            structlog.get_logger().exception("lookup crashed", run_id=7)

        line = json.loads(capsys.readouterr().out)
        assert line["event"] == "lookup crashed"
        assert line["level"] == "error"
        assert line["run_id"] == 7
        assert "timestamp" in line
        assert "kaboom" in line["exception"]
        assert SENSITIVE not in json.dumps(line)

    def test_stdlib_logs_are_json_with_context_and_extra(self, capsys):
        configure_logging()
        with structlog.contextvars.bound_contextvars(run_id=7):
            try:
                lookup(SENSITIVE)
            except RuntimeError:
                logging.getLogger("litestar_queues").exception(
                    "task failed", extra={"task_id": "t1"}
                )

        line = json.loads(capsys.readouterr().out)
        assert line["event"] == "task failed"
        assert line["level"] == "error"
        assert line["logger"] == "litestar_queues"
        assert line["run_id"] == 7
        assert line["task_id"] == "t1"
        assert "timestamp" in line
        assert "kaboom" in line["exception"]
        assert SENSITIVE not in json.dumps(line)

    def test_http_request_urls_are_not_logged(self, capsys):
        configure_logging()
        transport = httpx2.MockTransport(lambda _: httpx2.Response(200))
        httpx2.Client(transport=transport).get(f"https://example.com/{SENSITIVE}")

        assert capsys.readouterr().out == ""

    def test_log_level_filters_both(self, capsys):
        configure_logging(logging.WARNING)
        structlog.get_logger().info("quiet")
        logging.getLogger("uvicorn.access").info("quiet too")
        structlog.get_logger().warning("loud")

        lines = capsys.readouterr().out.splitlines()
        assert [json.loads(line)["event"] for line in lines] == ["loud"]
