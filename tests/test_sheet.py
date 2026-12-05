from __future__ import annotations

import datetime as dt
import json
from collections import defaultdict

import pytest
from acis_core.case import Appeal, Case, Decision, Hearing

from eoir_notifier import sheet
from eoir_notifier.eoir import CaseResult, LookupStatus
from eoir_notifier.google import WorksheetNotFound
from tests.fakes import CASES_HEADERS, FakeSheets

TZ = dt.UTC


def _by_range(update):
    return {u.range: u.value for u in update}


def _recipients(values):
    return [r.address for r in sheet.parse_recipients(values)]


def _send_if_no_changes(values):
    return {r.address: r.send_if_no_changes for r in sheet.parse_recipients(values)}


class TestReadRecipients:
    def test_reads_first_column_below_header(self):
        values = [["Emails"], ["a@example.com"], ["b@example.com"]]
        assert _recipients(values) == ["a@example.com", "b@example.com"]

    def test_header_label_can_be_anything(self):
        values = [["Recipients", "Notes"], ["a@example.com", "PM"]]
        assert _recipients(values) == ["a@example.com"]

    def test_header_row_holding_an_address_is_kept(self):
        values = [["a@example.com"], ["b@example.com"]]
        assert _recipients(values) == ["a@example.com", "b@example.com"]

    def test_skips_blank_rows_and_duplicates(self):
        values = [["Emails"], ["a@example.com"], [""], [], ["A@example.com"]]
        assert _recipients(values) == ["a@example.com"]

    def test_no_recipients_is_empty(self):
        assert _recipients([["Emails"], [""]]) == []

    def test_empty_worksheet_is_empty(self):
        assert _recipients([]) == []


class TestReadSendIfNoChanges:
    def test_missing_column_is_false(self):
        assert _send_if_no_changes([["Emails"], ["a@example.com"]]) == {
            "a@example.com": False
        }

    @pytest.mark.parametrize("value", ["yes", "Yes", "TRUE", "true"])
    def test_truthy_values(self, value):
        values = [
            ["Emails", "Send if no changes"],
            ["a@example.com", value],
        ]
        assert _send_if_no_changes(values) == {"a@example.com": True}

    @pytest.mark.parametrize("value", ["no", "FALSE", "maybe"])
    def test_other_values_are_false(self, value):
        values = [["Emails", "Send if no changes"], ["a@example.com", value]]
        assert _send_if_no_changes(values) == {"a@example.com": False}

    def test_header_matched_case_insensitively_in_any_column(self):
        values = [
            ["Emails", "Notes", "SEND IF NO CHANGES"],
            ["a@example.com", "daily", "yes"],
        ]
        assert _send_if_no_changes(values) == {"a@example.com": True}

    def test_set_per_recipient(self):
        values = [
            ["Emails", "Send if no changes"],
            ["a@example.com"],
            ["b@example.com", ""],
            ["c@example.com", "yes"],
            ["d@example.com", "no"],
        ]
        assert _send_if_no_changes(values) == {
            "a@example.com": False,
            "b@example.com": False,
            "c@example.com": True,
            "d@example.com": False,
        }


