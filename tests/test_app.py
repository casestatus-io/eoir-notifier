from __future__ import annotations

import asyncio
import sqlite3
import time

import pytest
import structlog
from environs import EnvValidationError

from eoir_notifier.app import create_app, csrf_config
from eoir_notifier.config import ConfigError, Mode, parse_config
from eoir_notifier.db import RunStore
from eoir_notifier.notify import process_sheet
from eoir_notifier.runs import RunStatus, Trigger
from tests.conftest import open_store
from tests.fakes import (
    TRACKED_ROW,
    FakeMail,
    FakeSheets,
    case_rows,
    eoir_api,
    make_sheets,
)
from tests.utils import ALL_SHEETS, FakeRun, make_client, wait_for, wait_for_run


@pytest.fixture
def fake():
    yield (run := FakeRun())
    run.release()


@pytest.fixture
def client(settings, db_path, fake):
    with make_client(settings, db_path, process=fake) as client:
        yield client


def start(client, **body):
    return client.post("/api/runs", json=body)


class TestStartup:
    def test_refuses_to_start_without_required_env(self, monkeypatch, tmp_path):
        monkeypatch.chdir(tmp_path)  # no .env
        for name in ("GOOGLE_KEY_JSON", "EOIR_API_URL", "MAILGUN_API_KEY"):
            monkeypatch.delenv(name, raising=False)
        with pytest.raises(EnvValidationError):
            create_app()

    def test_refuses_to_start_on_invalid_config(self, settings, tmp_path):
        settings.config_path = tmp_path / "config.toml"
        settings.config_path.write_text(
            '[[schedule.runs]]\nname = "daily"\ncron = "nope"\n'
        )
        settings.database_path = tmp_path / "db.sqlite"
        with pytest.raises(ConfigError):
            create_app(settings)


class TestCSRF:
    def test_mutation_without_token_is_refused(self, client):
        del client.headers["x-csrftoken"]
        response = client.put("/api/schedule", json={"paused": True})
        assert response.status_code == 403
        assert client.get("/api/schedule").json()["paused"] is False

    def test_mutation_with_cookie_and_header_passes(self, client):
        assert client.post("/api/runs/99/cancel").status_code == 404
        response = client.put("/api/schedule", json={"paused": True})
        assert response.status_code == 200

    def test_reads_need_no_token(self, client):
        client.cookies.clear()
        del client.headers["x-csrftoken"]
        assert client.get("/api/runs").status_code == 200
        assert client.get("/health").status_code == 200

    def test_cookie_is_secure_and_readable_by_scripts(self, client):
        client.cookies.clear()
        cookie = client.get("/health").headers["set-cookie"]
        assert cookie.startswith("csrftoken=")
        assert "Secure" in cookie
        assert "HttpOnly" not in cookie
        assert "SameSite=lax" in cookie

    def test_cookie_is_not_secure_in_dev_mode(self, settings):
        settings.vite_dev_mode = True
        assert csrf_config(settings).cookie_secure is False


