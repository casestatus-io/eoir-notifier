from __future__ import annotations

import dataclasses
import datetime as dt

import pytest
from acis_core.case import Appeal, Case, Decision, Hearing, Motion
from acis_core.diff import ChangeKind

from eoir_notifier.diff import PriorState, diff
from eoir_notifier.eoir import CaseResult, LookupStatus

CHECKED = "2026-07-25"


def ok_result(
    date="2026-08-06",
    time="08:30",
    judge="Roe, Alex",
    location="26 Federal Plz",
    medium="in_person",
    decision=None,
) -> CaseResult:
    hearing = None
    if date is not None:
        hearing = Hearing(
            date=dt.date.fromisoformat(date),
            time=dt.time.fromisoformat(time) if time else None,
            judge=judge,
            location=location,
            medium=medium,
        )
    return CaseResult(
        status=LookupStatus.OK,
        case=Case(name="DOE, JANE", hearing=hearing, decision=decision),
    )


def decided(outcome="removal_ordered", date="2026-07-07") -> Decision:
    return Decision(date=dt.date.fromisoformat(date), outcome=outcome)


def prior(
    date="2026-08-06",
    time="08:30",
    judge="Roe, Alex",
    location="26 Federal Plz",
    medium="In person",
    decision_date="",
    last_checked=CHECKED,
    lookup_status="OK",
) -> PriorState:
    return PriorState.from_cells(
        date=date or "",
        time=time or "",
        judge=judge or "",
        location=location or "",
        medium=medium or "",
        decision_date=decision_date or "",
        last_checked=last_checked,
        lookup_status=lookup_status,
    )


class TestBaseline:
    @pytest.mark.parametrize("date", ["", "2026-09-01"])
    def test_never_checked_row_is_not_diffed(self, date):
        assert diff(prior(date=date, last_checked=""), ok_result()) is None

    def test_never_checked_row_ignores_a_decision(self):
        assert diff(prior(last_checked=""), ok_result(decision=decided())) is None

    def test_never_found_row_is_not_diffed(self):
        never_found = prior(date="", lookup_status=LookupStatus.NOT_FOUND.value)
        assert never_found.is_baseline
        assert diff(never_found, ok_result()) is None

    def test_once_found_row_is_still_diffed_after_going_missing(self):
        went_missing = prior(lookup_status=LookupStatus.NOT_FOUND.value)
        change = diff(went_missing, ok_result(date="2026-09-01"))
        assert change is not None
        assert change.kind == ChangeKind.MOVED_LATER


class TestNoChange:
    def test_identical_state(self):
        assert diff(prior(), ok_result()) is None

    def test_no_hearing_on_both_sides(self):
        assert diff(prior(date=""), ok_result(date=None)) is None


class TestDateMoves:
    def test_typo_edit_diverges_and_alerts(self):
        # A hand-edit with a typo diverges from EOIR: alert fires (and the run
        # will correct the cell afterwards).
        change = diff(prior(date="2026-08-07"), ok_result(date="2026-08-06"))
        assert change is not None
        assert change.kind == ChangeKind.MOVED_EARLIER


class TestHearingAppearsAndDisappears:
    def test_garbled_date_cell_treated_as_no_prior_hearing(self):
        change = diff(prior(date="next month??"), ok_result())
        assert change is not None
        assert change.kind == ChangeKind.NEW_HEARING


class TestDetailChanges:
    def test_medium_label_reads_back_as_a_token(self):
        """The cell holds the label; comparing it raw would flag every row."""
        change = diff(prior(), ok_result(medium="internet"))
        assert change is not None
        assert change.details == {"medium": ("in_person", "internet")}

    def test_unknown_medium_label_is_not_a_change(self):
        assert diff(prior(medium="Telepathy"), ok_result(medium="internet")) is None

    def test_previously_empty_detail_is_not_a_change(self):
        assert diff(prior(judge=""), ok_result(judge="Roe, Alex")) is None


class TestCaseDecided:
    def test_known_decision_is_not_reported_again(self):
        change = diff(
            prior(date="", decision_date="2026-07-07"),
            ok_result(date=None, decision=decided()),
        )
        assert change is None

    @pytest.mark.parametrize("outcome", ["venue_changed", "transferred_to_bia"])
    def test_transfer_reports_the_new_hearing(self, outcome):
        change = diff(
            prior(date=""),
            ok_result(date="2026-09-01", decision=decided(outcome=outcome)),
        )
        assert change is not None
        assert change.kind == ChangeKind.NEW_HEARING


class TestLookupErrors:
    @pytest.mark.parametrize(
        "status",
        [
            LookupStatus.NOT_FOUND,
            LookupStatus.UNAVAILABLE,
            LookupStatus.INVALID,
            LookupStatus.ERROR,
        ],
    )
    def test_failed_lookup_is_not_diffed(self, status):
        assert diff(prior(), CaseResult(status=status)) is None


class TestPriorCase:
    def test_hearing_type_label_reads_back_as_a_token(self):
        assert PriorState.from_cells(hearing_type="Master").hearing_type == "master"

    def test_appeals_and_motions_never_register(self):
        """The sheet keeps no record of them, so they'd fire on every run."""
        current = dataclasses.replace(
            ok_result().case,
            appeal=Appeal(filed=True, filed_date=dt.date(2026, 7, 1)),
            motion_to_reopen=Motion(outcome="pending", filed=dt.date(2026, 7, 2)),
        )
        result = CaseResult(status=LookupStatus.OK, case=current)
        assert diff(prior(), result) is None
