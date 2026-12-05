from __future__ import annotations

import copy
from pathlib import Path

import pytest

from eoir_notifier.config import (
    ConfigError,
    load_config,
    parse_config,
    scheduled_sheets,
)

EXAMPLE = Path(__file__).parent.parent / "config.example.toml"

VALID = {
    "schedule": {
        "timezone": "America/New_York",
        "runs": [
            {"name": "daily", "cron": "8 5 * * *"},
            {"name": "dry-run", "cron": "0 15 * * *", "mode": "dry_run"},
        ],
    },
    "organizations": [
        {
            "name": "Acme Legal Aid",
            "case_limit": 500,
            "sheets": [
                {"spreadsheet_id": "key-a", "label": "Lawyer A"},
                {"spreadsheet_id": "key-b", "label": "Lawyer B", "enabled": False},
            ],
        },
        {
            "name": "Globex Immigration",
            "sheets": [{"spreadsheet_id": "key-c", "label": "Main"}],
        },
    ],
}


def with_changes(change):
    raw = copy.deepcopy(VALID)
    change(raw)
    return raw


def test_example_config_loads():
    config = load_config(EXAMPLE)
    assert [run.name for run in config.schedule.runs] == ["daily"]
    assert [s.enabled for _, s in config.sheets()] == [True, False]


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(
            lambda raw: raw["organizations"][1]["sheets"].append(
                {"spreadsheet_id": "key-a", "label": "Copy"}
            ),
            id="duplicate spreadsheet ID across organizations",
        ),
        pytest.param(
            lambda raw: raw["organizations"][1].update(name="Acme Legal Aid"),
            id="duplicate organization name",
        ),
        pytest.param(
            lambda raw: raw["schedule"]["runs"][1].update(name="daily"),
            id="duplicate schedule name",
        ),
        pytest.param(
            lambda raw: raw["schedule"]["runs"][0].update(cron="61 5 * * *"),
            id="cron value out of range",
        ),
        pytest.param(
            lambda raw: raw["schedule"].update(timezone="America/Nowhere"),
            id="unknown timezone",
        ),
        pytest.param(
            lambda raw: raw["schedule"]["runs"][0].update(mode="skip_email"),
            id="unknown mode",
        ),
        pytest.param(
            lambda raw: raw["schedule"]["runs"][0].update(name="daily run"),
            id="schedule name with a space",
        ),
        pytest.param(
            lambda raw: raw["organizations"][0].update(case_limit=0),
            id="zero case limit",
        ),
        pytest.param(
            lambda raw: raw["organizations"][0].update(tier="gold"),
            id="unknown field",
        ),
    ],
)
def test_invalid_config_raises(change):
    with pytest.raises(ConfigError):
        parse_config(with_changes(change))


def test_duplicate_spreadsheet_id_error_does_not_name_the_key():
    raw = with_changes(
        lambda raw: raw["organizations"][1]["sheets"].append(
            {"spreadsheet_id": "key-a", "label": "Copy"}
        )
    )
    with pytest.raises(ConfigError) as exc_info:
        parse_config(raw)
    assert "key-a" not in str(exc_info.value)


def test_sheet_without_label_is_shown_by_truncated_key():
    def change(raw):
        raw["organizations"][1]["sheets"] = [{"spreadsheet_id": "abcdefghij"}]

    config = parse_config(with_changes(change))
    assert config.organizations[1].sheets[0].display_label == "...efghij"


def test_missing_file_raises(tmp_path):
    with pytest.raises(ConfigError):
        load_config(tmp_path / "config.toml")


def test_invalid_toml_raises(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("[[organizations]\n")
    with pytest.raises(ConfigError):
        load_config(path)


def test_scheduled_run_picks_enabled_sheets_in_config_order():
    assert scheduled_sheets(parse_config(VALID)) == [
        "key-a",
        "key-c",
    ]
