"""Queue behaviour against the real litestar-queues worker on SQLite."""

from __future__ import annotations

import datetime as dt
import sqlite3

from tests.apphelpers import (
    FakeRun,
    make_client,
    make_config,
    queue_rows,
    wait_for,
    wait_for_run,
)

DAILY = {"name": "daily", "cron": "8 5 * * *"}
DRY_RUN = {"name": "dry-run", "cron": "0 15 * * *", "mode": "dry_run"}


def set_due(db_path, task_name, *, seconds):
    """Move a schedule's pending occurrence to `seconds` from now."""
    due = dt.datetime.now(dt.UTC) + dt.timedelta(seconds=seconds)
    with sqlite3.connect(db_path) as conn:
        updated = conn.execute(
            "UPDATE queue_task SET scheduled_at = ? WHERE task_name = ? AND status = 'scheduled'",
            (due.isoformat(), task_name),
        ).rowcount
    assert updated == 1


def run_ids(db_path):
    with sqlite3.connect(db_path) as conn:
        return [row[0] for row in conn.execute("SELECT id FROM run ORDER BY id")]


def baseline(settings, db_path, schedule):
    """Start and stop the app once, so its schedule occurrences exist."""
    with make_client(settings, db_path, config=make_config(schedule)):
        pass


def statuses(db_path, task_name):
    return [row["status"] for row in queue_rows(db_path, task_name)]


def test_one_function_runs_under_several_task_names(settings, db_path):
    baseline(settings, db_path, [DAILY, DRY_RUN])
    set_due(db_path, "notify.daily", seconds=0.2)
    set_due(db_path, "notify.dry-run", seconds=0.2)
    fake = FakeRun()
    with make_client(
        settings, db_path, config=make_config([DAILY, DRY_RUN]), process=fake
    ) as client:
        wait_for(lambda: len(run_ids(db_path)) == 2)
        runs = [wait_for_run(client, run_id) for run_id in run_ids(db_path)]
        # each completed occurrence schedules the next
        wait_for(
            lambda: statuses(db_path, "notify.dry-run") == ["completed", "scheduled"]
        )
    assert {(r["schedule_name"], r["mode"], r["trigger"]) for r in runs} == {
        ("daily", "normal", "schedule"),
        ("dry-run", "dry_run", "schedule"),
    }
    assert sorted(mode for _, key, mode in fake.calls if key == "sheet-a") == [
        "dry_run",
        "normal",
    ]


def test_changed_cron_takes_effect_on_restart(settings, db_path):
    baseline(settings, db_path, [DAILY])
    with make_client(
        settings, db_path, config=make_config([{"name": "daily", "cron": "0 6 * * *"}])
    ) as client:
        entry = client.get("/api/schedule").json()["entries"][0]
    old, new = queue_rows(db_path, "notify.daily")
    assert old["status"] == "cancelled"
    assert new["status"] == "scheduled"
    # 06:00 Eastern is 11:00 UTC in winter
    assert new["scheduled_at"].startswith(entry["next_run_at"][:10])
    assert "T11:00:00" in new["scheduled_at"]
    assert entry["next_run_at"].endswith("T11:00:00Z")


def test_removed_schedule_entry_does_not_run(settings, db_path):
    baseline(settings, db_path, [DAILY, DRY_RUN])
    set_due(db_path, "notify.dry-run", seconds=0.2)
    fake = FakeRun()
    with make_client(settings, db_path, config=make_config([DAILY]), process=fake):
        wait_for(lambda: statuses(db_path, "notify.dry-run") == ["cancelled"])
        # past the old due time
        wait_for(lambda: dt.datetime.now(dt.UTC) > _due(db_path, "notify.dry-run"))
    assert fake.calls == []
    assert run_ids(db_path) == []


def _due(db_path, task_name):
    (row,) = queue_rows(db_path, task_name)
    return dt.datetime.fromisoformat(row["scheduled_at"]) + dt.timedelta(seconds=0.2)


def test_pause_blocks_scheduled_runs_but_not_manual_ones(settings, db_path):
    with make_client(settings, db_path) as client:
        client.put("/api/schedule", json={"paused": True})
    set_due(db_path, "notify.daily", seconds=0.2)
    fake = FakeRun()
    with make_client(settings, db_path, process=fake) as client:
        wait_for(lambda: statuses(db_path, "notify.daily")[0] == "completed")
        assert run_ids(db_path) == []
        assert client.get("/api/schedule").json()["paused"] is True

        run_id = client.post("/api/runs", json={}).json()["id"]
        assert wait_for_run(client, run_id)["status"] == "completed"


