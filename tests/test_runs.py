from __future__ import annotations

import asyncio
import contextlib
import datetime as dt

import httpx2
import pytest
import structlog
import time_machine

from eoir_notifier.config import Mode, parse_config, scheduled_sheets
from eoir_notifier.eoir import MAX_REUSE_AGE
from eoir_notifier.notify import Services, execute_run, process_sheet
from eoir_notifier.runs import RunStatus, SheetStatus, Trigger
from tests.conftest import open_store
from tests.fakes import TRACKED_ROW, FakeSheets, eoir_api, make_eoir_client

pytestmark = pytest.mark.anyio

OTHER_ROW = ["888-888-888", *TRACKED_ROW[1:]]


class Crash(BaseException):
    """Stands in for the process dying: no handler in the run catches it."""


@pytest.fixture(autouse=True)
def _freeze_time():
    with time_machine.travel(
        dt.datetime(2026, 7, 26, 10, 0, tzinfo=dt.UTC), tick=False
    ):
        yield


@pytest.fixture
async def reopen(db_path):
    """Return a function that opens the store as a restarted process would."""
    async with contextlib.AsyncExitStack() as stack:
        yield lambda: stack.enter_async_context(open_store(db_path))


def make_config(settings=None, **acme):
    return parse_config(
        {
            "settings": {"lookup_concurrency": 1, **(settings or {})},
            "organizations": [
                {
                    "name": "Acme Legal Aid",
                    "sheets": [{"spreadsheet_id": "sheet-a", "label": "Lawyer A"}],
                    **acme,
                },
                {
                    "name": "Globex Immigration",
                    "sheets": [{"spreadsheet_id": "sheet-b", "label": "Main"}],
                },
            ],
        }
    )


def default_sheets():
    return (
        FakeSheets()
        .add(
            "sheet-a",
            [TRACKED_ROW, OTHER_ROW],
            recipients=[("a1@example.com", ""), ("a2@example.com", "")],
        )
        .add("sheet-b", [TRACKED_ROW], recipients=[("b@example.com", "")])
    )


async def start(store, config, *, mode=Mode.NORMAL, task_id="task-1"):
    return await store.create_run(
        trigger=Trigger.SCHEDULE,
        mode=mode,
        sheets=scheduled_sheets(config),
        task_id=task_id,
    )


@pytest.fixture
def execute(http):
    async def execute(store, run_id, settings, config, sheets, client):
        services = Services(store, settings, config, sheets.client(), client, http)
        return await execute_run(run_id, services, process_sheet)

    return execute


async def statuses(store, run_id):
    return {s.spreadsheet_id: s.status for s in await store.sheet_runs(run_id)}


ALL_RECIPIENTS = ["a1@example.com", "a2@example.com", "b@example.com"]


