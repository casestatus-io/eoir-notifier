"""Async Google Sheets client."""

from __future__ import annotations

import asyncio
from asyncio import sleep
from dataclasses import dataclass, field
from functools import cached_property
from typing import TYPE_CHECKING, Any, NamedTuple

import httpx2
import structlog
from google.auth import exceptions, transport
from google.oauth2.service_account import Credentials

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterable, Mapping

    from eoir_notifier.diff import Cell

    Token = Callable[[], Awaitable[str]]

logger = structlog.get_logger()

BASE_URL = "https://sheets.googleapis.com/v4/spreadsheets"
SPREADSHEET_URL = "https://docs.google.com/spreadsheets/d/{spreadsheet_id}"
SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]

RETRIES = 4
RETRY_STATUSES = frozenset({408, 429, 500, 502, 503, 504})
BACKOFF_FACTOR = 2
MAX_BACKOFF = 120


def delay(retry: int, response: httpx2.Response | None) -> float:
    """Return the wait before retry number `retry` (1-based), honouring Retry-After."""
    after = response.headers.get("retry-after") if response is not None else None
    if after is not None and after.isdigit():
        return min(float(after), MAX_BACKOFF)
    if retry <= 1:
        return 0
    return min(BACKOFF_FACTOR * 2 ** (retry - 1), MAX_BACKOFF)


class APIError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(f"[{status_code}]: {message}")
        self.status_code = status_code


class SpreadsheetNotFound(APIError):  # noqa: N818 - error type the UI shows
    pass


class PermissionDenied(APIError):  # noqa: N818 - error type the UI shows
    pass


class WorksheetNotFound(Exception):  # noqa: N818 - error type the UI shows
    pass


class AuthResponse(NamedTuple):
    status: int
    headers: Mapping[str, str]
    data: bytes


@dataclass(frozen=True)
class AuthRequest(transport.Request):
    """Send google-auth's token requests through httpx2."""

    http: httpx2.Client

    def __call__(
        self, url, method="GET", body=None, headers=None, timeout=None, **kwargs
    ):
        try:
            response = self.http.request(
                method,
                url,
                content=body,
                headers=headers,
                timeout=httpx2.USE_CLIENT_DEFAULT if timeout is None else timeout,
            )
        except httpx2.TransportError as exc:
            raise exceptions.TransportError(exc) from exc
        return AuthResponse(response.status_code, response.headers, response.content)


@dataclass
class TokenSource:
    """Serve an access token, refreshing it when missing or near expiry."""

    google_key: dict[str, Any]
    request: AuthRequest
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    @cached_property
    def credentials(self) -> Credentials:
        return Credentials.from_service_account_info(self.google_key, scopes=SCOPES)

    async def __call__(self) -> str:
        async with self.lock:
            if not self.credentials.valid:
                # google-auth refreshes with blocking I/O
                await asyncio.to_thread(self.credentials.refresh, self.request)
            token = self.credentials.token
        if token is None:
            raise RuntimeError("no access token")
        return token


def quote_title(title: str) -> str:
    """Quote a worksheet title for an A1 range."""
    return "'" + title.replace("'", "''") + "'"


def column_letter(index: int) -> str:
    """Return the letters of a 0-indexed column."""
    letters = ""
    index += 1
    while index:
        index, remainder = divmod(index - 1, 26)
        letters = chr(ord("A") + remainder) + letters
    return letters


def a1(row: int, column: int) -> str:
    """Return the A1 name of a 1-indexed cell."""
    return f"{column_letter(column - 1)}{row}"


@dataclass(frozen=True)
class Spreadsheet:
    spreadsheet_id: str
    title: str
    sheet_ids: dict[str, int]

    @property
    def url(self) -> str:
        return SPREADSHEET_URL.format(spreadsheet_id=self.spreadsheet_id)

    def require(self, *titles: str) -> None:
        """Raise WorksheetNotFound for the first missing worksheet."""
        for title in titles:
            if title not in self.sheet_ids:
                raise WorksheetNotFound(title)


@dataclass(frozen=True)
class SheetsClient:
    """Make the Sheets API calls the app needs; values are written RAW unless asked."""

    http: httpx2.AsyncClient
    token: Token

    async def spreadsheet(self, spreadsheet_id: str) -> Spreadsheet:
        body = await self._request(
            "GET",
            spreadsheet_id,
            params={"fields": "properties.title,sheets.properties(sheetId,title)"},
        )
        return Spreadsheet(
            spreadsheet_id=spreadsheet_id,
            title=body["properties"]["title"],
            sheet_ids={
                s["properties"]["title"]: s["properties"]["sheetId"]
                for s in body.get("sheets", [])
            },
        )

    async def batch_get(
        self, spreadsheet_id: str, ranges: Iterable[str]
    ) -> list[list[list[Cell]]]:
        """Read ranges unformatted: dates come back as serials, A-Numbers can be ints."""
        params = [("ranges", r) for r in ranges]
        params.append(("valueRenderOption", "UNFORMATTED_VALUE"))
        body = await self._request(
            "GET", f"{spreadsheet_id}/values:batchGet", params=params
        )
        return [value_range.get("values", []) for value_range in body["valueRanges"]]

    async def batch_update_values(
        self,
        spreadsheet_id: str,
        data: list[dict[str, Any]],
        *,
        user_entered: bool = False,
    ) -> None:
        option = "USER_ENTERED" if user_entered else "RAW"
        await self._request(
            "POST",
            f"{spreadsheet_id}/values:batchUpdate",
            json={"valueInputOption": option, "data": data},
        )

    async def batch_update(
        self, spreadsheet_id: str, requests: list[dict[str, Any]]
    ) -> None:
        await self._request(
            "POST", f"{spreadsheet_id}:batchUpdate", json={"requests": requests}
        )

    async def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        url = f"{BASE_URL}/{path}"
        retry = 0
        while True:
            headers = {"Authorization": f"Bearer {await self.token()}"}
            response = None
            try:
                response = await self.http.request(
                    method, url, headers=headers, **kwargs
                )
            except httpx2.TransportError:
                if retry >= RETRIES:
                    raise
            else:
                if response.is_success:
                    return response.json()
                if response.status_code not in RETRY_STATUSES or retry >= RETRIES:
                    raise _error(response)
            retry += 1
            wait = delay(retry, response)
            logger.warning(
                "sheets request retried",
                status_code=None if response is None else response.status_code,
                delay=wait,
            )
            await sleep(wait)


def _error(response: httpx2.Response) -> APIError:
    """Build the error for a failed response; it carries only the status and Google's message."""
    try:
        message = response.json()["error"]["message"]
    except Exception:  # noqa: BLE001 - not Google's JSON error body
        message = response.reason_phrase
    error_type = {404: SpreadsheetNotFound, 403: PermissionDenied}.get(
        response.status_code, APIError
    )
    return error_type(response.status_code, message)
