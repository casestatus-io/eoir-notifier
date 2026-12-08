"""All Google Sheets I/O: reading Cases/Notifications, writing back hearing info."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import structlog
from acis_core.a_numbers import InvalidANumberError, normalize_a_number

from eoir_notifier.diff import Cell, PriorState, cell_text
from eoir_notifier.format import decision_label, medium_label, type_label
from eoir_notifier.google import a1, quote_title

if TYPE_CHECKING:
    import datetime as dt
    from collections.abc import Sequence

    from eoir_notifier.eoir import CaseResult
    from eoir_notifier.google import SheetsClient, Spreadsheet

logger = structlog.get_logger()

CASES_WORKSHEET = "Cases"
NOTIFICATIONS_WORKSHEET = "Notifications"

SEND_IF_NO_CHANGES_HEADER = "Send if no changes"
TRUTHY = {"yes", "true"}

REQUIRED_INPUT_HEADERS = ("A-Number", "Nationality")
WRITEBACK_HEADERS = (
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
)
NUMBER_FORMATS = {
    "DATE": ("Hearing Date", "Decision Date", "Appeal Due", "Brief Due"),
    "TIME": ("Hearing Time",),
    "DATE_TIME": ("Last Checked",),
}
USER_ENTERED_HEADERS = frozenset(
    name for headers in NUMBER_FORMATS.values() for name in headers
)


@dataclass
class CaseRow:
    row_number: int  # 1-indexed
    a_number_raw: str
    nationality: str
    name: str
    notes: str
    prior: PriorState

    @property
    def a_number(self) -> str | None:
        try:
            return normalize_a_number(self.a_number_raw)
        except InvalidANumberError:
            return None

    @property
    def key(self) -> tuple[str, str]:
        """Key to identify the case across rows and sheets, for de-duplication."""
        return (self.a_number or self.a_number_raw, self.nationality.lower())

    @property
    def is_affirmative(self) -> bool:
        return "affirmative" in self.notes.casefold()


@dataclass(frozen=True)
class Recipient:
    row_number: int  # 1-indexed
    address: str
    send_if_no_changes: bool


def parse_recipients(values: Sequence[Sequence[Cell]]) -> list[Recipient]:
    setting_index = (
        _column_map(values[0]).get(SEND_IF_NO_CHANGES_HEADER.casefold())
        if values
        else None
    )
    recipients: list[Recipient] = []
    seen: set[str] = set()
    for row_number, row in enumerate(values, start=1):
        address = cell_text(row[0]).strip() if row else ""
        if not address:
            continue
        if row_number == 1 and "@" not in address:
            continue  # header label
        if address.casefold() in seen:
            continue
        seen.add(address.casefold())
        setting = (
            cell_text(row[setting_index])
            if setting_index is not None and setting_index < len(row)
            else ""
        )
        recipients.append(
            Recipient(
                row_number=row_number,
                address=address,
                send_if_no_changes=setting.casefold() in TRUTHY,
            )
        )
    return recipients


@dataclass(frozen=True)
class SheetData:
    spreadsheet: Spreadsheet
    header: Sequence[Cell]
    cases: list[CaseRow]
    recipients: list[Recipient]


async def read(client: SheetsClient, spreadsheet_id: str) -> SheetData:
    """Read a spreadsheet's case rows, recipients and Cases header row in one values request."""
    spreadsheet = await client.spreadsheet(spreadsheet_id)
    spreadsheet.require(CASES_WORKSHEET, NOTIFICATIONS_WORKSHEET)
    cases, notifications = await client.batch_get(
        spreadsheet_id,
        [quote_title(CASES_WORKSHEET), quote_title(NOTIFICATIONS_WORKSHEET)],
    )
    return SheetData(
        spreadsheet=spreadsheet,
        header=cases[0] if cases else [],
        cases=parse_cases(cases),
        recipients=parse_recipients(notifications),
    )


def parse_cases(values: Sequence[Sequence[Cell]]) -> list[CaseRow]:
    if not values:
        raise RuntimeError(f"the {CASES_WORKSHEET!r} worksheet is empty")
    header = values[0]
    columns = _column_map(header)
    missing_headers = [
        name for name in REQUIRED_INPUT_HEADERS if name.casefold() not in columns
    ]
    if missing_headers:
        raise RuntimeError(
            f"unexpected header row {header!r}; "
            f"missing required column(s) {missing_headers}"
        )

    def cell(row: Sequence[Cell], header_name: str) -> Cell:
        index = columns.get(header_name.casefold())
        if index is None or index >= len(row):
            return ""
        return row[index]

    rows: list[CaseRow] = []
    seen: set[tuple[str, str]] = set()
    for row_number, row in enumerate(values[1:], start=2):
        a_number_raw = cell_text(cell(row, "A-Number"))
        nationality = cell_text(cell(row, "Nationality"))
        if not a_number_raw and not nationality:
            continue  # blank row
        case_row = CaseRow(
            row_number=row_number,
            a_number_raw=a_number_raw,
            nationality=nationality,
            name=cell_text(cell(row, "Name")),
            notes=cell_text(cell(row, "Notes")),
            prior=PriorState.from_cells(
                date=cell(row, "Hearing Date"),
                time=cell(row, "Hearing Time"),
                hearing_type=cell(row, "Type"),
                judge=cell(row, "Judge"),
                location=cell(row, "Location"),
                medium=cell(row, "Medium"),
                decision_date=cell(row, "Decision Date"),
                brief_due=cell(row, "Brief Due"),
                last_checked=cell(row, "Last Checked"),
                lookup_status=cell(row, "Lookup Status"),
            ),
        )
        key = case_row.key
        if key in seen:
            logger.warning("skipping duplicate row", row_number=row_number)
            continue
        seen.add(key)
        rows.append(case_row)
    return rows