class TestSheets:
    def test_lists_organizations_with_labels_from_config(self, client):
        body = client.get("/api/sheets").json()
        acme, globex = body["organizations"]
        assert acme["name"] == "Acme Legal Aid"
        assert [s["label"] for s in acme["sheets"]] == ["Lawyer A", "Lawyer B"]
        assert acme["case_limit"] == 100
        assert acme["recipient_limit"] == 10
        assert globex["case_limit"] is None
        assert globex["sheets"][0]["enabled"] is False
        assert globex["sheets"][0]["case_count"] is None
        assert body["counted_at"] is None

    def test_refresh_counts_and_blocks_a_organization_over_its_limit(
        self, settings, db_path, fake
    ):
        sheets = FakeSheets()
        for index, key in enumerate(ALL_SHEETS):
            sheets.add(key, case_rows(range(index * 60, index * 60 + 60)))
        with make_client(settings, db_path, process=fake, sheets=sheets) as client:
            body = client.post("/api/sheets/refresh-counts", json={}).json()
        acme = body["organizations"][0]
        # two enabled sheets of 60 cases: over 100 + the grace of 10
        assert acme["cases"] == 120
        assert acme["recipients"] == 2
        assert acme["blocked"] is True
        assert acme["block_reason"] == "120 cases exceed the limit of 100"
        assert acme["sheets"][0]["case_count"] == 60
        assert acme["sheets"][0]["counted_at"]
        # disabled sheets are counted, but don't count toward usage
        assert body["organizations"][1]["sheets"][0]["case_count"] == 60
        assert body["organizations"][1]["blocked"] is False
        assert body["counted_at"]

    def test_case_on_two_sheets_of_an_organization_counts_once(
        self, settings, db_path, fake
    ):
        sheets = make_sheets(case_rows(range(60)), keys=ALL_SHEETS)
        with make_client(settings, db_path, process=fake, sheets=sheets) as client:
            client.post("/api/sheets/refresh-counts", json={})
            acme = client.get("/api/sheets").json()["organizations"][0]
        assert acme["cases"] == 60
        assert acme["blocked"] is False
        assert [s["case_count"] for s in acme["sheets"]] == [60, 60]

    def test_unlabeled_sheet_is_labeled_by_its_counted_title(
        self, settings, db_path, fake
    ):
        config = parse_config(
            {
                "schedule": {"runs": []},
                "organizations": [
                    {
                        "name": "Acme Legal Aid",
                        "sheets": [
                            {"spreadsheet_id": "sheet-a", "label": "Lawyer A"},
                            {"spreadsheet_id": "sheet-b"},
                        ],
                    }
                ],
            }
        )

        def labels(body):
            return [s["label"] for s in body["organizations"][0]["sheets"]]

        with make_client(settings, db_path, config=config, process=fake) as client:
            assert labels(client.get("/api/sheets").json()) == ["Lawyer A", "...heet-b"]
            body = client.post("/api/sheets/refresh-counts", json={}).json()
            assert labels(body) == ["Lawyer A", "NYC Cases"]
            run = start(client).json()
            assert [s["label"] for s in run["sheets"]] == ["Lawyer A", "NYC Cases"]

    def test_failed_count_reports_only_the_error_type(self, settings, db_path, fake):
        sheets = make_sheets([TRACKED_ROW], keys=ALL_SHEETS)
        sheets.denied.add("sheet-a")
        with make_client(settings, db_path, process=fake, sheets=sheets) as client:
            body = client.post("/api/sheets/refresh-counts", json={}).json()
        denied, counted = body["organizations"][0]["sheets"]
        assert denied["count_error_type"] == "PermissionDenied"
        assert "permission" not in str(body)
        assert counted["case_count"] == 1


