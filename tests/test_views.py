from __future__ import annotations

import datetime as dt

import pytest

from eoir_notifier import views
from eoir_notifier.config import Mode
from eoir_notifier.runs import Run, RunStatus, SheetCount, SheetRun, Trigger

T0 = dt.datetime(2026, 12, 5, 10, 0, tzinfo=dt.UTC)


def summary(
    *, minutes: int, status: RunStatus = RunStatus.RUNNING, idle_seconds: float = 0
):
    run = Run(
        id=1,
        trigger=Trigger.MANUAL,
        mode=Mode.NORMAL,
        refresh=False,
        created_at=T0,
        started_at=T0,
        status=status,
        idle_seconds=idle_seconds,
    )
    sheets = [
        SheetRun(
            run_id=1, position=0, spreadsheet_id="a", cases_total=100, cases_done=40
        ),
        SheetRun(run_id=1, position=1, spreadsheet_id="b"),
    ]
    counts = {"b": SheetCount("b", 60, 1, T0, "Sheet B")}
    return views.run_summary(run, sheets, counts, at=T0 + dt.timedelta(minutes=minutes))


def test_running_run_estimates_time_left_from_its_own_rate():
    # 40 cases in 600s; 60 left on the current sheet, 60 counted on the next
    assert summary(minutes=10).seconds_left == pytest.approx(1800)


def test_estimate_ignores_the_wait_for_a_retry():
    five_hours = 5 * 3600
    estimate = summary(minutes=10 + 300, idle_seconds=five_hours).seconds_left
    assert estimate == pytest.approx(1800)


def test_no_estimate_while_the_run_warms_up():
    assert summary(minutes=1).seconds_left is None


def test_no_estimate_for_a_finished_run():
    assert summary(minutes=10, status=RunStatus.COMPLETED).seconds_left is None
