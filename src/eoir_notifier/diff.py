from __future__ import annotations

import contextlib
import datetime as dt
from dataclasses import dataclass
from typing import TYPE_CHECKING

from acis_core import diff as acis_diff
from acis_core.case import Case, Decision, Hearing

from eoir_notifier.eoir import FINAL_ERRORS
from eoir_notifier.format import MEDIUM_LABELS, TYPE_LABELS

if TYPE_CHECKING:
    from acis_core.case import HearingMedium, HearingType
    from acis_core.diff import Change

    from eoir_notifier.eoir import CaseResult


type Cell = str | int | float | bool | None


# Writeback labels -> internal names
_HEARING_TYPES = {label.casefold(): token for token, label in TYPE_LABELS.items()}
_MEDIUMS = {label.casefold(): token for token, label in MEDIUM_LABELS.items()}


@dataclass(frozen=True)
class PriorState:
    hearing_date: dt.date | None = None
    hearing_time: dt.time | None = None
    hearing_type: HearingType | None = None
    judge: str | None = None
    location: str | None = None
    medium: HearingMedium | None = None
    decision_date: dt.date | None = None
    brief_due: dt.date | None = None
    last_checked: str = ""
    lookup_status: str = ""

    @property
    def is_baseline(self) -> bool:
        """Whether the row holds no case state to diff against."""
        return not self.last_checked.strip() or (
            self.lookup_status in FINAL_ERRORS
            and self.hearing_date is None
            and self.decision_date is None
        )

    @classmethod
    def from_cells(
        cls,
        *,
        date: Cell = "",
        time: Cell = "",
        hearing_type: Cell = "",
        judge: Cell = "",
        location: Cell = "",
        medium: Cell = "",
        decision_date: Cell = "",
        brief_due: Cell = "",
        last_checked: Cell = "",
        lookup_status: Cell = "",
    ) -> PriorState:
        return cls(
            hearing_date=cell_date(date),
            hearing_time=cell_time(time),
            hearing_type=_HEARING_TYPES.get(cell_text(hearing_type).casefold()),
            judge=cell_text(judge) or None,
            location=cell_text(location) or None,
            medium=_MEDIUMS.get(cell_text(medium).casefold()),
            decision_date=cell_date(decision_date),
            brief_due=cell_date(brief_due),
            last_checked=cell_text(last_checked),
            lookup_status=cell_text(lookup_status),
        )

    def to_case(self) -> Case | None:
        if self.is_baseline:
            return None
        hearing = (
            Hearing(
                date=self.hearing_date,
                time=self.hearing_time,
                type=self.hearing_type,
                medium=self.medium,
                judge=self.judge,
                location=self.location,
            )
            if self.hearing_date
            else None
        )
        decision = (
            Decision(date=self.decision_date, outcome=None)
            if self.decision_date
            else None
        )
        return Case(hearing=hearing, decision=decision)


SHEETS_EPOCH = dt.date(1899, 12, 30)
MINUTES_PER_DAY = 1440


def cell_text(value: Cell) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return "" if value is None else str(value).strip()


def cell_date(value: Cell) -> dt.date | None:
    if isinstance(value, int | float):
        with contextlib.suppress(OverflowError, ValueError):
            return SHEETS_EPOCH + dt.timedelta(days=int(value))
    elif isinstance(value, str):
        with contextlib.suppress(ValueError):
            return dt.date.fromisoformat(value.strip())
    return None


def cell_time(value: Cell) -> dt.time | None:
    if isinstance(value, int | float):
        day_fraction = value % 1
        minutes = round(day_fraction * MINUTES_PER_DAY) % MINUTES_PER_DAY
        return dt.time(minutes // 60, minutes % 60)
    if isinstance(value, str):
        with contextlib.suppress(ValueError):
            return dt.time.fromisoformat(value.strip())
    return None


def diff(prior: PriorState, result: CaseResult) -> Change | None:
    """Thin wrapper around acis_core.diff.diff that converts the prior state to a Case"""
    prior_case = prior.to_case()
    if not result.ok or prior_case is None:
        return None
    changes = acis_diff.diff(prior_case, result.case)
    # the sheet keeps no record of appeals or motions
    return next((c for c in changes if not c.kind.is_motion_or_appeal), None)
