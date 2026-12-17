from __future__ import annotations

import httpx2
import pytest

from eoir_notifier import eoir
from eoir_notifier.eoir import LookupStatus
from tests.fakes import make_eoir_client

pytestmark = pytest.mark.anyio


def retry_later(retry_after: int, status_code: int = 503) -> httpx2.Response:
    return httpx2.Response(
        status_code, json={}, headers={"Retry-After": str(retry_after)}
    )


def upstream_error() -> httpx2.Response:
    return httpx2.Response(502, json={}, headers={"x-request-id": "abc"})


def unreachable() -> httpx2.Response:
    """A gateway's 502 while eoir-api is down: no request ID."""
    return httpx2.Response(502, text="Bad Gateway")


class TestLookup:
    async def test_returns_the_case(self, case_response):
        client = make_eoir_client(
            lambda request: httpx2.Response(200, json=case_response())
        )
        result = await eoir.lookup(client, "999999999", "VE")

        assert result.status == LookupStatus.OK
        assert result.case.name == "DOE, JANE"

    @pytest.mark.parametrize(
        ("status_code", "code", "expected"),
        [
            (404, "case_not_found", LookupStatus.NOT_FOUND),
            (404, "nationality_mismatch", LookupStatus.NOT_FOUND),
            (404, None, LookupStatus.ERROR),
            (422, None, LookupStatus.UNAVAILABLE),
            (400, None, LookupStatus.INVALID),
            (401, None, LookupStatus.ERROR),
        ],
    )
    async def test_error_mapping(self, status_code, code, expected):
        body = {"detail": "nope"} | ({"code": code} if code else {})
        client = make_eoir_client(
            lambda request: httpx2.Response(status_code, json=body)
        )
        assert (await eoir.lookup(client, "999999999", "VE")).status == expected

    async def test_stats_count_retries_by_cause(self, case_response):
        responses = [
            retry_later(300),
            retry_later(12, status_code=429),
            upstream_error(),
            httpx2.Response(200, json=case_response()),
        ]
        client = make_eoir_client(lambda request: responses.pop(0))
        stats = eoir.LookupStats()

        await eoir.lookup(client, "999999999", "VE", stats=stats)

        assert stats == eoir.LookupStats(
            n_lookups=1,
            n_captchas=1,
            n_queue_full=1,
            n_upstream=1,
            backoff_seconds=313,
        )

    async def test_stats_count_final_failed_attempt(self):
        def handler(request):
            raise httpx2.ConnectError("boom")

        stats = eoir.LookupStats()
        await eoir.lookup(make_eoir_client(handler), "999999999", "VE", stats=stats)

        assert stats.n_network == 3
        assert stats.backoff_seconds == 1 + 2

    @pytest.mark.parametrize("status_code", [400, 502, 503])
    async def test_logs_never_contain_any_part_of_the_a_number(
        self, capsys, status_code
    ):
        client = make_eoir_client(
            lambda request: httpx2.Response(
                status_code,
                json={"detail": "Invalid A-Number: 999999123"},
                headers={"Retry-After": "600"},
            )
        )
        await eoir.lookup(client, "999999123", "VE")

        output = capsys.readouterr()
        assert "9123" not in output.out + output.err


# a third of the retry budget
WAIT = eoir.MAX_RETRY_WAIT // 3