class TestReadCases:
    def test_reads_rows_with_prior_state(self):
        values = [
            CASES_HEADERS,
            [
                "999-999-999",
                "Venezuela",
                "Jane Doe",
                "priority",
                "2026-08-06",
                "08:30",
                "Master",
                "Roe, Alex",
                "26 Federal Plz",
                "In person",
                "Removal",
                "2026-07-07",
                "2026-07-25",
                "OK",
            ],
        ]
        (row,) = sheet.parse_cases(values)

        assert row.row_number == 2
        assert row.a_number == "999999999"
        assert row.nationality == "Venezuela"
        assert row.name == "Jane Doe"
        assert row.prior.hearing_date == dt.date(2026, 8, 6)
        assert row.prior.hearing_time == dt.time(8, 30)
        assert row.prior.hearing_type == "master"
        assert row.prior.judge == "Roe, Alex"
        assert row.prior.medium == "in_person"
        assert row.prior.decision_date == dt.date(2026, 7, 7)
        assert row.prior.lookup_status == "OK"
        assert not row.prior.is_baseline

    def test_reads_date_cells_as_serials(self):
        values = [
            CASES_HEADERS,
            [
                999999999,  # an A-Number with no "A" is numeric to Sheets
                "Venezuela",
                "Jane Doe",
                "",
                46240,  # 2026-08-06
                0.3541666666666667,  # 08:30
                "Master",
                "Roe, Alex",
                "26 Federal Plz",
                "In person",
                "Removal",
                46210,  # 2026-07-07
                46228.385416666664,  # 2026-07-25 09:15
                "OK",
            ],
        ]
        (row,) = sheet.parse_cases(values)

        assert row.a_number == "999999999"
        assert row.prior.hearing_date == dt.date(2026, 8, 6)
        assert row.prior.hearing_time == dt.time(8, 30)
        assert row.prior.decision_date == dt.date(2026, 7, 7)
        assert not row.prior.is_baseline

    def test_never_checked_row_is_baseline(self):
        values = [CASES_HEADERS, ["999999999", "Venezuela"] + [""] * 12]
        (row,) = sheet.parse_cases(values)
        assert row.prior.is_baseline

    def test_missing_required_headers_raises(self):
        values = [["Alien Number", "Country"], []]
        with pytest.raises(RuntimeError, match="missing required column"):
            sheet.parse_cases(values)

    def test_headers_are_case_insensitive(self):
        values = [
            ["A-number", "NATIONALITY", "name"],
            ["999999999", "Venezuela", "Jane Doe"],
        ]
        (row,) = sheet.parse_cases(values)
        assert row.a_number == "999999999"
        assert row.nationality == "Venezuela"
        assert row.name == "Jane Doe"

    def test_required_columns_can_be_anywhere(self):
        values = [
            ["Name", "Notes", "A-Number", "Nationality"],
            ["Jane Doe", "priority", "999999999", "Venezuela"],
        ]
        (row,) = sheet.parse_cases(values)
        assert row.a_number == "999999999"
        assert row.nationality == "Venezuela"
        assert row.name == "Jane Doe"

    def test_input_only_sheet_without_writeback_columns(self):
        values = [["A-Number", "Nationality"], ["999999999", "Venezuela"]]
        (row,) = sheet.parse_cases(values)
        assert row.prior.is_baseline

    def test_collapses_duplicate_rows(self):
        values = [
            ["A-Number", "Nationality"],
            ["999999999", "Venezuela"],
            ["999-999-999", "venezuela"],  # same case, different formatting
        ]
        rows = sheet.parse_cases(values)
        assert len(rows) == 1

    def test_skips_blank_rows(self):
        values = [["A-Number", "Nationality"], ["", ""], ["999999999", "Venezuela"]]
        rows = sheet.parse_cases(values)
        assert [row.a_number for row in rows] == ["999999999"]


@pytest.mark.parametrize(
    ("notes", "expected"),
    [
        ("Affirmative", True),
        ("affirmative asylum, filed 3/2", True),
        ("", False),
        ("priority", False),
    ],
)
def test_is_affirmative_matches_notes_case_insensitively(notes, expected):
    values = [["A-Number", "Nationality", "Notes"], ["999999999", "Venezuela", notes]]
    (row,) = sheet.parse_cases(values)
    assert row.is_affirmative is expected


async def _ensure_columns(header):
    sheets = FakeSheets().add("k", [])
    columns = await sheet.ensure_writeback_columns(sheets.client(), "k", header)
    return columns, sheets.value_writes("k")


