from __future__ import annotations

import json
import socket
from contextlib import asynccontextmanager
from pathlib import Path

import httpx2
import pytest

from eoir_notifier import db, eoir, google
from eoir_notifier.config import parse_config
from eoir_notifier.settings import Settings
from tests.fakes import (
    EOIR_API_URL,
    GOOGLE_KEY,
    MAILGUN_API_KEY,
    FakeMail,
    fake_transport,
)

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def _block_network(monkeypatch):
    """Prevent any test from making real network connections."""

    def _blocked_connect(*args, **kwargs):
        raise RuntimeError(
            "Tests must not make real network connections. A mock may be missing."
        )

    # patch connecting, not creating: asyncio's loops need a local socketpair
    monkeypatch.setattr(socket.socket, "connect", _blocked_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", _blocked_connect)


@pytest.fixture(autouse=True)
def sleeps(monkeypatch) -> list[float]:
    """Record retry waits instead of sleeping."""
    slept: list[float] = []

    async def sleep(delay: float) -> None:
        slept.append(delay)

    monkeypatch.setattr(eoir, "sleep", sleep)
    monkeypatch.setattr(google, "sleep", sleep)
    return slept


@asynccontextmanager
async def open_store(db_path: Path):
    """Migrate the database and yield a store over it."""
    config = db.create_config(db_path)
    await db.migrate(config)
    try:
        yield db.RunStore(config)
    finally:
        await config.close_pool()


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "data" / "eoir-notifier.sqlite"


@pytest.fixture
async def store(db_path):
    async with open_store(db_path) as store:
        yield store


@pytest.fixture
def settings():
    return Settings(
        google_key=GOOGLE_KEY,
        eoir_api_url=EOIR_API_URL,
        eoir_api_secret="fake-secret",
        mailgun_api_key=MAILGUN_API_KEY,
        mailgun_domain="mg.example.com",
        email_from_address="eoir-notifier@example.com",
    )


@pytest.fixture
def config():
    return parse_config(
        {
            "organizations": [
                {
                    "name": "Acme Legal Aid",
                    "sheets": [
                        {"spreadsheet_id": "fake-spreadsheet-id", "label": "Lawyer A"}
                    ],
                }
            ]
        }
    )


@pytest.fixture
def mail():
    return FakeMail()


@pytest.fixture
def http(mail):
    """Return the HTTP client a run sends email through."""
    return httpx2.AsyncClient(transport=fake_transport(mail=mail))


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURES_DIR / name).read_text())


@pytest.fixture
def case_response():
    def _build(**section_overrides):
        data = load_fixture("case_response.json")
        for section, overrides in section_overrides.items():
            if overrides is None:
                data["acis"][section] = {}
            else:
                data["acis"][section] |= overrides
        return data

    return _build