class TestResume:
    async def test_interrupted_during_lookups(
        self, reopen, execute, settings, case_response, mail
    ):
        config = make_config()
        sheets = default_sheets()
        store = await reopen()
        run_id = await start(store, config)

        def crash(body):
            raise Crash

        with pytest.raises(Crash):
            await execute(
                store,
                run_id,
                settings,
                config,
                sheets,
                make_eoir_client(eoir_api(case_response, on_lookup=crash)),
            )
        assert mail.sent == []

        store = await reopen()
        assert await start(store, config) == run_id  # the retried task finds its run
        status = await execute(
            store,
            run_id,
            settings,
            config,
            sheets,
            make_eoir_client(eoir_api(case_response)),
        )

        assert status is RunStatus.COMPLETED
        assert mail.sent == ALL_RECIPIENTS
        assert sheets.written("sheet-a")
        assert sheets.written("sheet-b")

    async def test_interrupted_partway_through_recipients(
        self, reopen, execute, settings, case_response, mail
    ):
        config = make_config()
        sheets = default_sheets()
        store = await reopen()
        run_id = await start(store, config)
        mail.fail["a2@example.com"] = Crash()

        with pytest.raises(Crash):
            await execute(
                store,
                run_id,
                settings,
                config,
                sheets,
                make_eoir_client(eoir_api(case_response)),
            )
        assert mail.sent == ["a1@example.com"]
        assert not sheets.written("sheet-a")

        store = await reopen()
        await execute(
            store,
            run_id,
            settings,
            config,
            sheets,
            make_eoir_client(eoir_api(case_response)),
        )

        assert mail.sent == ALL_RECIPIENTS
        sheet_a = (await store.sheet_runs(run_id))[0]
        assert (sheet_a.status, sheet_a.emails_sent) == (SheetStatus.DONE, 2)

    async def test_interrupted_after_emailed_before_writeback(
        self, reopen, execute, settings, case_response, mail
    ):
        config = make_config()
        sheets = default_sheets()
        store = await reopen()
        run_id = await start(store, config)
        sheets.fail_writes["sheet-a"] = Crash()

        with pytest.raises(Crash):
            await execute(
                store,
                run_id,
                settings,
                config,
                sheets,
                make_eoir_client(eoir_api(case_response)),
            )
        assert (await statuses(store, run_id))["sheet-a"] is SheetStatus.EMAILED

        sheets.requests.clear()
        looked_up = []
        store = await reopen()
        await execute(
            store,
            run_id,
            settings,
            config,
            sheets,
            make_eoir_client(eoir_api(case_response, on_lookup=looked_up.append)),
        )

        assert mail.sent == ALL_RECIPIENTS
        # lookups repeat for the writeback; sheet-b's case is on sheet-a too
        assert len(looked_up) == 2
        assert sheets.written("sheet-a")
        assert (await statuses(store, run_id))["sheet-a"] is SheetStatus.DONE

    async def test_resuming_a_done_run_sends_nothing(
        self, reopen, execute, settings, case_response, mail
    ):
        config = make_config()
        sheets = default_sheets()
        store = await reopen()
        run_id = await start(store, config)
        await execute(
            store,
            run_id,
            settings,
            config,
            sheets,
            make_eoir_client(eoir_api(case_response)),
        )
        sheets.requests.clear()

        store = await reopen()
        status = await execute(
            store,
            run_id,
            settings,
            config,
            sheets,
            make_eoir_client(eoir_api(case_response)),
        )

        assert status is RunStatus.COMPLETED
        assert mail.sent == ALL_RECIPIENTS
        assert sheets.requests == []

    async def test_retrying_a_failed_send_emails_only_the_failed_recipient(
        self, reopen, execute, settings, case_response, mail
    ):
        config = make_config()
        sheets = default_sheets()
        store = await reopen()
        run_id = await start(store, config)
        mail.fail["a1@example.com"] = httpx2.ConnectError("down")

        status = await execute(
            store,
            run_id,
            settings,
            config,
            sheets,
            make_eoir_client(eoir_api(case_response)),
        )

        assert status is RunStatus.FAILED
        assert not sheets.written("sheet-a")
        sheet_a = (await store.sheet_runs(run_id))[0]
        assert (sheet_a.status, sheet_a.error_type) == (SheetStatus.FAILED, "SendError")

        await store.retry_sheets(run_id, ["sheet-a"])
        status = await execute(
            store,
            run_id,
            settings,
            config,
            sheets,
            make_eoir_client(eoir_api(case_response)),
        )

        assert status is RunStatus.COMPLETED
        assert mail.sent == ["a2@example.com", "b@example.com", "a1@example.com"]
        assert sheets.written("sheet-a")

    async def test_a_new_task_id_starts_a_fresh_run(
        self, reopen, execute, settings, case_response, mail
    ):
        config = make_config()
        store = await reopen()
        one = await start(store, config, task_id="one")
        assert one != await start(store, config, task_id="two")


