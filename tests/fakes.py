"""In-memory stand-ins for Google, Mailgun and eoir-api, served over httpx2.MockTransport."""

from __future__ import annotations

import base64
import inspect
import json
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlsplit

import eoir_api_client
import httpx2
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from eoir_notifier.google import BASE_URL, SheetsClient
from eoir_notifier.mail import MAILGUN_BASE_URL

KEY = "fake-spreadsheet-id"
TOKEN = "fake-token"
EOIR_API_URL = "http://eoir.test"
SHEETS_PATH = urlsplit(BASE_URL).path


def _google_key() -> dict[str, str]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = private_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    return {
        "type": "service_account",
        "client_email": "notifier@example.iam.gserviceaccount.com",
        "private_key": pem.decode(),
        "token_uri": "https://oauth2.example.com/token",
    }


GOOGLE_KEY = _google_key()

CASES_HEADERS = [
    "A-Number",
    "Nationality",
    "Name",
    "Notes",
    "Hearing Date",
    "Hearing Time",
    "Type",
    "Judge",
    "Location",
    "Medium",
    "Decision",
    "Decision Date",
    "Last Checked",
    "Lookup Status",
    "Appeal Due",
    "Brief Due",
]

TRACKED_ROW = [
    "999-999-999",
    "Venezuela",
    "Jane Doe",
    "",
    "2026-09-01",  # prior hearing date (API fixture says 2026-08-06: moved earlier)
    "08:30",
    "Master",
    "Roe, Alex",
    "26 FEDERAL PLZ, 12TH FL RM1237, NEW YORK, NY 10278",
    "In person",
    "",  # Decision
    "",  # Decision Date
    "2026-07-25",
    "OK",
]


async def fake_token() -> str:
    return TOKEN


def _error(status_code: int, message: str) -> httpx2.Response:
    return httpx2.Response(status_code, json={"error": {"message": message}})


def _title(cell_range: str) -> str:
    title, _, _ = cell_range.partition("!")
    return title[1:-1].replace("''", "'")


@dataclass
class FakeSheets:
    """Serve spreadsheets of Cases and Notifications rows; record every request."""

    worksheets: dict[str, dict[str, list[list]]] = field(default_factory=dict)
    titles: dict[str, str] = field(default_factory=dict)
    requests: list[httpx2.Request] = field(default_factory=list)
    # key -> exception raised by its next values write
    fail_writes: dict[str, BaseException] = field(default_factory=dict)
    # keys the service account can't open
    denied: set[str] = field(default_factory=set)

    def add(
        self,
        key: str,
        cases_rows,
        *,
        recipients=(("a@example.com", ""),),
        title: str = "NYC Cases",
    ) -> FakeSheets:
        self.titles[key] = title
        self.worksheets[key] = {
            "Notifications": [
                ["Emails", "Send if no changes"],
                *([address, setting] for address, setting in recipients),
            ],
            "Cases": [CASES_HEADERS, *cases_rows],
        }
        return self

    def client(self) -> SheetsClient:
        return SheetsClient(
            httpx2.AsyncClient(transport=httpx2.MockTransport(self)), fake_token
        )

    def calls(self, key: str) -> list[httpx2.Request]:
        return [r for r in self.requests if _key(r) == key]

    def value_writes(self, key: str) -> list[dict]:
        """Return the bodies of the key's values:batchUpdate requests."""
        return [
            json.loads(r.content)
            for r in self.calls(key)
            if r.url.path.endswith("/values:batchUpdate")
        ]

    def written(self, key: str) -> bool:
        return bool(self.value_writes(key))

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        assert request.headers["authorization"] == f"Bearer {TOKEN}"
        key = _key(request)
        if key in self.denied:
            return _error(403, "The caller does not have permission")
        worksheets = self.worksheets.get(key)
        if worksheets is None:
            return _error(404, "Requested entity was not found.")
        rest = request.url.path.removeprefix(f"{SHEETS_PATH}/{key}")
        if request.method == "GET" and rest == "":
            return httpx2.Response(
                200,
                json={
                    "properties": {"title": self.titles[key]},
                    "sheets": [
                        {"properties": {"sheetId": index, "title": title}}
                        for index, title in enumerate(worksheets)
                    ],
                },
            )
        if request.method == "GET" and rest == "/values:batchGet":
            ranges = request.url.params.get_list("ranges")
            if missing := [r for r in ranges if _title(r) not in worksheets]:
                return _error(400, f"Unable to parse range: {missing[0]}")
            return httpx2.Response(
                200,
                json={
                    "valueRanges": [{"values": worksheets[_title(r)]} for r in ranges]
                },
            )
        if rest == "/values:batchUpdate":
            if error := self.fail_writes.pop(key, None):
                raise error
            return httpx2.Response(200, json={})
        if rest == ":batchUpdate":
            return httpx2.Response(200, json={})
        return _error(400, "unexpected request")