def test_run_missed_while_down_is_skipped(settings, db_path):
    baseline(settings, db_path, [DAILY])
    set_due(db_path, "notify.daily", seconds=-60)
    fake = FakeRun()
    with make_client(settings, db_path, process=fake):
        wait_for(
            lambda: statuses(db_path, "notify.daily") == ["completed", "scheduled"]
        )
    assert fake.calls == []
    assert run_ids(db_path) == []


def test_shutdown_requeues_the_run_and_restart_resumes_the_same_run(settings, db_path):
    first = FakeRun()
    first.hold()
    with make_client(settings, db_path, process=first) as client:
        run_id = client.post("/api/runs", json={}).json()["id"]
        wait_for(first.started.is_set)
    first.release()
    (task,) = queue_rows(db_path, "notify-run")
    assert task["status"] == "pending"

    second = FakeRun()
    with make_client(settings, db_path, process=second) as client:
        run = wait_for_run(client, run_id)
        listed = client.get("/api/runs").json()["runs"]
    assert run["status"] == "completed"
    assert [call[:2] for call in second.calls] == [
        (run_id, "sheet-a"),
        (run_id, "sheet-b"),
    ]
    assert [r["id"] for r in listed] == [run_id]
    (task,) = queue_rows(db_path, "notify-run")
    assert task["status"] == "completed"


def test_stale_running_task_is_recovered_and_resumes_the_same_run(settings, db_path):
    first = FakeRun()
    first.hold()
    with make_client(settings, db_path, process=first) as client:
        run_id = client.post("/api/runs", json={}).json()["id"]
        wait_for(first.started.is_set)
    first.release()
    # as a hard kill leaves it: running, owned by a dead worker, no heartbeat
    stale = (dt.datetime.now(dt.UTC) - dt.timedelta(minutes=10)).isoformat()
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE queue_task SET status = 'running', worker_id = 'dead',"
            " started_at = ?, heartbeat_at = ? WHERE task_name = 'notify-run'",
            (stale, stale),
        )

    second = FakeRun()
    with make_client(settings, db_path, process=second) as client:
        run = wait_for_run(client, run_id)
    assert run["status"] == "completed"
    assert [call[:2] for call in second.calls] == [
        (run_id, "sheet-a"),
        (run_id, "sheet-b"),
    ]
    (task,) = queue_rows(db_path, "notify-run")
    assert task["status"] == "completed"


def test_run_whose_task_died_fails_and_does_not_block_new_runs(settings, db_path):
    first = FakeRun()
    first.hold()
    with make_client(settings, db_path, process=first) as client:
        run_id = client.post("/api/runs", json={}).json()["id"]
        wait_for(first.started.is_set)
    first.release()
    # stale with no retries left: the queue gives up on it
    stale = (dt.datetime.now(dt.UTC) - dt.timedelta(minutes=10)).isoformat()
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE queue_task SET status = 'running', worker_id = 'dead',"
            " started_at = ?, heartbeat_at = ?, retry_count = retry_count + max_retries"
            " WHERE task_name = 'notify-run'",
            (stale, stale),
        )

    with make_client(settings, db_path) as client:
        assert wait_for_run(client, run_id, "failed")["error_type"] == "TaskDied"
        assert client.post("/api/runs", json={}).status_code == 201


def test_cleanup_prunes_old_runs(settings, db_path):
    with make_client(settings, db_path) as client:
        old_run = client.post("/api/runs", json={}).json()["id"]
        wait_for_run(client, old_run)
        new_run = client.post("/api/runs", json={}).json()["id"]
        wait_for_run(client, new_run)
    long_ago = (dt.datetime.now(dt.UTC) - dt.timedelta(days=400)).isoformat()
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE run SET created_at = ? WHERE id = ?", (long_ago, old_run))
    set_due(db_path, "cleanup", seconds=0.2)
    with make_client(settings, db_path):
        wait_for(lambda: statuses(db_path, "cleanup")[0] == "completed")
    assert run_ids(db_path) == [new_run]


def test_run_past_its_timeout_is_cancelled(settings, db_path, monkeypatch):
    monkeypatch.setattr("eoir_notifier.tasks.RUN_TIMEOUT", 0.5)
    fake = FakeRun()
    fake.hold()
    with make_client(settings, db_path, process=fake) as client:
        run_id = client.post("/api/runs", json={}).json()["id"]
        run = wait_for_run(client, run_id)
        fake.release()
        wait_for(lambda: statuses(db_path, "notify-run")[0] in {"failed", "completed"})
        again = client.get(f"/api/runs/{run_id}").json()
    assert run["status"] == "cancelled"
    assert run["cancel_requested"] is True
    assert [s["state"] for s in run["sheets"]] == ["cancelled", "cancelled"]
    assert again["status"] == "cancelled"
    assert [call[:2] for call in fake.calls] == [(run_id, "sheet-a")]