class TestRun:
    async def test_sheet_failure_marks_it_failed_and_moves_on(
        self, reopen, execute, settings, case_response, mail
    ):
        config = make_config()
        sheets = default_sheets()
        sheets.worksheets["sheet-a"]["Notifications"] = []
        store = await reopen()
        run_id = await start(store, config)

        status = await execute(
            store,
            run_id,
            settings,
            config,
            sheets,
            make_eoir_client(eoir_api(case_response)),
        )

        assert status is RunStatus.FAILED
        sheet_a, sheet_b = await store.sheet_runs(run_id)
        assert (sheet_a.status, sheet_a.error_type) == (
            SheetStatus.FAILED,
            "RuntimeError",
        )
        assert sheet_b.status is SheetStatus.DONE
        assert mail.sent == ["b@example.com"]
        run = await store.get_run(run_id)
        assert run is not None
        assert run.status is RunStatus.FAILED
        assert run.finished_at is not None

    async def test_cancel_stops_between_cases(
        self, reopen, execute, settings, case_response, mail
    ):
        config = make_config()
        sheets = default_sheets()
        store = await reopen()
        run_id = await start(store, config)

        status = await execute(
            store,
            run_id,
            settings,
            config,
            sheets,
            make_eoir_client(
                eoir_api(
                    case_response, on_lookup=lambda body: store.request_cancel(run_id)
                )
            ),
        )

        assert status is RunStatus.CANCELLED
        assert mail.sent == []
        assert not sheets.written("sheet-a")
        assert not sheets.written("sheet-b")
        sheet_a, sheet_b = await store.sheet_runs(run_id)
        assert (sheet_a.status, sheet_a.cases_done) == (SheetStatus.CANCELLED, 1)
        assert sheet_b.status is SheetStatus.CANCELLED

    async def test_cancel_before_start_cancels_every_sheet_unopened(
        self, reopen, execute, settings, case_response, mail
    ):
        config = make_config()
        sheets = default_sheets()
        store = await reopen()
        run_id = await start(store, config)
        await store.request_cancel(run_id)

        status = await execute(
            store,
            run_id,
            settings,
            config,
            sheets,
            make_eoir_client(eoir_api(case_response)),
        )

        assert status is RunStatus.CANCELLED
        assert set((await statuses(store, run_id)).values()) == {SheetStatus.CANCELLED}
        assert sheets.requests == []

    async def test_progress_is_recorded(
        self, reopen, execute, settings, case_response, mail
    ):
        config = make_config()
        store = await reopen()
        run_id = await start(store, config)

        await execute(
            store,
            run_id,
            settings,
            config,
            default_sheets(),
            make_eoir_client(eoir_api(case_response)),
        )

        sheet_a = (await store.sheet_runs(run_id))[0]
        assert (sheet_a.cases_total, sheet_a.cases_done) == (2, 2)
        assert (sheet_a.n_changes, sheet_a.n_errors) == (2, 0)
        assert sheet_a.started_at is not None
        assert sheet_a.finished_at is not None

    @pytest.mark.parametrize(
        ("mode", "sent", "written"),
        [
            (Mode.NORMAL, ALL_RECIPIENTS, True),
            (Mode.SILENT, [], True),
            (Mode.DRY_RUN, [], False),
        ],
    )
    async def test_modes(
        self, reopen, execute, settings, case_response, mail, mode, sent, written
    ):
        config = make_config()
        sheets = default_sheets()
        store = await reopen()
        run_id = await start(store, config, mode=mode)

        status = await execute(
            store,
            run_id,
            settings,
            config,
            sheets,
            make_eoir_client(eoir_api(case_response)),
        )

        assert status is RunStatus.COMPLETED
        assert mail.sent == sent
        assert sheets.written("sheet-a") is written
        assert set((await statuses(store, run_id)).values()) == {SheetStatus.DONE}

    async def test_log_lines_carry_run_id_sheet_and_row_number(
        self, reopen, execute, settings, case_response, mail
    ):
        config = make_config()
        store = await reopen()
        run_id = await start(store, config)

        with structlog.testing.capture_logs(
            processors=[structlog.contextvars.merge_contextvars]
        ) as logs:
            await execute(
                store,
                run_id,
                settings,
                config,
                default_sheets(),
                make_eoir_client(eoir_api(case_response)),
            )

        per_case = [
            e for e in logs if e["event"] in {"case looked up", "lookup complete"}
        ]
        # sheet-b's case comes from the run cache: no "lookup complete"
        assert len(per_case) == 5
        assert all(
            e["run_id"] == run_id and e["sheet"].startswith("...") and "row_number" in e
            for e in per_case
        )
        assert all(e["run_id"] == run_id for e in logs)
        emitted = repr(logs)
        assert "999" not in emitted
        assert "@example.com" not in emitted
        assert "Jane Doe" not in emitted


