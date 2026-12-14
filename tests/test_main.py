from __future__ import annotations

import datetime as dt
from functools import partial

import httpx2
import pytest
import time_machine

from eoir_notifier.config import Mode, scheduled_sheets
from eoir_notifier.notify import Services, execute_run, process_sheet
from eoir_notifier.runs import RunStatus, SheetStatus, Trigger
from tests.conftest import open_store
from tests.fakes import (
    KEY,
    TRACKED_ROW,
    case_rows,
    eoir_api,
    make_eoir_client,
    make_sheets,
)

pytestmark = pytest.mark.anyio


async def run(
    settings,
    config,
    sheets,
    eoir,
    *,
    http,
    db_path,
    mode=Mode.NORMAL,
    refresh=False,
):
    """Run every enabled sheet once; return the status and the sheet runs."""
    async with open_store(db_path) as store:
        run_id = await store.create_run(
            trigger=Trigger.MANUAL,
            mode=mode,
            refresh=refresh,
            sheets=scheduled_sheets(config),
        )
        services = Services(
            store, settings, config, sheets.client(), make_eoir_client(eoir), http
        )
        status = await execute_run(run_id, services, process_sheet)
        return status, await store.sheet_runs(run_id)


class TestRun:
    @pytest.fixture(autouse=True)
    def _freeze_time(self):
        # An explicit UTC instant so the frozen time doesn't depend on the
        # machine's local timezone (10:00 UTC == 06:00 in America/New_York).
        with time_machine.travel(
            dt.datetime(2026, 7, 26, 10, 0, tzinfo=dt.UTC), tick=False
        ):
            yield

    @pytest.fixture
    def go(self, settings, config, http, db_path):
        return partial(run, settings, config, http=http, db_path=db_path)

    async def test_moved_earlier_end_to_end(self, go, case_response, mail):
        sheets = make_sheets([TRACKED_ROW])

        await go(sheets, eoir_api(case_response))

        message = mail.messages[0]
        assert "mg.example.com" in message["url"]
        assert message["auth"] == ("api", "fake-mailgun-key")
        data = message["data"]
        assert data["to"] == ["a@example.com"]
        assert data["subject"] == "1 case changed"
        assert "August 6" in data["html"]
        # both parts go out, carrying the same case
        assert "Jane Doe" in data["html"]
        assert "Jane Doe" in data["text"]
        assert "<div" not in data["text"]

        bodies = {b["valueInputOption"]: b for b in sheets.value_writes(KEY)}
        dates = {
            entry["range"]: entry["values"][0][0]
            for entry in bodies["USER_ENTERED"]["data"]
        }
        assert dates["'Cases'!E2"] == "2026-08-06"
        assert dates["'Cases'!M2"] == "2026-07-26 06:00"  # frozen instant, Eastern
        raw = {entry["range"]: entry["values"][0][0] for entry in bodies["RAW"]["data"]}
        assert raw["'Cases'!J2"] == "In person"

    async def test_support_link_is_in_both_parts(
        self, go, settings, case_response, mail
    ):
        settings.support_url = "https://support.example.com/eoir"

        await go(make_sheets([TRACKED_ROW]), eoir_api(case_response))

        data = mail.messages[0]["data"]
        assert "https://support.example.com/eoir" in data["html"]
        assert "https://support.example.com/eoir" in data["text"]

    async def test_support_link_is_omitted_when_unset(self, go, case_response, mail):
        await go(make_sheets([TRACKED_ROW]), eoir_api(case_response))

        data = mail.messages[0]["data"]
        assert "running costs" not in data["html"]
        assert "running costs" not in data["text"]

    async def test_no_changes_sends_nothing_but_still_writes_back(
        self, go, case_response, mail
    ):
        row = TRACKED_ROW.copy()
        row[4] = "2026-08-06"  # prior date matches the API fixture
        sheets = make_sheets([row])

        await go(sheets, eoir_api(case_response))

        assert mail.messages == []
        # the sheet still advances, so tomorrow's diff has a fresh baseline
        assert sheets.written(KEY)

    async def test_no_changes_sends_when_send_if_no_changes_is_set(
        self, go, case_response, mail
    ):
        row = TRACKED_ROW.copy()
        row[4] = "2026-08-06"  # prior date matches the API fixture
        sheets = make_sheets([row], recipients=[("a@example.com", "yes")])

        await go(sheets, eoir_api(case_response))

        assert mail.messages[0]["data"]["subject"] == "Case report for July 26"

    async def test_appeal_due_without_changes_sends_only_to_recipients_who_opted_in(
        self, go, case_response, mail
    ):
        row = TRACKED_ROW.copy()
        row[4] = "2026-08-06"  # prior date matches the API fixture
        sheets = make_sheets(
            [row],
            recipients=[("a@example.com", "no"), ("b@example.com", "yes")],
        )

        await go(
            sheets,
            eoir_api(
                partial(case_response, Proceeding={"DateAppealDue": "2026-08-02"})
            ),
        )

        assert mail.sent == ["b@example.com"]
        data = mail.messages[0]["data"]
        assert data["subject"] == "1 appeal due this week"
        assert "August 2\nJane Doe has an appeal due in 7 days." in data["text"]

    async def test_one_email_per_recipient(self, go, case_response, mail):
        sheets = make_sheets(
            [TRACKED_ROW],
            recipients=[("a@example.com", ""), ("b@example.com", "")],
        )

        await go(sheets, eoir_api(case_response))

        assert [m["data"]["to"] for m in mail.messages] == [
            ["a@example.com"],
            ["b@example.com"],
        ]

    async def test_no_changes_sends_only_to_recipients_who_opted_in(
        self, go, case_response, mail
    ):
        row = TRACKED_ROW.copy()
        row[4] = "2026-08-06"  # prior date matches the API fixture
        sheets = make_sheets(
            [row],
            recipients=[("a@example.com", "no"), ("b@example.com", "yes")],
        )

        await go(sheets, eoir_api(case_response))

        assert mail.sent == ["b@example.com"]

    async def test_skip_email_wins_over_send_if_no_changes(
        self, go, case_response, mail
    ):
        row = TRACKED_ROW.copy()
        row[4] = "2026-08-06"
        sheets = make_sheets([row], recipients=[("a@example.com", "yes")])

        await go(sheets, eoir_api(case_response), mode=Mode.SILENT)

        assert mail.messages == []

    async def test_lookup_failure_goes_to_needs_attention(
        self, go, case_response, mail
    ):
        await go(
            make_sheets([TRACKED_ROW]),
            eoir_api(case_response, status_code=404, error_code="case_not_found"),
        )

        data = mail.messages[0]["data"]
        assert "Needs attention" in data["html"]
        assert data["subject"] == "Case report for July 26"

    async def test_every_lookup_failing_fails_the_run_without_email_or_writeback(
        self, go, case_response, mail
    ):
        sheets = make_sheets([TRACKED_ROW, TRACKED_ROW])

        status, _ = await go(sheets, eoir_api(case_response, status_code=401))

        assert status is RunStatus.FAILED
        assert mail.messages == []
        assert not sheets.written(KEY)

    async def test_one_temporary_failure_among_successes_still_sends(
        self, go, config, case_response, mail
    ):
        calls = iter([500, 500, 500, 200])

        def handler(request):
            status = next(calls)
            return httpx2.Response(
                status, json=case_response() if status == 200 else {}
            )

        config.settings.lookup_concurrency = 1
        other_row = ["888-888-888", *TRACKED_ROW[1:]]
        await go(make_sheets([TRACKED_ROW, other_row]), handler)

        assert len(mail.messages) == 1

    async def test_one_failed_recipient_does_not_silence_the_others(
        self, go, case_response, mail
    ):
        mail.fail["a@example.com"] = httpx2.ConnectError("down")
        sheets = make_sheets(
            [TRACKED_ROW],
            recipients=[("a@example.com", ""), ("b@example.com", "")],
        )

        status, _ = await go(sheets, eoir_api(case_response))

        assert status is RunStatus.FAILED
        assert mail.sent == ["b@example.com"]
        assert not sheets.written(KEY)

    async def test_rejected_mail_key_stops_sending_to_the_rest(
        self, go, case_response, mail
    ):
        mail.api_key = "other-key"
        sheets = make_sheets(
            [TRACKED_ROW],
            recipients=[("a@example.com", ""), ("b@example.com", "")],
        )

        status, (sheet_run,) = await go(sheets, eoir_api(case_response))

        assert status is RunStatus.FAILED
        assert mail.n_rejected == 1
        assert sheet_run.error_type == "SendError"
        assert not sheets.written(KEY)

    async def test_affirmative_cases_are_looked_up(self, go, case_response, mail):
        affirmative_row = ["888-888-888", "Haiti", "John Roe", "Affirmative"]
        requested = []

        await go(
            make_sheets([TRACKED_ROW, affirmative_row]),
            eoir_api(case_response, on_lookup=requested.append),
        )

        assert sorted(body["a_number"] for body in requested) == [
            "888888888",
            "999999999",
        ]

    async def test_refresh_bypasses_cache(self, go, case_response, mail):
        requested = []

        await go(
            make_sheets([TRACKED_ROW]),
            eoir_api(case_response, on_lookup=requested.append),
            refresh=True,
        )

        assert [body["refresh"] for body in requested] == [True]

    async def test_affirmative_not_found_is_not_an_error(self, go, case_response, mail):
        affirmative_row = ["999-999-999", "Venezuela", "Jane Doe", "Affirmative"]

        _, (sheet_run,) = await go(
            make_sheets([affirmative_row]),
            eoir_api(case_response, status_code=404, error_code="case_not_found"),
        )

        assert mail.messages == []
        assert sheet_run.n_errors == 0

    async def test_lookup_errors_are_counted_on_the_sheet_run(
        self, go, case_response, mail
    ):
        _, (sheet_run,) = await go(
            make_sheets([TRACKED_ROW]),
            eoir_api(case_response, status_code=404, error_code="case_not_found"),
        )

        assert (sheet_run.status, sheet_run.n_errors, sheet_run.cases_done) == (
            SheetStatus.DONE,
            1,
            1,
        )
        assert sheet_run.emails_sent == 1

    async def test_reports_are_written_in_row_order_despite_concurrent_lookups(
        self, go, config, case_response, mail
    ):
        config.settings.lookup_concurrency = 4
        sheets = make_sheets(case_rows(range(8)))

        _, (sheet_run,) = await go(sheets, eoir_api(case_response))

        assert sheet_run.cases_done == 8
        (raw,) = [b for b in sheets.value_writes(KEY) if b["valueInputOption"] == "RAW"]
        statuses = [
            e["range"] for e in raw["data"] if e["range"].startswith("'Cases'!N")
        ]
        assert statuses == [f"'Cases'!N{n}" for n in range(2, 10)]