class TestRuns:
    def test_start_run_of_all_enabled_sheets(self, client):
        response = start(client)
        assert response.status_code == 201
        run = wait_for_run(client, response.json()["id"])
        assert run["status"] == "completed"
        assert run["trigger"] == "manual"
        assert run["mode"] == "normal"
        assert [s["spreadsheet_id"] for s in run["sheets"]] == ["sheet-a", "sheet-b"]
        assert [s["label"] for s in run["sheets"]] == ["Lawyer A", "Lawyer B"]
        assert [s["state"] for s in run["sheets"]] == ["done", "done"]
        assert run["cases_done"] == 6
        assert run["n_done"] == 2
        assert run["duration_seconds"] is not None
        assert run["finished_at"].endswith("Z")
        assert run["error_type"] is None

    def test_start_run_of_a_disabled_sheet_in_silent_mode(self, client, fake):
        response = start(client, spreadsheet_id="sheet-c", mode="silent", refresh=True)
        run = wait_for_run(client, response.json()["id"])
        assert [s["spreadsheet_id"] for s in run["sheets"]] == ["sheet-c"]
        assert run["mode"] == "silent"
        assert run["refresh"] is True
        assert fake.calls == [(run["id"], "sheet-c", "silent")]

    def test_unknown_sheet_is_not_found(self, client):
        assert start(client, spreadsheet_id="nope").status_code == 404

    def test_invalid_mode_is_rejected(self, client):
        assert start(client, mode="loud").status_code == 400

    def test_second_run_while_one_is_active_is_refused(self, client, fake):
        fake.hold()
        run_id = start(client).json()["id"]
        assert start(client).status_code == 409
        fake.release()
        wait_for_run(client, run_id)
        assert start(client).status_code == 201

    def test_runs_list_shows_the_active_run_with_progress(self, client, fake):
        fake.hold()
        run_id = start(client).json()["id"]
        wait_for(fake.started.is_set)
        body = wait_for(
            lambda: (
                (b := client.get("/api/runs").json())["active"]
                and b["active"]["status"] == "running"
                and b
            )
        )
        assert body["active"]["id"] == run_id
        assert body["runs"][0]["id"] == run_id
        assert body["active"]["n_sheets"] == 2
        assert body["active"]["started_at"]
        detail = client.get(f"/api/runs/{run_id}").json()
        assert [s["state"] for s in detail["sheets"]] == ["running", "pending"]
        fake.release()
        wait_for_run(client, run_id)
        assert client.get("/api/runs").json()["active"] is None

    def test_pending_sheet_shows_its_last_count(self, client, fake):
        fake.hold()
        run_id = start(client).json()["id"]
        wait_for(fake.started.is_set)
        sheets = client.get(f"/api/runs/{run_id}").json()["sheets"]
        # the run counts every sheet before processing any
        (organization, _) = client.get("/api/sheets").json()["organizations"]
        count = organization["sheets"][1]["case_count"]
        assert count is not None
        assert (sheets[1]["state"], sheets[1]["cases_total"]) == ("pending", count)
        fake.release()

    def test_run_failing_before_any_sheet_reports_the_error_type(
        self, settings, db_path, fake, monkeypatch
    ):
        attempts = []

        async def broken_start(self, run_id):
            attempts.append(run_id)
            raise sqlite3.OperationalError("secret detail")

        monkeypatch.setattr(RunStore, "start_run", broken_start)
        with make_client(settings, db_path, process=fake) as client:
            run_id = start(client).json()["id"]
            run = wait_for_run(client, run_id)
            listed = client.get("/api/runs").json()["runs"][0]
            # long enough for the queue to retry, if it were going to
            time.sleep(0.5)
        assert len(attempts) == 1
        assert run["status"] == "failed"
        assert run["error_type"] == listed["error_type"] == "OperationalError"
        assert "secret" not in str(run)
        assert [s["state"] for s in run["sheets"]] == ["pending", "pending"]
        assert fake.calls == []

    def test_missing_run_is_not_found(self, client):
        assert client.get("/api/runs/99").status_code == 404

    def test_cancel_a_running_run(self, client, fake):
        fake.hold()
        run_id = start(client).json()["id"]
        wait_for(fake.started.is_set)
        response = client.post(f"/api/runs/{run_id}/cancel", json={})
        assert response.status_code == 200
        assert response.json()["cancel_requested"] is True
        fake.release()
        run = wait_for_run(client, run_id)
        assert run["status"] == "cancelled"
        assert [s["state"] for s in run["sheets"]] == ["cancelled", "cancelled"]

    def test_cancel_a_finished_run_conflicts(self, client):
        run_id = start(client).json()["id"]
        wait_for_run(client, run_id)
        assert client.post(f"/api/runs/{run_id}/cancel", json={}).status_code == 409

    def test_retry_a_failed_sheet_resumes_the_same_run(self, settings, db_path):
        fake = FakeRun(fail={"sheet-b"})
        with make_client(settings, db_path, process=fake) as client:
            run_id = start(client).json()["id"]
            run = wait_for_run(client, run_id)
            assert run["status"] == "failed"
            assert run["sheets"][1]["error_type"] == "RuntimeError"
            assert run["n_failed"] == 1

            fake.fail.clear()
            response = client.post(f"/api/runs/{run_id}/sheets/sheet-b/retry", json={})
            assert response.status_code == 200
            run = wait_for_run(client, run_id, "completed")
            assert [s["state"] for s in run["sheets"]] == ["done", "done"]
            assert [a["error_type"] for a in run["sheets"][1]["attempts"]] == [
                "RuntimeError"
            ]
            assert [call[:2] for call in fake.calls] == [
                (run_id, "sheet-a"),
                (run_id, "sheet-b"),
                (run_id, "sheet-b"),
            ]
            assert len(client.get("/api/runs").json()["runs"]) == 1

    def test_retry_failed_retries_every_failed_sheet(self, settings, db_path):
        fake = FakeRun(fail={"sheet-a", "sheet-b"})
        with make_client(settings, db_path, process=fake) as client:
            run_id = start(client).json()["id"]
            wait_for_run(client, run_id)
            fake.fail.clear()
            assert (
                client.post(f"/api/runs/{run_id}/retry-failed", json={}).status_code
                == 200
            )
            run = wait_for_run(client, run_id, "completed")
            assert run["n_done"] == 2

    def test_retry_without_failed_sheets_conflicts(self, client):
        run_id = start(client).json()["id"]
        wait_for_run(client, run_id)
        assert (
            client.post(f"/api/runs/{run_id}/retry-failed", json={}).status_code == 409
        )
        response = client.post(f"/api/runs/{run_id}/sheets/nope/retry", json={})
        assert response.status_code == 404

    def test_stats_average_only_completed_scheduled_normal_runs(self, client, db_path):
        async def seed():
            async with open_store(db_path) as store:
                for trigger, mode, status in [
                    (Trigger.SCHEDULE, Mode.NORMAL, RunStatus.COMPLETED),
                    (Trigger.SCHEDULE, Mode.DRY_RUN, RunStatus.COMPLETED),
                    (Trigger.SCHEDULE, Mode.NORMAL, RunStatus.FAILED),
                    (Trigger.MANUAL, Mode.NORMAL, RunStatus.COMPLETED),
                ]:
                    run_id = await store.create_run(
                        trigger=trigger,
                        mode=mode,
                        refresh=False,
                        sheets=["sheet-a"],
                    )
                    await store.start_run(run_id)
                    await store.sheet_started(run_id, "sheet-a", cases_total=5)
                    await store.update_progress(run_id, "sheet-a", 5)
                    await store.finish_run(run_id, status)

        asyncio.run(seed())

        body = client.get("/api/runs/stats").json()
        assert len(body["series"]) == 4
        assert body["n_daily_runs"] == 1
        assert body["average_daily_seconds"] is not None
        assert {p["status"] for p in body["series"]} == {"completed", "failed"}
        assert all(p["cases"] == 5 for p in body["series"])

    def test_stats_total_cases_sums_enabled_sheets(self, client, db_path):
        assert client.get("/api/runs/stats").json()["total_cases"] is None

        async def seed():
            async with open_store(db_path) as store:
                for spreadsheet_id, cases, duplicates in [
                    ("sheet-a", 5, 0),
                    ("sheet-b", 7, 2),
                    ("sheet-c", 100, 0),  # disabled
                ]:
                    await store.save_sheet_count(
                        spreadsheet_id,
                        title="Cases",
                        case_count=cases,
                        recipient_count=1,
                        overall_duplicate_case_count=duplicates,
                    )

        asyncio.run(seed())

        stats = client.get("/api/runs/stats").json()
        assert stats["total_cases"] == 12
        assert stats["unique_cases"] == 10


