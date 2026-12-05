from __future__ import annotations

import datetime as dt
import sqlite3

import pytest
import time_machine

from eoir_notifier.config import Mode
from eoir_notifier.runs import RunStatus, SheetStatus, Trigger

pytestmark = pytest.mark.anyio

SHEETS = ["key-a", "key-b"]


async def create(store, sheets=SHEETS, **kwargs):
    return await store.create_run(
        **{"trigger": Trigger.MANUAL, "mode": Mode.NORMAL, "refresh": False} | kwargs,
        sheets=sheets,
    )


async def test_database_is_in_wal_mode(store, db_path):
    await create(store)
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


async def test_delivery_is_recorded_once(store):
    run_id = await create(store)

    await store.record_delivery(run_id, "key-a", 2)
    await store.record_delivery(run_id, "key-a", 2)
    await store.record_delivery(run_id, "key-a", 3)

    assert await store.delivered_rows(run_id, "key-a") == {2, 3}
    assert (await store.sheet_runs(run_id))[0].emails_sent == 2


async def test_retry_requeues_only_the_named_failed_sheets(store):
    run_id = await create(store)
    await store.mark_failed(run_id, "key-a", "SendError")
    await store.mark_failed(run_id, "key-b", "RuntimeError")
    await store.finish_run(run_id, RunStatus.FAILED, "OSError")

    await store.retry_sheets(run_id, ["key-a"])

    sheet_a, sheet_b = await store.sheet_runs(run_id)
    assert (sheet_a.status, sheet_a.error_type) == (SheetStatus.PENDING, None)
    assert sheet_b.status is SheetStatus.FAILED
    run = await store.get_run(run_id)
    assert run is not None
    assert run.status is RunStatus.QUEUED
    assert run.error_type is None


async def test_failing_a_task_fails_only_its_active_run(store):
    active = await create(store, task_id="task-1")
    done = await create(store, task_id="task-2")
    await store.finish_run(done, RunStatus.COMPLETED)

    assert await store.fail_task_run("task-1", "TaskDied") == active
    assert await store.fail_task_run("task-2", "TaskDied") is None
    assert await store.active_run() is None


async def test_prune_deletes_old_runs_with_their_sheets_and_deliveries(store, db_path):
    with time_machine.travel(dt.datetime(2026, 1, 1, tzinfo=dt.UTC)):
        old = await create(store, sheets=SHEETS[:1])
        await store.record_delivery(old, "key-a", 2)
    with time_machine.travel(dt.datetime(2026, 3, 1, tzinfo=dt.UTC)):
        kept = await create(store, sheets=[])

    assert await store.prune(dt.datetime(2026, 2, 1, tzinfo=dt.UTC)) == 1

    assert await store.get_run(old) is None
    assert await store.get_run(kept) is not None
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT count(*) FROM delivery").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM sheet_run").fetchone()[0] == 0
