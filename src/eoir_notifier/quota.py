"""Sheet counts and per-organization quota checks, through the Sheets API only."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from eoir_notifier import sheet

if TYPE_CHECKING:
    from collections.abc import Iterable

    from eoir_notifier.config import Config, Organization
    from eoir_notifier.db import RunStore
    from eoir_notifier.google import SheetsClient
    from eoir_notifier.runs import SheetCount


@dataclass(frozen=True)
class Usage:
    cases: int
    recipients: int

    @classmethod
    def of(cls, counts: Iterable[SheetCount]) -> Usage:
        counts = list(counts)
        return cls(
            cases=sum(c.case_count for c in counts),
            recipients=sum(c.recipient_count for c in counts),
        )


async def count_sheet(
    client: SheetsClient, store: RunStore, spreadsheet_id: str
) -> SheetCount:
    """Count a sheet's case rows and recipients, with no lookups, and save the count."""
    data = await sheet.read(client, spreadsheet_id)
    return await store.save_sheet_count(
        spreadsheet_id,
        title=data.spreadsheet.title,
        case_count=len(data.cases),
        recipient_count=len(data.recipients),
    )


async def organization_usage(
    client: SheetsClient, store: RunStore, organization: Organization
) -> Usage:
    """Sum fresh counts over the organization's enabled sheets; a person on two sheets counts twice."""
    return Usage.of(
        [
            await count_sheet(client, store, s.spreadsheet_id)
            for s in organization.sheets
            if s.enabled
        ]
    )


def skip_reason(config: Config, organization: Organization, usage: Usage) -> str | None:
    limit = organization.case_limit
    if limit is not None and usage.cases > limit + config.settings.case_limit_grace:
        return f"{usage.cases} cases exceed the limit of {limit}"
    recipient_limit = config.recipient_limit(organization)
    if usage.recipients > recipient_limit:
        return f"{usage.recipients} recipients exceed the limit of {recipient_limit}"
    return None