class TestSchedule:
    def test_shows_next_run_times(self, client):
        body = client.get("/api/schedule").json()
        assert body["paused"] is False
        assert body["timezone"] == "America/New_York"
        (entry,) = body["entries"]
        assert entry["name"] == "daily"
        assert entry["cron"] == "8 5 * * *"
        # 05:08 Eastern is 10:08 UTC in winter
        assert entry["next_run_at"].endswith("T10:08:00Z")

    def test_pause_and_resume(self, client):
        assert (
            client.put("/api/schedule", json={"paused": True}).json()["paused"] is True
        )
        assert client.get("/api/schedule").json()["paused"] is True
        assert (
            client.put("/api/schedule", json={"paused": False}).json()["paused"]
            is False
        )


class TestSystem:
    def test_shows_what_the_app_loaded(self, settings, db_path, fake):
        settings.commit = "abc1234"
        with make_client(settings, db_path, process=fake) as client:
            body = client.get("/api/system").json()
        assert body["schedule"]["entries"][0]["name"] == "daily"
        assert body["settings"]["case_limit_grace"] == 10
        assert body["n_organizations"] == 2
        assert body["n_sheets"] == 3
        assert body["n_enabled_sheets"] == 2
        assert body["eoir_api_url"] == "http://eoir.test"
        assert body["mailgun_domain"] == "mg.example.com"
        assert body["commit"] == "abc1234"
        assert body["started_at"].endswith("Z")
        assert body["worker"]["running"] is True
        assert "fake-secret" not in str(body)
        assert "fake-mailgun-key" not in str(body)


class TestHealth:
    def test_healthy(self, client):
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json() == {
            "status": "ok",
            "checks": {"database": "ok", "worker": "ok"},
        }

    def test_answers_while_a_run_executes_in_the_worker(self, client, fake):
        fake.hold()
        start(client)
        wait_for(fake.started.is_set)
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json()["status"] == "ok"
        fake.release()


class TestEndToEnd:
    def test_manual_run_through_notify(self, settings, db_path, case_response):
        mail = FakeMail()
        with make_client(
            settings,
            db_path,
            process=process_sheet,
            eoir=eoir_api(case_response),
            mail=mail,
        ) as client:
            run_id = start(client, spreadsheet_id="sheet-a").json()["id"]
            run = wait_for_run(client, run_id)
        assert run["status"] == "completed"
        (sheet,) = run["sheets"]
        assert sheet["n_changes"] == 1
        assert sheet["emails_sent"] == 1
        assert sheet["label"] == "Lawyer A"
        assert mail.sent == ["a@example.com"]
        assert "Jane" not in str(run)


@pytest.fixture
def dist(tmp_path, settings):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<div id=app></div>")
    (dist / "manifest.json").write_text("{}")
    for name in ["index-DznlmjLU.js", "index-Bd_Z7CwB.css", "inter-Dx4kXJAl.woff2"]:
        (dist / "assets" / name).write_text("x")
    (dist / "favicon.svg").write_text("<svg/>")
    settings.static_dir = dist
    return dist