class TestRetryLater:
    async def test_waits_out_retry_later_beyond_max_attempts(
        self, sleeps, case_response
    ):
        responses = [retry_later(60) for _ in range(6)]
        responses.append(httpx2.Response(200, json=case_response()))
        client = make_eoir_client(lambda request: responses.pop(0))
        stats = eoir.LookupStats()

        result = await eoir.lookup(client, "999999999", "VE", stats=stats)

        assert result.status == LookupStatus.OK
        assert stats.n_captchas == 6
        assert sleeps == [60] * (6)
        assert stats.backoff_seconds == sum(sleeps)

    async def test_gives_up_when_wait_budget_is_spent(self, sleeps):
        result = await eoir.lookup(
            make_eoir_client(lambda request: retry_later(WAIT)), "999999999", "VE"
        )

        assert result.status == LookupStatus.ERROR
        assert sleeps == [WAIT, WAIT, WAIT]

    async def test_zero_retry_after_still_waits_and_is_bounded(self, sleeps):
        result = await eoir.lookup(
            make_eoir_client(lambda request: retry_later(0)), "999999999", "VE"
        )

        assert result.status == LookupStatus.ERROR
        assert all(sleep >= eoir.MIN_RETRY_DELAY for sleep in sleeps)
        assert sum(sleeps) <= eoir.MAX_RETRY_WAIT

    async def test_quota_exceeded_fails_without_waiting(self, sleeps):
        attempts = []

        def handler(request):
            attempts.append(request)
            return httpx2.Response(
                429,
                json={"code": "quota_exceeded"},
                headers={
                    "X-RateLimit-Limit": "5",
                    "X-RateLimit-Remaining": "0",
                    "X-RateLimit-Reset": "1800000000",
                },
            )

        result = await eoir.lookup(make_eoir_client(handler), "999999999", "VE")

        assert result.status == LookupStatus.ERROR
        assert len(attempts) == 1
        assert sleeps == []


class TestUnreachable:
    async def test_waits_out_a_restart_beyond_max_attempts(self, sleeps, case_response):
        responses = [unreachable()] * 5 + [httpx2.Response(200, json=case_response())]
        client = make_eoir_client(lambda request: responses.pop(0))
        stats = eoir.LookupStats()

        result = await eoir.lookup(client, "999999999", "VE", stats=stats)

        assert result.ok
        assert sleeps == [eoir.UNREACHABLE_DELAY] * 5
        assert stats.n_upstream == 5

    async def test_gives_up_when_wait_budget_is_spent(self, sleeps):
        client = make_eoir_client(lambda request: unreachable())

        result = await eoir.lookup(client, "999999999", "VE")

        assert result.status == LookupStatus.ERROR
        waits = sleeps[: -(eoir.MAX_ATTEMPTS - 1)]
        assert sum(waits) == eoir.MAX_UNREACHABLE_WAIT

    async def test_upstream_errors_still_fail_after_max_attempts(self, sleeps):
        client = make_eoir_client(lambda request: upstream_error())

        result = await eoir.lookup(client, "999999999", "VE")

        assert result.status == LookupStatus.ERROR
        assert sleeps == [1, 2]


class TestRunCache:
    async def test_a_nationality_name_and_its_code_share_an_entry(self, case_response):
        responses = [httpx2.Response(200, json=case_response())]
        client = make_eoir_client(lambda request: responses.pop(0))
        cache = eoir.RunCache()

        first = await eoir.lookup(client, "999999999", "Venezuela", cache=cache)
        second = await eoir.lookup(client, "999999999", "ve", cache=cache)

        assert first.ok
        assert second == first

    async def test_failures_are_not_cached(self, case_response):
        responses = [
            httpx2.Response(404, json={"detail": "nope", "code": "case_not_found"}),
            httpx2.Response(200, json=case_response()),
        ]
        client = make_eoir_client(lambda request: responses.pop(0))
        cache = eoir.RunCache()

        failed = await eoir.lookup(client, "999999999", "VE", cache=cache)
        retried = await eoir.lookup(client, "999999999", "VE", cache=cache)

        assert not failed.ok
        assert retried.ok

    async def test_an_unknown_nationality_is_invalid(self):
        client = make_eoir_client(
            lambda request: httpx2.Response(400, json={"detail": "nope"})
        )

        result = await eoir.lookup(
            client, "999999999", "Atlantis", cache=eoir.RunCache()
        )

        assert result.status == LookupStatus.INVALID


def test_real_network_is_blocked():
    with pytest.raises(RuntimeError, match="network"):
        httpx2.get("http://192.0.2.1")