@pytest.mark.anyio
class TestEnsureWritebackColumns:
    async def test_appends_missing_columns_as_raw(self):
        columns, writes = await _ensure_columns(["A-Number", "Nationality", "Name"])

        (body,) = writes
        assert body["valueInputOption"] == "RAW"
        assert body["data"] == [
            {"range": "'Cases'!D1:O1", "values": [list(sheet.WRITEBACK_HEADERS)]}
        ]
        assert columns["Hearing Date"] == 3
        assert columns["Lookup Status"] == 12

    async def test_no_update_when_all_present(self):
        columns, writes = await _ensure_columns(CASES_HEADERS)
        assert writes == []
        assert columns["Hearing Date"] == 4

    async def test_existing_columns_matched_case_insensitively(self):
        columns, writes = await _ensure_columns(
            ["A-Number", "Nationality", "hearing date", "HEARING TIME"]
        )

        # the two existing columns are reused, not duplicated
        assert columns["Hearing Date"] == 2
        assert columns["Hearing Time"] == 3
        ((entry,),) = [body["data"] for body in writes]
        assert "Hearing Date" not in entry["values"][0]
        assert "Hearing Time" not in entry["values"][0]


class TestBuildRowUpdate:
    def make_row(self):
        values = [CASES_HEADERS, ["999999999", "Venezuela"] + [""] * 12]
        return sheet.parse_cases(values)[0]

    def columns(self):
        return {name: index for index, name in enumerate(CASES_HEADERS)}

    def test_writes_hearing_values(self):
        result = CaseResult(
            status=LookupStatus.OK,
            case=Case(
                name="DOE, JANE",
                hearing=Hearing(
                    date=dt.date(2026, 8, 6),
                    time=dt.time(8, 30),
                    type="master",
                    medium="in_person",
                    judge="Roe, Alex",
                    location="26 Federal Plz",
                ),
            ),
        )
        update = sheet.build_row_update(
            self.make_row(),
            result,
            self.columns(),
            checked_at=dt.datetime(2026, 7, 26, 10, 0, tzinfo=TZ),
        )

        by_range = _by_range(update)
        assert by_range["'Cases'!E2"] == "2026-08-06"  # Next Hearing Date
        assert by_range["'Cases'!F2"] == "08:30"  # Time
        assert by_range["'Cases'!M2"] == "2026-07-26 10:00"  # Last Checked
        assert by_range["'Cases'!N2"] == "OK"  # Lookup Status

    def test_writes_display_labels_not_tokens(self):
        """Collaborators read this sheet; "in_person" is not for them."""
        result = CaseResult(
            status=LookupStatus.OK,
            case=Case(
                hearing=Hearing(
                    date=dt.date(2026, 8, 6), type="master", medium="in_person"
                )
            ),
        )
        update = sheet.build_row_update(
            self.make_row(),
            result,
            self.columns(),
            checked_at=dt.datetime(2026, 7, 26, 10, 0, tzinfo=TZ),
        )

        by_range = _by_range(update)
        assert by_range["'Cases'!G2"] == "Master"  # Type
        assert by_range["'Cases'!J2"] == "In person"  # Medium

    def test_writes_the_decision(self):
        result = CaseResult(
            status=LookupStatus.OK,
            case=Case(
                hearing=None,
                decision=Decision(
                    date=dt.date(2026, 7, 7), outcome="removal_ordered", code="X"
                ),
            ),
        )
        update = sheet.build_row_update(
            self.make_row(),
            result,
            self.columns(),
            checked_at=dt.datetime(2026, 7, 26, 10, 0, tzinfo=TZ),
        )

        by_range = _by_range(update)
        assert by_range["'Cases'!K2"] == "Removal"
        assert by_range["'Cases'!L2"] == "2026-07-07"  # ISO: also the diff key
        assert by_range["'Cases'!E2"] == ""  # the hearing is gone

    def test_unmapped_decision_leaves_the_label_empty(self):
        """Never assert an outcome we could not place."""
        result = CaseResult(
            status=LookupStatus.OK,
            case=Case(
                decision=Decision(date=dt.date(2026, 7, 7), outcome=None, code="??")
            ),
        )
        update = sheet.build_row_update(
            self.make_row(),
            result,
            self.columns(),
            checked_at=dt.datetime(2026, 7, 26, 10, 0, tzinfo=TZ),
        )

        by_range = _by_range(update)
        assert by_range["'Cases'!K2"] == ""
        assert by_range["'Cases'!L2"] == "2026-07-07"

    @pytest.mark.parametrize(
        ("appeal", "cell", "expected"),
        [
            (Appeal(due=dt.date(2026, 8, 2)), "O2", "2026-08-02"),
            (Appeal(filed=True, due=dt.date(2026, 7, 2)), "O2", "2026-07-02"),
            (Appeal(), "O2", ""),
            (Appeal(filed=True, brief_due=dt.date(2026, 9, 15)), "P2", "2026-09-15"),
            (Appeal(), "P2", ""),
        ],
        ids=["appeal pending", "appeal filed", "no appeal", "brief", "no brief"],
    )
    def test_writes_the_deadlines(self, appeal, cell, expected):
        result = CaseResult(status=LookupStatus.OK, case=Case(appeal=appeal))
        update = sheet.build_row_update(
            self.make_row(),
            result,
            self.columns(),
            checked_at=dt.datetime(2026, 7, 26, 10, 0, tzinfo=TZ),
        )
        assert _by_range(update)[f"'Cases'!{cell}"] == expected

    def test_error_status_written(self):
        result = CaseResult(status=LookupStatus.NOT_FOUND)
        update = sheet.build_row_update(
            self.make_row(),
            result,
            self.columns(),
            checked_at=dt.datetime(2026, 7, 26, 10, 0, tzinfo=TZ),
        )
        by_range = _by_range(update)
        assert by_range["'Cases'!N2"] == str(LookupStatus.NOT_FOUND)

    def test_temporary_failure_writes_only_the_lookup_status(self):
        result = CaseResult(status=LookupStatus.ERROR)
        update = sheet.build_row_update(
            self.make_row(),
            result,
            self.columns(),
            checked_at=dt.datetime(2026, 7, 26, 10, 0, tzinfo=TZ),
        )
        assert list(_by_range(update)) == ["'Cases'!N2"]

    @pytest.mark.parametrize(
        "status",
        [LookupStatus.NOT_FOUND, LookupStatus.INVALID, LookupStatus.UNAVAILABLE],
    )
    def test_final_failure_writes_last_checked_and_keeps_hearing_cells(self, status):
        update = sheet.build_row_update(
            self.make_row(),
            CaseResult(status=status),
            self.columns(),
            checked_at=dt.datetime(2026, 7, 26, 10, 0, tzinfo=TZ),
        )
        assert _by_range(update) == {
            "'Cases'!M2": "2026-07-26 10:00",
            "'Cases'!N2": str(status),
        }

    def test_dates_are_user_entered_and_free_text_is_raw(self):
        result = CaseResult(
            status=LookupStatus.OK,
            case=Case(
                hearing=Hearing(
                    date=dt.date(2026, 8, 6),
                    time=dt.time(8, 30),
                    type="master",
                    medium="in_person",
                    location="=SUM(A1)",
                ),
                decision=Decision(
                    date=dt.date(2026, 7, 7), outcome="terminated", code="X"
                ),
            ),
        )
        update = sheet.build_row_update(
            self.make_row(),
            result,
            self.columns(),
            checked_at=dt.datetime(2026, 7, 26, 10, 0, tzinfo=TZ),
        )

        assert {u.range for u in update if u.user_entered} == {
            "'Cases'!E2",  # Hearing Date
            "'Cases'!F2",  # Hearing Time
            "'Cases'!L2",  # Decision Date
            "'Cases'!M2",  # Last Checked
            "'Cases'!O2",  # Appeal Due
            "'Cases'!P2",  # Brief Due
        }
        raw = {u.range: u.value for u in update if not u.user_entered}
        assert raw["'Cases'!I2"] == "=SUM(A1)"


