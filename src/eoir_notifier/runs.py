"""Run records: the resume state of a run."""

from __future__ import annotations

import datetime as dt  # noqa: TC003 (msgspec resolves it at runtime)
from dataclasses import dataclass
from enum import StrEnum, auto
from typing import TYPE_CHECKING

import msgspec

from eoir_notifier.config import Mode  # noqa: TC001 (msgspec resolves it at runtime)

if TYPE_CHECKING:
    from collections.abc import Sequence


class Trigger(StrEnum):
    SCHEDULE = auto()
    MANUAL = auto()


class RunStatus(StrEnum):
    QUEUED = auto()
    RUNNING = auto()
    COMPLETED = auto()
    FAILED = auto()
    CANCELLED = auto()


class SheetStatus(StrEnum):
    PENDING = auto()
    # digest sent to every recipient; writeback still due
    EMAILED = auto()
    DONE = auto()
    FAILED = auto()
    # organization over a quota
    SKIPPED = auto()
    CANCELLED = auto()

    @property
    def finished(self) -> bool:
        return self not in {SheetStatus.PENDING, SheetStatus.EMAILED}


class _Base(msgspec.Struct, kw_only=True):
    started_at: dt.datetime | None = None
    finished_at: dt.datetime | None = None

    @property
    def duration_seconds(self) -> float | None:
        if self.started_at and self.finished_at:
            return (self.finished_at - self.started_at).total_seconds()
        return None


class Run(_Base):
    id: int
    trigger: Trigger
    mode: Mode
    refresh: bool
    created_at: dt.datetime
    task_id: str | None = None
    schedule_name: str | None = None
    status: RunStatus = RunStatus.QUEUED
    cancel_requested: bool = False
    error_type: str | None = None
    # seconds spent failed before retries
    idle_seconds: float = 0

    def active_seconds(self, at: dt.datetime) -> float | None:
        """Return the seconds from the start to `at`, less the time spent failed before retries."""
        if self.started_at is None:
            return None
        return (at - self.started_at).total_seconds() - self.idle_seconds

    @property
    def duration_seconds(self) -> float | None:
        return self.active_seconds(self.finished_at) if self.finished_at else None


class SheetRun(_Base):
    run_id: int
    position: int
    spreadsheet_id: str
    status: SheetStatus = SheetStatus.PENDING
    skip_reason: str | None = None
    cases_total: int | None = None
    cases_done: int = 0
    n_changes: int | None = None
    n_errors: int | None = None
    emails_sent: int = 0
    error_type: str | None = None


class SheetAttempt(msgspec.Struct, frozen=True):
    spreadsheet_id: str
    error_type: str | None
    finished_at: dt.datetime | None


class SheetCount(msgspec.Struct, frozen=True):
    spreadsheet_id: str
    case_count: int
    recipient_count: int
    counted_at: dt.datetime
    title: str
    # cases also on an earlier enabled sheet of the organization
    duplicate_case_count: int = 0
    # cases also on an earlier enabled sheet of any organization
    overall_duplicate_case_count: int = 0


@dataclass(frozen=True)
class Totals:
    n_sheets: int
    cases_done: int
    n_changes: int
    n_errors: int
    emails_sent: int
    n_done: int
    n_failed: int
    n_skipped: int
    n_cancelled: int

    @classmethod
    def of(cls, sheets: Sequence[SheetRun]) -> Totals:
        statuses = [s.status for s in sheets]
        return cls(
            n_sheets=len(sheets),
            cases_done=sum(s.cases_done for s in sheets),
            n_changes=sum(s.n_changes or 0 for s in sheets),
            n_errors=sum(s.n_errors or 0 for s in sheets),
            emails_sent=sum(s.emails_sent for s in sheets),
            n_done=statuses.count(SheetStatus.DONE),
            n_failed=statuses.count(SheetStatus.FAILED),
            n_skipped=statuses.count(SheetStatus.SKIPPED),
            n_cancelled=statuses.count(SheetStatus.CANCELLED),
        )