class TestRunCache:
    @pytest.fixture
    def looked_up(self):
        return []

    @pytest.fixture
    def services(self, http, settings, case_response, looked_up):
        def build(store, config, sheets):
            client = make_eoir_client(
                eoir_api(case_response, on_lookup=looked_up.append)
            )
            return Services(store, settings, config, sheets.client(), client, http)

        return build

    async def test_a_case_on_two_sheets_is_looked_up_once(
        self, reopen, services, looked_up, mail
    ):
        config = make_config()
        store = await reopen()
        run_id = await start(store, config)

        with structlog.testing.capture_logs() as logs:
            status = await execute_run(
                run_id, services(store, config, default_sheets()), process_sheet
            )

        assert status is RunStatus.COMPLETED
        assert sorted(body["a_number"] for body in looked_up) == [
            "888888888",
            "999999999",
        ]
        processed = [e for e in logs if e["event"] == "spreadsheet processed"]
        assert [(e["n_lookups"], e["n_cached"]) for e in processed] == [
            (2, 0),
            (1, 1),
        ]
        assert mail.sent == ALL_RECIPIENTS

    async def test_retrying_a_run_reuses_its_lookups(
        self, reopen, services, looked_up, mail
    ):
        config = make_config()
        store = await reopen()
        run_id = await start(store, config)
        shared = services(store, config, default_sheets())
        mail.fail["a1@example.com"] = httpx2.ConnectError("down")

        assert await execute_run(run_id, shared, process_sheet) is RunStatus.FAILED
        assert len(looked_up) == 2

        await store.retry_sheets(run_id, ["sheet-a"])
        status = await execute_run(run_id, shared, process_sheet)

        assert status is RunStatus.COMPLETED
        assert len(looked_up) == 2
        assert mail.sent == ["a2@example.com", "b@example.com", "a1@example.com"]
        assert not shared.run_cache.results

    async def test_a_late_retry_looks_cases_up_again(
        self, reopen, services, looked_up, mail
    ):
        config = make_config()
        store = await reopen()
        run_id = await start(store, config)
        shared = services(store, config, default_sheets())
        mail.fail["a1@example.com"] = httpx2.ConnectError("down")
        assert await execute_run(run_id, shared, process_sheet) is RunStatus.FAILED
        await store.retry_sheets(run_id, ["sheet-a"])

        later = dt.datetime.now(dt.UTC) + MAX_REUSE_AGE + dt.timedelta(minutes=1)
        with time_machine.travel(later, tick=False):
            await execute_run(run_id, shared, process_sheet)

        assert len(looked_up) == 4

    async def test_results_are_dropped_when_a_run_is_interrupted(
        self, reopen, services, looked_up
    ):
        config = make_config()
        store = await reopen()
        run_id = await start(store, config)
        shared = services(store, config, default_sheets())

        async def interrupt_after_sheet(ctx, sheet_run):
            await process_sheet(ctx, sheet_run)
            raise asyncio.CancelledError

        with pytest.raises(asyncio.CancelledError):
            await execute_run(run_id, shared, interrupt_after_sheet)

        assert looked_up
        assert not shared.run_cache.results

    async def test_a_new_run_drops_a_failed_runs_results(
        self, reopen, services, looked_up, mail
    ):
        config = make_config()
        store = await reopen()
        shared = services(store, config, default_sheets())
        first = await start(store, config, task_id="one")
        mail.fail["a1@example.com"] = httpx2.ConnectError("down")
        assert await execute_run(first, shared, process_sheet) is RunStatus.FAILED

        second = await start(store, config, task_id="two")
        await execute_run(second, shared, process_sheet)

        assert len(looked_up) == 4


class TestQuota:
    async def test_organization_over_case_limit_is_skipped(
        self, reopen, execute, settings, case_response, mail
    ):
        config = make_config({"case_limit_grace": 0}, case_limit=1)
        sheets = default_sheets()
        store = await reopen()
        run_id = await start(store, config)
        looked_up = []

        status = await execute(
            store,
            run_id,
            settings,
            config,
            sheets,
            make_eoir_client(eoir_api(case_response, on_lookup=looked_up.append)),
        )

        assert status is RunStatus.COMPLETED
        sheet_a, sheet_b = await store.sheet_runs(run_id)
        assert sheet_a.status is SheetStatus.SKIPPED
        assert sheet_a.skip_reason == "2 cases exceed the limit of 1"
        assert sheet_b.status is SheetStatus.DONE
        assert mail.sent == ["b@example.com"]
        assert len(looked_up) == 1
        assert not sheets.written("sheet-a")

    async def test_case_on_two_sheets_of_an_organization_counts_once(
        self, reopen, execute, settings, case_response
    ):
        config = make_config(
            {"case_limit_grace": 0},
            case_limit=2,
            sheets=[{"spreadsheet_id": "sheet-a"}, {"spreadsheet_id": "sheet-c"}],
        )
        store = await reopen()
        run_id = await start(store, config)

        await execute(
            store,
            run_id,
            settings,
            config,
            default_sheets().add("sheet-c", [TRACKED_ROW]),
            make_eoir_client(eoir_api(case_response)),
        )

        sheet_a = (await store.sheet_runs(run_id))[0]
        assert sheet_a.status is SheetStatus.DONE

    async def test_organization_over_recipient_limit_is_skipped(
        self, reopen, execute, settings, case_response, mail
    ):
        config = make_config(recipient_limit=1)
        store = await reopen()
        run_id = await start(store, config)

        await execute(
            store,
            run_id,
            settings,
            config,
            default_sheets(),
            make_eoir_client(eoir_api(case_response)),
        )

        sheet_a = (await store.sheet_runs(run_id))[0]
        assert sheet_a.status is SheetStatus.SKIPPED
        assert sheet_a.skip_reason == "2 recipients exceed the limit of 1"