def _key(request: httpx2.Request) -> str:
    path = request.url.path.removeprefix(f"{SHEETS_PATH}/")
    return path.split("/")[0].split(":")[0]


def case_rows(numbers):
    """Build a tracked row per number, each with its own A-number."""
    return [[f"{n:03d}-999-999", *TRACKED_ROW[1:]] for n in numbers]


def make_sheets(cases_rows, *, recipients=(("a@example.com", ""),), keys=(KEY,)):
    sheets = FakeSheets()
    for key in keys:
        sheets.add(key, cases_rows, recipients=recipients)
    return sheets


MAILGUN_API_KEY = "fake-mailgun-key"


@dataclass
class FakeMail:
    """Record Mailgun messages; `fail` maps an address to an exception to raise once."""

    messages: list[dict] = field(default_factory=list)
    fail: dict[str, BaseException] = field(default_factory=dict)
    api_key: str = MAILGUN_API_KEY
    n_rejected: int = 0

    @property
    def sent(self) -> list[str]:
        return [address for m in self.messages for address in m["data"]["to"]]

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        scheme, _, encoded = request.headers["authorization"].partition(" ")
        assert scheme == "Basic"
        auth = tuple(base64.b64decode(encoded).decode().split(":", 1))
        if auth != ("api", self.api_key):
            self.n_rejected += 1
            return httpx2.Response(401, text="Forbidden")
        form = parse_qs(request.content.decode())
        data = {name: values[0] for name, values in form.items()} | {"to": form["to"]}
        (address,) = data["to"]
        if error := self.fail.pop(address, None):
            raise error
        self.messages.append({"url": str(request.url), "auth": auth, "data": data})
        return httpx2.Response(200, json={"id": "fake"})


def eoir_api(
    case_response=dict,
    *,
    status_code=200,
    error_code=None,
    headers=None,
    on_lookup=None,
):
    """Return an eoir-api handler; `on_lookup` gets each request body and may be async."""
    error_body = {"detail": "nope"} | ({"code": error_code} if error_code else {})

    async def handler(request: httpx2.Request) -> httpx2.Response:
        if on_lookup and inspect.isawaitable(
            result := on_lookup(json.loads(request.content))
        ):
            await result
        return httpx2.Response(
            status_code,
            json=case_response() if status_code == 200 else error_body,
            headers=headers,
        )

    return handler


def make_eoir_client(handler) -> eoir_api_client.AsyncClient:
    return eoir_api_client.AsyncClient(
        EOIR_API_URL,
        "fake-secret",
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
    )


def token_endpoint(request: httpx2.Request) -> httpx2.Response:
    return httpx2.Response(200, json={"access_token": TOKEN, "expires_in": 3600})


def fake_transport(
    *, sheets: FakeSheets | None = None, mail: FakeMail | None = None, eoir=None
) -> httpx2.MockTransport:
    """Return a transport routing Google, Mailgun and eoir-api requests to the fakes."""
    routes = {
        urlsplit(GOOGLE_KEY["token_uri"]).hostname: token_endpoint,
        urlsplit(BASE_URL).hostname: sheets,
        urlsplit(MAILGUN_BASE_URL).hostname: mail,
        urlsplit(EOIR_API_URL).hostname: eoir,
    }

    def handler(request: httpx2.Request):
        if route := routes.get(request.url.host):
            return route(request)
        raise AssertionError(f"unexpected request to {request.url.host}")

    return httpx2.MockTransport(handler)
