"""SQLite through sqlspec on aiosqlite: config, migrations and the run store."""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import msgspec
from sqlspec.adapters.aiosqlite import AiosqliteConfig

from eoir_notifier.runs import (
    Run,
    RunStatus,
    SheetAttempt,
    SheetCount,
    SheetRun,
    SheetStatus,
    Trigger,
)

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Sequence

    from sqlspec.adapters.aiosqlite import AiosqliteDriver

    from eoir_notifier.config import Mode

MIGRATIONS_DIR = Path(__file__).parent / "migrations"

ACTIVE = (str(RunStatus.QUEUED), str(RunStatus.RUNNING))
SELECT_RUN = "SELECT * FROM run WHERE id = ?"
SELECT_ACTIVE_RUN = "SELECT * FROM run WHERE status IN (?, ?) ORDER BY id DESC LIMIT 1"
SELECT_SHEET_RUNS = (
    "SELECT * FROM sheet_run WHERE run_id IN (SELECT value FROM json_each(?))"
    " ORDER BY run_id, position"
)
SELECT_SHEET_ATTEMPTS = (
    "SELECT spreadsheet_id, sheet_attempt.error_type, sheet_attempt.finished_at"
    " FROM sheet_attempt JOIN sheet_run ON sheet_run.id = sheet_attempt.sheet_run_id"
    " WHERE run_id = ? ORDER BY sheet_attempt.id"
)
SELECT_SHEET_COUNTS = "SELECT * FROM sheet_count"


def create_config(db_path: Path) -> AiosqliteConfig:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    return AiosqliteConfig(
        # sqlspec's default optimizations put file databases in WAL mode,
        # so progress writes don't block reads
        connection_config={"database": str(db_path), "enable_foreign_keys": True},
        migration_config={"script_location": str(MIGRATIONS_DIR)},
    )


async def migrate(config: AiosqliteConfig) -> None:
    await config.migrate_up(use_logger=True, summary_only=True)


def iso(value: dt.datetime | None) -> str | None:
    return value.astimezone(dt.UTC).isoformat() if value else None


def json_list(values: Iterable[object]) -> str:
    """Encode values for `json_each(?)`."""
    return msgspec.json.encode(list(values)).decode()


def to_list[T](rows: Sequence[dict[str, Any]], cls: type[T]) -> list[T]:
    return [msgspec.convert(row, cls, strict=False) for row in rows]


def sheet_runs_by_run(rows: Sequence[dict[str, Any]]) -> dict[int, list[SheetRun]]:
    by_run: dict[int, list[SheetRun]] = defaultdict(list)
    for sheet_run in to_list(rows, SheetRun):
        by_run[sheet_run.run_id].append(sheet_run)
    return by_run


def counts_by_key(rows: Sequence[dict[str, Any]]) -> dict[str, SheetCount]:
    return {count.spreadsheet_id: count for count in to_list(rows, SheetCount)}


def _run(row: dict[str, Any] | None) -> Run | None:
    return msgspec.convert(row, Run, strict=False) if row else None


@dataclass(frozen=True)
class RunData:
    runs: list[Run]
    sheets: dict[int, list[SheetRun]]
    counts: dict[str, SheetCount]
    active: Run | None = None
    # failed attempts by spreadsheet ID; loaded for a single run only
    attempts: dict[str, list[SheetAttempt]] = field(default_factory=dict)