@pytest.mark.anyio
class TestEnsureWritebackFormats:
    async def test_formats_each_date_column_by_type_from_row_2(self):
        sheets = FakeSheets().add("k", [])
        columns = await sheet.ensure_writeback_columns(
            sheets.client(), "k", CASES_HEADERS
        )
        await sheet.ensure_writeback_formats(sheets.client(), "k", 7, columns)

        (request,) = [r for r in sheets.requests if r.method == "POST"]
        assert request.url.path.endswith("/k:batchUpdate")
        by_type = defaultdict(list)
        for item in json.loads(request.content)["requests"]:
            repeat = item["repeatCell"]
            grid = repeat["range"]
            assert (grid["sheetId"], grid["startRowIndex"]) == (7, 1)
            assert "endRowIndex" not in grid
            assert grid["endColumnIndex"] == grid["startColumnIndex"] + 1
            assert repeat["fields"] == "userEnteredFormat(numberFormat)"
            kind = repeat["cell"]["userEnteredFormat"]["numberFormat"]["type"]
            by_type[kind].append(CASES_HEADERS[grid["startColumnIndex"]])
        assert by_type == {
            "DATE": ["Hearing Date", "Decision Date", "Appeal Due", "Brief Due"],
            "TIME": ["Hearing Time"],
            "DATE_TIME": ["Last Checked"],
        }


