"""API request and response bodies."""

from __future__ import annotations

import datetime as dt  # noqa: TC003 (msgspec resolves annotations at runtime)
from enum import StrEnum, auto
from typing import Literal

import msgspec

from eoir_notifier.config import Mode
from eoir_notifier.runs import RunStatus, Trigger  # noqa: TC001


class _Base(msgspec.Struct, kw_only=True, forbid_unknown_fields=True):
    pass


class SheetState(StrEnum):
    PENDING = auto()
    RUNNING = auto()
    DONE = auto()
    FAILED = auto()
    # organization over a quota
    SKIPPED = auto()
    CANCELLED = auto()


class SheetView(_Base):
    spreadsheet_id: str
    label: str
    enabled: bool
    case_count: int | None
    recipient_count: int | None
    counted_at: dt.datetime | None
    # exception class of a failed recount
    count_error_type: str | None = None


class OrganizationView(_Base):
    name: str
    # None: unlimited
    case_limit: int | None
    recipient_limit: int
    # summed over enabled sheets
    cases: int
    recipients: int
    # over a limit: the next run skips the organization's sheets
    blocked: bool
    block_reason: str | None
    sheets: list[SheetView]


class SheetsPage(_Base):
    organizations: list[OrganizationView]
    case_limit_grace: int
    # latest count; None when nothing has been counted
    counted_at: dt.datetime | None


class SheetAttemptView(_Base):
    error_type: str | None
    finished_at: dt.datetime | None


class SheetRunView(_Base):
    position: int
    spreadsheet_id: str
    # None when the sheet is neither in config.toml nor counted
    label: str | None
    # None when the sheet is no longer in config.toml
    organization_name: str | None
    state: SheetState
    skip_reason: str | None
    error_type: str | None
    cases_total: int | None
    cases_done: int
    n_changes: int | None
    n_errors: int | None
    emails_sent: int
    started_at: dt.datetime | None
    finished_at: dt.datetime | None
    duration_seconds: float | None
    # running sheet only
    seconds_left: float | None
    # earlier failed attempts, oldest first
    attempts: list[SheetAttemptView]


class RunSummary(_Base):
    id: int
    status: RunStatus
    trigger: Trigger
    # schedule entry name for scheduled runs
    schedule_name: str | None
    mode: Mode
    refresh: bool
    # shown as "Cancelling" until the worker stops
    cancel_requested: bool
    # exception class of a failure outside any sheet, or "TaskDied"
    error_type: str | None
    created_at: dt.datetime
    started_at: dt.datetime | None
    finished_at: dt.datetime | None
    # excludes idle_seconds
    duration_seconds: float | None
    # seconds spent failed before retries
    idle_seconds: float
    cases_done: int
    # None when no sheet has a count
    cases_total: int | None
    n_sheets: int
    n_done: int
    n_failed: int
    n_skipped: int
    n_cancelled: int
    n_changes: int
    n_errors: int
    emails_sent: int
    # running runs only; rough
    seconds_left: float | None


class RunDetail(RunSummary):
    sheets: list[SheetRunView]


class RunsPage(_Base):
    runs: list[RunSummary]
    # queued or running run, if any
    active: RunSummary | None


class RunPoint(_Base):
    id: int
    started_at: dt.datetime
    # excludes time spent failed before retries
    duration_seconds: float
    cases: int
    status: RunStatus
    trigger: Trigger
    schedule_name: str | None
    mode: Mode


class RunStats(_Base):
    since: dt.datetime
    # saved case counts of enabled sheets; None before any count
    total_cases: int | None
    # total_cases, counting a case on several sheets once
    unique_cases: int | None
    # completed scheduled normal runs since `since` that processed cases; None when there are none
    average_daily_seconds: float | None
    n_daily_runs: int
    # finished runs since `since`, oldest first
    series: list[RunPoint]


class StartRun(_Base):
    # None: every enabled sheet. A disabled sheet can be run by ID.
    spreadsheet_id: str | None = None
    mode: Mode = Mode.NORMAL
    # bypass the EOIR API cache
    refresh: bool = False


class ScheduleEntryView(_Base):
    name: str
    cron: str
    mode: Mode
    next_run_at: dt.datetime | None


class SchedulePage(_Base):
    paused: bool
    timezone: str
    entries: list[ScheduleEntryView]


class ScheduleUpdate(_Base):
    paused: bool


class SettingsView(_Base):
    default_recipient_limit: int
    case_limit_grace: int
    run_retention_days: int
    lookup_concurrency: int


class WorkerView(_Base):
    running: bool
    # heartbeat of the task it is running, if any
    heartbeat_at: dt.datetime | None


class SystemInfo(_Base):
    schedule: SchedulePage
    settings: SettingsView
    n_organizations: int
    n_sheets: int
    n_enabled_sheets: int
    eoir_api_url: str
    mailgun_domain: str
    commit: str | None
    started_at: dt.datetime
    worker: WorkerView


Status = Literal["ok", "error"]


class Health(_Base):
    status: Status
    checks: dict[str, Status]


class ErrorBody(_Base):
    status_code: int
    detail: str