@dataclass(frozen=True)
class RunStore:
    """Runs, their sheets, deliveries, sheet counts and the schedule's pause flag."""

    config: AiosqliteConfig

    def _session(self):
        return self.config.provide_session()

    async def create_run(
        self,
        *,
        trigger: Trigger,
        mode: Mode,
        refresh: bool,
        sheets: Sequence[str],
        task_id: str | None = None,
        schedule_name: str | None = None,
    ) -> int:
        """Create a run with its pending sheets; return the existing run for a known task id."""
        async with self._session() as db, db.transaction():
            run_id = await db.select_value_or_none(
                "INSERT INTO run (task_id, trigger, schedule_name, mode, refresh, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (task_id) DO NOTHING RETURNING id",
                task_id,
                str(trigger),
                schedule_name,
                str(mode),
                int(refresh),
                iso(dt.datetime.now(dt.UTC)),
            )
            if run_id is not None and sheets:
                await db.execute_many(
                    "INSERT INTO sheet_run (run_id, position, spreadsheet_id) VALUES (?, ?, ?)",
                    [
                        (run_id, position, spreadsheet_id)
                        for position, spreadsheet_id in enumerate(sheets)
                    ],
                )
        if run_id is None and task_id is not None:
            run_id = await self.run_for_task(task_id)
        if run_id is None:
            raise RuntimeError("run not created")
        return int(run_id)

    async def run_for_task(self, task_id: str) -> int | None:
        async with self._session() as db:
            run_id = await db.select_value_or_none(
                "SELECT id FROM run WHERE task_id = ?", task_id
            )
        return None if run_id is None else int(run_id)

    async def set_task_id(self, run_id: int, task_id: str) -> None:
        await self._execute("UPDATE run SET task_id = ? WHERE id = ?", task_id, run_id)

    async def get_run(self, run_id: int) -> Run | None:
        async with self._session() as db:
            return _run(await db.select_one_or_none(SELECT_RUN, run_id))

    async def active_run(self) -> Run | None:
        async with self._session() as db:
            return _run(await db.select_one_or_none(SELECT_ACTIVE_RUN, *ACTIVE))

    async def start_run(self, run_id: int) -> Run:
        now = iso(dt.datetime.now(dt.UTC))
        async with self._session() as db:
            run = _run(
                await db.select_one_or_none(
                    "UPDATE run SET status = ?, started_at = coalesce(started_at, ?),"
                    # a finished run is starting a retry: the time since is idle
                    " idle_seconds = idle_seconds + coalesce("
                    "(julianday(?) - julianday(finished_at)) * 86400, 0),"
                    " finished_at = NULL, error_type = NULL WHERE id = ? RETURNING *",
                    str(RunStatus.RUNNING),
                    now,
                    now,
                    run_id,
                )
            )
        if run is None:
            raise LookupError(f"run {run_id} not found")
        return run

    async def finish_run(
        self, run_id: int, status: RunStatus, error_type: str | None = None
    ) -> None:
        await self._execute(
            "UPDATE run SET status = ?, finished_at = ?, error_type = ? WHERE id = ?",
            str(status),
            iso(dt.datetime.now(dt.UTC)),
            error_type,
            run_id,
        )

    async def fail_task_run(self, task_id: str, error_type: str) -> int | None:
        """Mark the active run of a queue task failed; return its id."""
        async with self._session() as db:
            run_id = await db.select_value_or_none(
                "UPDATE run SET status = ?, finished_at = ?, error_type = ?"
                " WHERE task_id = ? AND status IN (?, ?) RETURNING id",
                str(RunStatus.FAILED),
                iso(dt.datetime.now(dt.UTC)),
                error_type,
                task_id,
                *ACTIVE,
            )
        return None if run_id is None else int(run_id)

    async def request_cancel(self, run_id: int) -> None:
        await self._execute("UPDATE run SET cancel_requested = 1 WHERE id = ?", run_id)

    async def cancel_run(self, run_id: int) -> None:
        """Cancel the run's unfinished sheets and finish it as cancelled."""
        at = iso(dt.datetime.now(dt.UTC))
        async with self._session() as db, db.transaction():
            await db.execute(
                "UPDATE sheet_run SET status = ?, finished_at = ?"
                " WHERE run_id = ? AND status IN (?, ?)",
                str(SheetStatus.CANCELLED),
                at,
                run_id,
                str(SheetStatus.PENDING),
                str(SheetStatus.EMAILED),
            )
            await db.execute(
                "UPDATE run SET status = ?, finished_at = ?, cancel_requested = 1"
                " WHERE id = ?",
                str(RunStatus.CANCELLED),
                at,
                run_id,
            )

    async def cancel_requested(self, run_id: int) -> bool:
        async with self._session() as db:
            return bool(
                await db.select_value(
                    "SELECT cancel_requested FROM run WHERE id = ?", run_id
                )
            )

    async def retry_sheets(self, run_id: int, spreadsheet_ids: Collection[str]) -> None:
        """Requeue failed sheets, keeping deliveries and a record of each failed attempt."""
        failed = (run_id, str(SheetStatus.FAILED), json_list(spreadsheet_ids))
        async with self._session() as db, db.transaction():
            await db.execute(
                "INSERT INTO sheet_attempt"
                " (sheet_run_id, error_type, cases_done, started_at, finished_at)"
                " SELECT id, error_type, cases_done, started_at, finished_at"
                " FROM sheet_run WHERE run_id = ? AND status = ?"
                " AND spreadsheet_id IN (SELECT value FROM json_each(?))",
                *failed,
            )
            await db.execute(
                "UPDATE sheet_run SET status = ?, error_type = NULL, started_at = NULL,"
                " finished_at = NULL WHERE run_id = ? AND status = ?"
                " AND spreadsheet_id IN (SELECT value FROM json_each(?))",
                str(SheetStatus.PENDING),
                *failed,
            )
            await db.execute(
                "UPDATE run SET status = ?, cancel_requested = 0, error_type = NULL"
                " WHERE id = ?",
                str(RunStatus.QUEUED),
                run_id,
            )

    async def sheet_runs(self, run_id: int) -> list[SheetRun]:
        async with self._session() as db:
            rows = await db.select(SELECT_SHEET_RUNS, json_list([run_id]))
        return to_list(rows, SheetRun)

    async def sheet_started(
        self, run_id: int, spreadsheet_id: str, *, cases_total: int
    ) -> None:
        await self._update(
            run_id,
            spreadsheet_id,
            "cases_total = ?, cases_done = 0, started_at = coalesce(started_at, ?)",
            cases_total,
            iso(dt.datetime.now(dt.UTC)),
        )

    async def update_progress(
        self, run_id: int, spreadsheet_id: str, cases_done: int
    ) -> bool:
        """Record cases done; return whether the run's cancel was requested."""
        async with self._session() as db:
            return bool(
                await db.select_value(
                    "UPDATE sheet_run SET cases_done = ? WHERE run_id = ? AND spreadsheet_id = ?"
                    " RETURNING (SELECT cancel_requested FROM run WHERE run.id = sheet_run.run_id)",
                    cases_done,
                    run_id,
                    spreadsheet_id,
                )
            )

    async def mark_emailed(self, run_id: int, spreadsheet_id: str) -> None:
        await self._update(
            run_id, spreadsheet_id, "status = ?", str(SheetStatus.EMAILED)
        )

    async def mark_done(
        self, run_id: int, spreadsheet_id: str, *, n_changes: int, n_errors: int
    ) -> None:
        await self._finish(
            run_id,
            spreadsheet_id,
            SheetStatus.DONE,
            "n_changes = ?, n_errors = ?",
            n_changes,
            n_errors,
        )

    async def mark_failed(
        self, run_id: int, spreadsheet_id: str, error_type: str
    ) -> None:
        await self._finish(
            run_id, spreadsheet_id, SheetStatus.FAILED, "error_type = ?", error_type
        )

    async def mark_skipped(self, run_id: int, spreadsheet_id: str, reason: str) -> None:
        await self._finish(
            run_id, spreadsheet_id, SheetStatus.SKIPPED, "skip_reason = ?", reason
        )

    async def delivered_rows(self, run_id: int, spreadsheet_id: str) -> set[int]:
        """Return the Notifications rows this run has already emailed for the sheet."""
        async with self._session() as db:
            rows = await db.select(
                "SELECT recipient_row FROM delivery JOIN sheet_run"
                " ON sheet_run.id = delivery.sheet_run_id"
                " WHERE run_id = ? AND spreadsheet_id = ?",
                run_id,
                spreadsheet_id,
            )
        return {row["recipient_row"] for row in rows}

    async def record_delivery(
        self, run_id: int, spreadsheet_id: str, recipient_row: int
    ) -> None:
        async with self._session() as db, db.transaction():
            sheet_run_id = await db.select_value(
                "SELECT id FROM sheet_run WHERE run_id = ? AND spreadsheet_id = ?",
                run_id,
                spreadsheet_id,
            )
            inserted = await db.execute(
                "INSERT OR IGNORE INTO delivery (sheet_run_id, recipient_row, sent_at)"
                " VALUES (?, ?, ?)",
                sheet_run_id,
                recipient_row,
                iso(dt.datetime.now(dt.UTC)),
            )
            if inserted.rows_affected:
                await db.execute(
                    "UPDATE sheet_run SET emails_sent = emails_sent + 1 WHERE id = ?",
                    sheet_run_id,
                )

    async def save_sheet_count(
        self,
        spreadsheet_id: str,
        *,
        title: str,
        case_count: int,
        recipient_count: int,
        duplicate_case_count: int = 0,
        overall_duplicate_case_count: int | None = None,
    ) -> SheetCount:
        """Save a sheet's counts; an overall duplicate count of None keeps the saved one."""
        count = SheetCount(
            spreadsheet_id,
            case_count,
            recipient_count,
            dt.datetime.now(dt.UTC),
            title,
            duplicate_case_count,
            overall_duplicate_case_count or 0,
        )
        await self._execute(
            "INSERT INTO sheet_count"
            " (spreadsheet_id, title, case_count, recipient_count, counted_at,"
            " duplicate_case_count, overall_duplicate_case_count)"
            " VALUES (?, ?, ?, ?, ?, ?, COALESCE(?, 0))"
            " ON CONFLICT (spreadsheet_id) DO UPDATE SET"
            " title = excluded.title,"
            " case_count = excluded.case_count,"
            " recipient_count = excluded.recipient_count,"
            " counted_at = excluded.counted_at,"
            " duplicate_case_count = excluded.duplicate_case_count,"
            " overall_duplicate_case_count ="
            " COALESCE(?, sheet_count.overall_duplicate_case_count)",
            spreadsheet_id,
            title,
            case_count,
            recipient_count,
            iso(count.counted_at),
            duplicate_case_count,
            overall_duplicate_case_count,
            overall_duplicate_case_count,
        )
        return count

    async def paused(self) -> bool:
        async with self._session() as db:
            return bool(
                await db.select_value("SELECT paused FROM schedule_state WHERE id = 1")
            )

    async def set_paused(self, *, paused: bool) -> None:
        await self._execute(
            "UPDATE schedule_state SET paused = ?, updated_at = ? WHERE id = 1",
            int(paused),
            iso(dt.datetime.now(dt.UTC)),
        )

    async def prune(self, before: dt.datetime) -> int:
        """Delete runs created before `before`, with their sheets and deliveries; return how many."""
        async with self._session() as db:
            result = await db.execute(
                "DELETE FROM run WHERE created_at < ?", iso(before)
            )
        return result.rows_affected

    async def _finish(
        self,
        run_id: int,
        spreadsheet_id: str,
        status: SheetStatus,
        sets: str = "",
        *params,
    ) -> None:
        extra = f", {sets}" if sets else ""
        await self._update(
            run_id,
            spreadsheet_id,
            f"status = ?, finished_at = ?{extra}",
            str(status),
            iso(dt.datetime.now(dt.UTC)),
            *params,
        )

    async def _update(
        self, run_id: int, spreadsheet_id: str, sets: str, *params
    ) -> None:
        await self._execute(
            f"UPDATE sheet_run SET {sets} WHERE run_id = ? AND spreadsheet_id = ?",
            *params,
            run_id,
            spreadsheet_id,
        )

    async def _execute(self, sql: str, *params) -> None:
        async with self._session() as db:
            await db.execute(sql, *params)

    ##### Read models for the API #####

    async def runs(self, *, limit: int) -> RunData:
        """Return recent runs, newest first, and the active run, listed even if older."""
        async with self._session() as db:
            runs = to_list(
                await db.select("SELECT * FROM run ORDER BY id DESC LIMIT ?", limit),
                Run,
            )
            active = _run(await db.select_one_or_none(SELECT_ACTIVE_RUN, *ACTIVE))
            if active is not None and all(r.id != active.id for r in runs):
                runs.insert(0, active)
            return await _details(db, runs, active)

    async def run(self, run_id: int) -> RunData | None:
        async with self._session() as db:
            run = _run(await db.select_one_or_none(SELECT_RUN, run_id))
            if run is None:
                return None
            attempts: dict[str, list[SheetAttempt]] = defaultdict(list)
            for attempt in to_list(
                await db.select(SELECT_SHEET_ATTEMPTS, run_id), SheetAttempt
            ):
                attempts[attempt.spreadsheet_id].append(attempt)
            return replace(await _details(db, [run]), attempts=attempts)

    async def finished_since(
        self, since: dt.datetime
    ) -> tuple[list[Run], dict[int, list[SheetRun]]]:
        async with self._session() as db:
            runs = to_list(
                await db.select(
                    "SELECT * FROM run WHERE started_at >= ? AND finished_at IS NOT NULL"
                    " AND status NOT IN (?, ?) ORDER BY started_at",
                    iso(since),
                    *ACTIVE,
                ),
                Run,
            )
            return runs, await _sheet_runs(db, runs)

    async def sheet_counts(self) -> dict[str, SheetCount]:
        async with self._session() as db:
            return counts_by_key(await db.select(SELECT_SHEET_COUNTS))


async def _details(
    db: AiosqliteDriver, runs: list[Run], active: Run | None = None
) -> RunData:
    sheets = await _sheet_runs(db, runs)
    counts = counts_by_key(await db.select(SELECT_SHEET_COUNTS))
    return RunData(runs, sheets, counts, active)


async def _sheet_runs(
    db: AiosqliteDriver, runs: Sequence[Run]
) -> dict[int, list[SheetRun]]:
    return sheet_runs_by_run(
        await db.select(SELECT_SHEET_RUNS, json_list(r.id for r in runs))
    )
