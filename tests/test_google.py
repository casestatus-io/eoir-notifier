from __future__ import annotations

import asyncio
import json
from urllib.parse import parse_qs

import httpx2
import pytest

from eoir_notifier import google
from eoir_notifier.google import AuthRequest, SheetsClient, TokenSource
from tests.fakes import GOOGLE_KEY, fake_token

pytestmark = pytest.mark.anyio


def client(handler) -> tuple[SheetsClient, list[httpx2.Request]]:
    requests = []

    def record(request):
        requests.append(request)
        return handler(request)

    http = httpx2.AsyncClient(transport=httpx2.MockTransport(record))
    return SheetsClient(http, fake_token), requests


def ok(request):
    return httpx2.Response(200, json={"valueRanges": [{"values": [["a"]]}]})


def error(status_code, message="nope"):
    return lambda request: httpx2.Response(
        status_code, json={"error": {"message": message}}
    )


async def test_batch_update_values_is_raw_unless_user_entered():
    sheets, requests = client(ok)
    data = [{"range": "'Cases'!I2", "values": [["=SUM(A1)"]]}]

    await sheets.batch_update_values("key", data)
    await sheets.batch_update_values("key", data, user_entered=True)

    raw, user_entered = (json.loads(r.content) for r in requests)
    assert raw == {"valueInputOption": "RAW", "data": data}
    assert user_entered["valueInputOption"] == "USER_ENTERED"


async def test_batch_get_reads_ranges_in_one_request():
    sheets, requests = client(
        lambda request: httpx2.Response(
            200, json={"valueRanges": [{"values": [["a"]]}, {}]}
        )
    )

    values = await sheets.batch_get("key", ["'Cases'", "'Notifications'"])

    assert values == [[["a"]], []]
    (request,) = requests
    assert request.url.params.get_list("ranges") == ["'Cases'", "'Notifications'"]
    assert request.url.params["valueRenderOption"] == "UNFORMATTED_VALUE"


async def test_requests_carry_the_token():
    sheets, requests = client(ok)

    await sheets.batch_get("key", ["'Cases'"])

    assert requests[0].headers["authorization"] == "Bearer fake-token"


async def test_spreadsheet_reads_title_and_sheet_ids():
    sheets, requests = client(
        lambda request: httpx2.Response(
            200,
            json={
                "properties": {"title": "NYC Cases"},
                "sheets": [{"properties": {"sheetId": 9, "title": "Cases"}}],
            },
        )
    )

    spreadsheet = await sheets.spreadsheet("key")

    assert spreadsheet.title == "NYC Cases"
    assert spreadsheet.url == "https://docs.google.com/spreadsheets/d/key"
    assert spreadsheet.sheet_ids == {"Cases": 9}
    spreadsheet.require("Cases")
    with pytest.raises(google.WorksheetNotFound):
        spreadsheet.require("Cases", "Notifications")
    assert "fields" in requests[0].url.params


async def test_transient_errors_are_retried_a_bounded_number_of_times(sleeps):
    sheets, requests = client(error(503))

    with pytest.raises(google.APIError) as caught:
        await sheets.batch_get("key", ["'Cases'"])

    assert caught.value.status_code == 503
    assert len(requests) == 1 + google.RETRIES
    assert sleeps == [0, 4, 8, 16]


async def test_retry_after_is_honoured(sleeps):
    responses = [
        httpx2.Response(429, headers={"Retry-After": "7"}, json={}),
        ok(None),
    ]
    sheets, _ = client(lambda request: responses.pop(0))

    assert await sheets.batch_get("key", ["'Cases'"]) == [[["a"]]]
    assert sleeps == [7]


async def test_network_errors_are_retried(sleeps):
    attempts = []

    def handler(request):
        attempts.append(request)
        if len(attempts) == 1:
            raise httpx2.ConnectError("down")
        return ok(request)

    sheets, _ = client(handler)

    assert await sheets.batch_get("key", ["'Cases'"]) == [[["a"]]]


@pytest.mark.parametrize(
    ("status_code", "error_type"),
    [
        (400, google.APIError),
        (404, google.SpreadsheetNotFound),
        (403, google.PermissionDenied),
    ],
)
async def test_client_errors_are_not_retried(sleeps, status_code, error_type):
    sheets, requests = client(error(status_code))

    with pytest.raises(error_type):
        await sheets.batch_get("key", ["'Cases'"])

    assert len(requests) == 1
    assert sleeps == []


async def test_errors_carry_the_status_code_and_googles_message():
    sheets, _ = client(error(403, "The caller does not have permission"))

    with pytest.raises(google.APIError) as caught:
        await sheets.batch_get("key", ["'Cases'"])

    assert caught.value.status_code == 403
    assert str(caught.value) == "[403]: The caller does not have permission"


@pytest.mark.parametrize(
    ("index", "letters"), [(0, "A"), (25, "Z"), (26, "AA"), (51, "AZ"), (702, "AAA")]
)
def test_column_letter(index, letters):
    assert google.column_letter(index) == letters


def token_source():
    """Return a token source over a recording transport, and its requests."""
    requests = []

    def handler(request):
        requests.append(request)
        token = f"token-{len(requests)}"
        return httpx2.Response(200, json={"access_token": token, "expires_in": 3600})

    http = httpx2.Client(transport=httpx2.MockTransport(handler))
    return TokenSource(GOOGLE_KEY, AuthRequest(http)), requests


async def test_token_refresh_posts_to_the_token_uri_and_the_token_reaches_sheets():
    token, token_requests = token_source()
    sheets_requests = []

    def sheets_handler(request):
        sheets_requests.append(request)
        return ok(request)

    sheets = SheetsClient(
        httpx2.AsyncClient(transport=httpx2.MockTransport(sheets_handler)), token
    )

    await sheets.batch_get("key", ["'Cases'"])

    (refresh,) = token_requests
    assert (refresh.method, str(refresh.url)) == ("POST", GOOGLE_KEY["token_uri"])
    assert "assertion" in parse_qs(refresh.content.decode())
    assert sheets_requests[0].headers["authorization"] == "Bearer token-1"


async def test_token_is_refreshed_once_when_missing():
    token, requests = token_source()

    tokens = await asyncio.gather(token(), token(), token())

    assert tokens == ["token-1"] * 3
    assert len(requests) == 1


async def test_valid_token_is_reused():
    token, requests = token_source()

    assert await token() == await token() == "token-1"
    assert len(requests) == 1


async def test_token_network_error_is_a_google_auth_transport_error():
    def down(request):
        raise httpx2.ConnectError("down")

    request = AuthRequest(httpx2.Client(transport=httpx2.MockTransport(down)))

    with pytest.raises(google.exceptions.TransportError):
        request("https://oauth2.example.com/token", method="POST")
