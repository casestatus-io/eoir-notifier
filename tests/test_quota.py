from __future__ import annotations

import pytest

from eoir_notifier.config import parse_config
from eoir_notifier.google import WorksheetNotFound
from eoir_notifier.quota import Usage, count_sheet, skip_reason
from tests.fakes import KEY, TRACKED_ROW, make_sheets


def config_with(**organization):
    return parse_config(
        {
            "settings": {"case_limit_grace": 10, "default_recipient_limit": 10},
            "organizations": [{"name": "Acme Legal Aid", **organization}],
        }
    )


def reason(usage, **organization):
    config = config_with(**organization)
    return skip_reason(config, config.organizations[0], usage)


@pytest.mark.parametrize(
    ("cases", "skipped"),
    [(510, False), (511, True)],
)
def test_case_limit_has_a_grace(cases, skipped):
    assert (reason(Usage(cases, 1), case_limit=500) is not None) is skipped


def test_omitted_case_limit_is_unlimited():
    assert reason(Usage(100_000, 1)) is None


@pytest.mark.parametrize(
    ("recipients", "skipped"),
    [(10, False), (11, True)],
)
def test_recipient_limit_has_no_grace(recipients, skipped):
    assert (reason(Usage(1, recipients), recipient_limit=10) is not None) is skipped


def test_omitted_recipient_limit_uses_the_default():
    assert reason(Usage(1, 11)) == "11 recipients exceed the limit of 10"


@pytest.mark.anyio
async def test_count_sheet_counts_an_empty_recipient_list_as_zero(store):
    sheets = make_sheets([TRACKED_ROW], recipients=[])

    count = await count_sheet(sheets.client(), store, KEY, set())

    assert (count.case_count, count.recipient_count) == (1, 0)


@pytest.mark.anyio
async def test_count_sheet_reads_both_worksheets_unformatted_in_one_values_request(
    store,
):
    sheets = make_sheets([TRACKED_ROW], recipients=[("a@example.com", "")])

    count = await count_sheet(sheets.client(), store, KEY, set())

    (request,) = [r for r in sheets.requests if r.url.path.endswith(":batchGet")]
    assert request.url.params.get_list("ranges") == ["'Cases'", "'Notifications'"]
    assert request.url.params["valueRenderOption"] == "UNFORMATTED_VALUE"
    assert (count.case_count, count.recipient_count) == (1, 1)


@pytest.mark.anyio
async def test_count_sheet_requires_the_notifications_worksheet(store):
    sheets = make_sheets([TRACKED_ROW])
    del sheets.worksheets[KEY]["Notifications"]

    with pytest.raises(WorksheetNotFound):
        await count_sheet(sheets.client(), store, KEY, set())


@pytest.mark.anyio
async def test_case_on_sheets_of_two_organizations_is_an_overall_duplicate(store):
    sheets = make_sheets([TRACKED_ROW], keys=("sheet-a", "sheet-b"))
    seen_anywhere = set()

    await count_sheet(sheets.client(), store, "sheet-a", set(), seen_anywhere)
    count = await count_sheet(sheets.client(), store, "sheet-b", set(), seen_anywhere)

    assert count.duplicate_case_count == 0
    assert count.overall_duplicate_case_count == 1


@pytest.mark.anyio
async def test_count_without_other_organizations_keeps_the_overall_duplicates(store):
    sheets = make_sheets([TRACKED_ROW], keys=("sheet-a", "sheet-b"))
    seen_anywhere = set()
    await count_sheet(sheets.client(), store, "sheet-a", set(), seen_anywhere)
    await count_sheet(sheets.client(), store, "sheet-b", set(), seen_anywhere)

    await count_sheet(sheets.client(), store, "sheet-b", set())

    counts = await store.sheet_counts()
    assert counts["sheet-b"].overall_duplicate_case_count == 1
