"""Build the app against a temporary database, with a fake per-sheet step."""

from __future__ import annotations

import asyncio
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Self

from litestar.testing import TestClient

from eoir_notifier.app import create_app
from eoir_notifier.config import parse_config
from eoir_notifier.notify import RunCancelledError
from tests.fakes import TRACKED_ROW, FakeMail, eoir_api, fake_transport, make_sheets

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from tests.fakes import FakeSheets

FAST = {
    "stale_after": 0.3,
    "stale_check_interval": 0.1,
    "heartbeat_interval": 0.1,
    "graceful_shutdown_timeout": 0.2,
    "poll_backoff_max": 0.1,
}
ALL_SHEETS = ("sheet-a", "sheet-b", "sheet-c")
WAIT = 15
# the CSRF cookie is Secure
BASE_URL = "https://testserver.local"


def make_config(schedule: list[dict] | None = None):
    return parse_config(
        {
            "schedule": {
                "runs": schedule
                if schedule is not None
                else [{"name": "daily", "cron": "8 5 * * *"}]
            },
            "organizations": [
                {
                    "name": "Acme Legal Aid",
                    "case_limit": 100,
                    "sheets": [
                        {"spreadsheet_id": "sheet-a", "label": "Lawyer A"},
                        {"spreadsheet_id": "sheet-b", "label": "Lawyer B"},
                    ],
                },
                {
                    "name": "Globex Clinic",
                    "recipient_limit": 1,
                    "sheets": [
                        {
                            "spreadsheet_id": "sheet-c",
                            "label": "Detained",
                            "enabled": False,
                        }
                    ],
                },
            ],
        }
    )


@dataclass
class FakeRun:
    """Stands in for notify.process_sheet: 3 cases, 1 change, or a failure.

    Each sheet waits for `gate`, set from the test's thread, so a test can hold
    a run mid-flight.
    """

    fail: set[str] = field(default_factory=set)
    gate: threading.Event = field(default_factory=threading.Event)
    started: threading.Event = field(default_factory=threading.Event)
    # (run id, spreadsheet id, mode)
    calls: list[tuple[int, str, str]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.gate.set()

    def hold(self) -> None:
        self.gate.clear()

    def release(self) -> None:
        self.gate.set()

    async def __call__(self, ctx, sheet_run):
        key = sheet_run.spreadsheet_id
        self.calls.append((ctx.run_id, key, str(ctx.mode)))
        self.started.set()
        while not self.gate.is_set():  # noqa: ASYNC110 - set from another thread
            await asyncio.sleep(0.01)
        store = ctx.services.store
        await store.sheet_started(ctx.run_id, key, cases_total=3)
        if await store.update_progress(ctx.run_id, key, 3):
            raise RunCancelledError
        if key in self.fail:
            raise RuntimeError
        await store.mark_done(ctx.run_id, key, n_changes=1, n_errors=0)


def make_client(
    settings,
    db_path: Path,
    *,
    config=None,
    process: Callable | None = None,
    sheets: FakeSheets | None = None,
    eoir: Callable | None = None,
    mail: FakeMail | None = None,
) -> TestClient:
    settings.database_path = db_path
    transport = fake_transport(
        sheets=sheets or make_sheets([TRACKED_ROW], keys=ALL_SHEETS),
        mail=mail or FakeMail(),
        eoir=eoir or eoir_api(),
    )
    app = create_app(
        settings,
        config or make_config(),
        process=process or FakeRun(),
        transport=transport,
        worker=FAST,
    )
    return CsrfTestClient(app, base_url=BASE_URL)


class CsrfTestClient(TestClient):
    """Send the CSRF cookie's token in the header, as the UI does."""

    def __enter__(self) -> Self:
        super().__enter__()
        self.get("/health")
        self.headers["x-csrftoken"] = self.cookies["csrftoken"]
        return self


def wait_for(condition: Callable[[], object], timeout: float = WAIT) -> Any:
    """Poll until `condition` returns something truthy, and return it."""
    for _ in range(int(timeout / 0.02)):
        if result := condition():
            return result
        time.sleep(0.02)
    raise AssertionError("timed out")


def wait_for_run(client: TestClient, run_id: int, *statuses: str) -> dict:
    statuses = statuses or ("completed", "failed", "cancelled")
    return wait_for(
        lambda: (
            (body := client.get(f"/api/runs/{run_id}").json())["status"] in statuses
            and body
        )
    )


def queue_rows(db_path: Path, task_name: str) -> list[dict]:
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM queue_task WHERE task_name = ? ORDER BY created_at",
            (task_name,),
        ).fetchall()
    return [dict(row) for row in rows]