class TestUI:
    def test_serves_index_for_client_routes(self, settings, db_path, dist, fake):
        with make_client(settings, db_path, process=fake) as client:
            responses = [client.get(p) for p in ["/", "/runs/12", "/sheets", "/system"]]
        for response in responses:
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/html")
            assert "id=app" in response.text

    def test_first_page_load_sets_the_csrf_cookie(self, settings, db_path, dist, fake):
        with make_client(settings, db_path, process=fake) as client:
            client.cookies.clear()
            response = client.get("/")
        token = response.cookies["csrftoken"]
        assert f'window.__LITESTAR_CSRF__ = "{token}"' in response.text

    def test_serves_hashed_assets_for_a_year(self, settings, db_path, dist, fake):
        with make_client(settings, db_path, process=fake) as client:

            def get(path):
                response = client.get(path)
                assert response.status_code == 200
                assert "immutable" in response.headers["cache-control"]
                return response.headers["content-type"]

            assert get("/static/assets/index-DznlmjLU.js") == (
                "text/javascript; charset=utf-8"
            )
            assert get("/static/assets/index-Bd_Z7CwB.css") == "text/css; charset=utf-8"
            assert get("/static/assets/inter-Dx4kXJAl.woff2") == "font/woff2"
            favicon = client.get("/static/favicon.svg")
        assert favicon.headers["content-type"] == "image/svg+xml"
        assert "immutable" not in favicon.headers.get("cache-control", "")

    @pytest.mark.parametrize(
        "path",
        [
            "/static/assets/missing-DznlmjLU.js",
            "/static/manifest.json",
            "/static/..%2F..%2Fpyproject.toml",
            "/static/assets/..%2F..%2F..%2Fpyproject.toml",
        ],
    )
    def test_missing_or_hidden_files_are_not_found(
        self, settings, db_path, dist, fake, path
    ):
        with make_client(settings, db_path, process=fake) as client:
            response = client.get(path)
        assert response.status_code == 404
        assert "id=app" not in response.text

    def test_unknown_api_paths_are_json_404s(self, settings, db_path, dist, fake):
        with make_client(settings, db_path, process=fake) as client:
            responses = [client.get("/api/nope"), client.get("/api/runs/99")]
            health = client.get("/health")
            schema = client.get("/schema/openapi.json")
        for response in responses:
            assert response.status_code == 404
            assert response.headers["content-type"] == "application/json"
        assert health.status_code == 200
        assert schema.status_code == 200
        assert "cache-control" not in health.headers


@pytest.fixture
def logs(monkeypatch):
    capture = structlog.testing.LogCapture()
    structlog.configure(processors=[structlog.contextvars.merge_contextvars, capture])
    # the app configures logging when created
    monkeypatch.setattr(structlog, "configure", lambda **_: None)
    yield capture.entries
    structlog.reset_defaults()


class TestLogEvents:
    def test_completed_run_logs_its_totals(self, client, logs):
        run_id = start(client).json()["id"]
        wait_for_run(client, run_id)
        (event,) = wait_for(lambda: [e for e in logs if e["event"] == "run completed"])
        assert event["run_id"] == run_id
        assert event["trigger"] == "manual"
        assert event["mode"] == "normal"
        assert event["n_cases"] == 6
        assert event["n_changes"] == 2
        assert event["n_errors"] == 0
        assert event["n_emails_sent"] == 0
        assert event["duration_seconds"] is not None

    def test_failed_send_logs_send_failed_sheet_failed_and_run_failed(
        self, settings, db_path, case_response, logs
    ):
        mail = FakeMail()
        mail.fail["a@example.com"] = ConnectionError()
        with make_client(
            settings,
            db_path,
            process=process_sheet,
            eoir=eoir_api(case_response),
            mail=mail,
        ) as client:
            run_id = start(client, spreadsheet_id="sheet-a").json()["id"]
            run = wait_for_run(client, run_id)
        assert run["sheets"][0]["error_type"] == "SendError"
        by_event = {e["event"]: e for e in logs}
        assert by_event["send failed"]["run_id"] == run_id
        assert by_event["send failed"]["recipient_row"] == 2
        assert by_event["sheet failed"]["error_type"] == "SendError"
        assert by_event["sheet failed"]["sheet"] == "...heet-a"
        assert by_event["run failed"]["n_failed"] == 1
        assert by_event["run failed"]["failed_sheets"] == ["...heet-a"]
        assert "a@example.com" not in str(logs)