def _column_map(header: Sequence[Cell]) -> dict[str, int]:
    return {
        cell_text(cell).casefold(): index
        for index, cell in enumerate(header)
        if cell_text(cell)
    }


async def ensure_writeback_columns(
    client: SheetsClient, spreadsheet_id: str, header: Sequence[Cell]
) -> dict[str, int]:
    """Return {writeback header: 0-indexed column}, appending any missing columns."""
    columns = _column_map(header)
    missing = [name for name in WRITEBACK_HEADERS if name.casefold() not in columns]
    if missing:
        start = len(header)
        title = quote_title(CASES_WORKSHEET)
        cell_range = f"{title}!{a1(1, start + 1)}:{a1(1, start + len(missing))}"
        await client.batch_update_values(
            spreadsheet_id, [{"range": cell_range, "values": [missing]}]
        )
        columns |= {
            name.casefold(): start + offset for offset, name in enumerate(missing)
        }
    return {name: columns[name.casefold()] for name in WRITEBACK_HEADERS}


async def ensure_writeback_formats(
    client: SheetsClient, spreadsheet_id: str, sheet_id: int, columns: dict[str, int]
) -> None:
    """Apply each date column's number format, from row 2 down, with no pattern:
    the spreadsheet's own locale decides how dates render.
    """
    await client.batch_update(
        spreadsheet_id,
        [
            {
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": 1,
                        "startColumnIndex": columns[name],
                        "endColumnIndex": columns[name] + 1,
                    },
                    "cell": {"userEnteredFormat": {"numberFormat": {"type": kind}}},
                    "fields": "userEnteredFormat(numberFormat)",
                }
            }
            for kind, headers in NUMBER_FORMATS.items()
            for name in headers
        ],
    )


@dataclass(frozen=True)
class CellUpdate:
    range: str
    value: str
    # dates go USER_ENTERED so Sheets stores them as dates; free text goes RAW
    user_entered: bool


def build_row_update(
    row: CaseRow,
    result: CaseResult,
    columns: dict[str, int],
    *,
    checked_at: dt.datetime,
) -> list[CellUpdate]:
    """Build one row's cell updates."""
    values_by_header: dict[str, str] = {"Lookup Status": str(result.status)}
    if not result.status.temporary:
        values_by_header["Last Checked"] = checked_at.strftime("%Y-%m-%d %H:%M")
    if result.ok:
        hearing = result.case.hearing
        decision = result.case.decision
        appeal = result.case.appeal
        values_by_header |= {
            "Hearing Date": hearing.date.isoformat() if hearing else "",
            "Hearing Time": hearing.time.strftime("%H:%M")
            if hearing and hearing.time
            else "",
            "Type": type_label(hearing.type) if hearing else "",
            "Judge": (hearing.judge or "") if hearing else "",
            "Location": (hearing.location or "") if hearing else "",
            "Medium": medium_label(hearing.medium) if hearing else "",
            "Decision": decision_label(decision.outcome) if decision else "",
            "Decision Date": decision.date.isoformat() if decision else "",
            "Appeal Due": appeal.due.isoformat() if appeal.due else "",
            "Brief Due": appeal.brief_due.isoformat() if appeal.brief_due else "",
        }
    return [
        CellUpdate(
            range=f"{quote_title(CASES_WORKSHEET)}!"
            f"{a1(row.row_number, columns[name] + 1)}",
            value=value,
            user_entered=name in USER_ENTERED_HEADERS,
        )
        for name, value in values_by_header.items()
    ]


async def apply_updates(
    client: SheetsClient, spreadsheet_id: str, updates: list[CellUpdate]
) -> None:
    """Send one batch per valueInputOption. RAW goes first: Last Checked rides
    with the dates, so a failure between the two calls leaves the row
    un-advanced and tomorrow's run re-fires the alert.
    """
    for user_entered in (False, True):
        data = [
            {"range": u.range, "values": [[u.value]]}
            for u in updates
            if u.user_entered is user_entered
        ]
        if data:
            await client.batch_update_values(
                spreadsheet_id, data, user_entered=user_entered
            )
