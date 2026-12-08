from __future__ import annotations

import datetime as dt

import msgspec
import pytest

from eoir_notifier import views
from eoir_notifier.config import Mode
from eoir_notifier.runs import (
    Run,
    RunStatus,
    SheetCount,
    SheetRun,
    SheetStatus,
    Trigger,
)

T0 = dt.datetime(2026, 12, 5, 10, 0, tzinfo=dt.UTC)


def run(
    status: RunStatus = RunStatus.RUNNING, trigger: Trigger = Trigger.MANUAL
) -> Run:
    return Run(
        id=1,
        trigger=trigger,
        mode=Mode.NORMAL,
        refresh=False,
        created_at=T0,
        started_at=T0,
        status=status,
    )


def summary(
    *,
    minutes: int,
    status: RunStatus = RunStatus.RUNNING,
    sheet_started_at: dt.datetime = T0,
    extra_sheets: tuple[SheetRun, ...] = (),
):
    sheets = [
        SheetRun(
            run_id=1,
            position=0,
            spreadsheet_id="a",
            cases_total=100,
            cases_done=40,
            started_at=sheet_started_at,
        ),
        SheetRun(run_id=1, position=1, spreadsheet_id="b"),
        *extra_sheets,
    ]
    counts = {
        "b": SheetCount("b", 60, 1, T0, "Sheet B"),
        "skipped": SheetCount("skipped", 500, 1, T0, "Skipped"),
    }
    return views.run_summary(
        run(status), sheets, counts, at=T0 + dt.timedelta(minutes=minutes)
    )


def test_running_run_estimates_time_left_from_its_own_rate():
    # 40 cases in 600s; 60 left on the current sheet, 60 counted on the next
    assert summary(minutes=10).seconds_left == pytest.approx(1800)


def test_estimate_ignores_the_time_before_a_retry():
    # the failed attempt and the wait took 5 hours; the retry is 10 minutes in
    retried_at = T0 + dt.timedelta(hours=5)
    estimate = summary(minutes=310, sheet_started_at=retried_at).seconds_left
    assert estimate == pytest.approx(1800)


def test_no_estimate_while_the_run_warms_up():
    assert summary(minutes=1).seconds_left is None


def test_no_estimate_for_a_finished_run():
    assert summary(minutes=10, status=RunStatus.COMPLETED).seconds_left is None


def test_no_estimate_when_a_pending_sheet_has_no_count():
    uncounted = SheetRun(run_id=1, position=2, spreadsheet_id="uncounted")
    assert summary(minutes=10, extra_sheets=(uncounted,)).seconds_left is None


def test_skipped_sheet_is_left_out_of_the_cases_total():
    skipped = SheetRun(
        run_id=1, position=2, spreadsheet_id="skipped", status=SheetStatus.SKIPPED
    )
    assert summary(minutes=10, extra_sheets=(skipped,)).cases_total == 160


def test_average_daily_run_leaves_out_runs_that_processed_no_cases():
    def finished(run_id: int, seconds: int) -> Run:
        return msgspec.structs.replace(
            run(RunStatus.COMPLETED, Trigger.SCHEDULE),
            id=run_id,
            finished_at=T0 + dt.timedelta(seconds=seconds),
        )

    sheets = {
        1: [SheetRun(run_id=1, position=0, spreadsheet_id="a", cases_done=100)],
        2: [
            SheetRun(
                run_id=2, position=0, spreadsheet_id="a", status=SheetStatus.SKIPPED
            )
        ],
    }
    stats = views.run_stats(
        [finished(1, 7200), finished(2, 5)],
        sheets,
        since=T0,
        total_cases=None,
        unique_cases=None,
    )
    assert stats.average_daily_seconds == 7200
    assert stats.n_daily_runs == 1
    assert len(stats.series) == 2