@pytest.mark.anyio
class TestApplyUpdates:
    async def test_one_batch_per_value_input_option(self):
        sheets = FakeSheets().add("k", [])
        updates = [
            sheet.CellUpdate("'Cases'!I2", "26 Federal Plz", user_entered=False),
            sheet.CellUpdate("'Cases'!E2", "2026-08-06", user_entered=True),
            sheet.CellUpdate("'Cases'!E3", "2026-09-01", user_entered=True),
        ]
        await sheet.apply_updates(sheets.client(), "k", updates)

        # RAW first, so a failure between the two leaves the row un-advanced
        (first, second) = sheets.value_writes("k")
        assert first["valueInputOption"] == "RAW"
        assert first["data"] == [
            {"range": "'Cases'!I2", "values": [["26 Federal Plz"]]}
        ]
        assert second["valueInputOption"] == "USER_ENTERED"
        assert len(second["data"]) == 2

    async def test_skips_an_empty_group(self):
        sheets = FakeSheets().add("k", [])
        updates = [sheet.CellUpdate("'Cases'!N2", "ERROR", user_entered=False)]
        await sheet.apply_updates(sheets.client(), "k", updates)

        (body,) = sheets.value_writes("k")
        assert body["valueInputOption"] == "RAW"

    async def test_no_call_when_empty(self):
        sheets = FakeSheets().add("k", [])
        await sheet.apply_updates(sheets.client(), "k", [])
        assert sheets.requests == []


@pytest.mark.anyio
async def test_read_reads_both_worksheets_unformatted_in_one_values_request():
    sheets = FakeSheets().add(
        "k", [[999999999, "Venezuela"]], recipients=[("a@example.com", "yes")]
    )

    data = await sheet.read(sheets.client(), "k")

    (request,) = [r for r in sheets.requests if r.url.path.endswith(":batchGet")]
    assert request.url.params.get_list("ranges") == ["'Cases'", "'Notifications'"]
    assert request.url.params["valueRenderOption"] == "UNFORMATTED_VALUE"
    (row,) = data.cases
    assert row.a_number == "999999999"
    (recipient,) = data.recipients
    assert (recipient.address, recipient.send_if_no_changes) == ("a@example.com", True)
    assert data.header == CASES_HEADERS
    assert data.spreadsheet.title == "NYC Cases"


@pytest.mark.anyio
@pytest.mark.parametrize("missing", ["Cases", "Notifications"])
async def test_read_requires_both_worksheets(missing):
    sheets = FakeSheets().add("k", [])
    del sheets.worksheets["k"][missing]

    with pytest.raises(WorksheetNotFound, match=missing):
        await sheet.read(sheets.client(), "k")
