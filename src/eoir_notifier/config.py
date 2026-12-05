"""config.toml: organizations, their sheets, the schedule and tuning settings."""

from __future__ import annotations

import tomllib
from collections import Counter
from enum import StrEnum, auto
from typing import TYPE_CHECKING, Annotated

import msgspec
from litestar_queues import ScheduleConfig

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator
    from pathlib import Path

SCHEDULE_PREFIX = "notify."


class ConfigError(Exception):
    pass


class Mode(StrEnum):
    NORMAL = auto()
    DRY_RUN = auto()
    # skip email: write back only; how a new sheet is baselined
    SILENT = auto()

    @property
    def sends(self) -> bool:
        return self is Mode.NORMAL

    @property
    def writes_back(self) -> bool:
        return self is not Mode.DRY_RUN


class _Base(msgspec.Struct, kw_only=True, forbid_unknown_fields=True):
    pass


Positive = Annotated[int, msgspec.Meta(ge=1)]
NonNegative = Annotated[int, msgspec.Meta(ge=0)]
SafeName = Annotated[str, msgspec.Meta(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$")]
NonEmpty = Annotated[str, msgspec.Meta(min_length=1)]


def short_id(spreadsheet_id: str) -> str:
    """Identify a spreadsheet in logs without naming it."""
    return f"...{spreadsheet_id[-6:]}"


class Sheet(_Base):
    spreadsheet_id: NonEmpty
    label: NonEmpty | None = None
    enabled: bool = True

    @property
    def display_label(self) -> str:
        return self.label or short_id(self.spreadsheet_id)


class Organization(_Base):
    name: NonEmpty
    # None: unlimited
    case_limit: Positive | None = None
    # None: Options.default_recipient_limit
    recipient_limit: Positive | None = None
    sheets: list[Sheet] = msgspec.field(default_factory=list)


class ScheduledRun(_Base):
    name: SafeName
    cron: NonEmpty
    mode: Mode = Mode.NORMAL

    @property
    def task_name(self) -> str:
        return f"{SCHEDULE_PREFIX}{self.name}"


class Schedule(_Base):
    timezone: NonEmpty = "America/New_York"
    runs: list[ScheduledRun] = msgspec.field(default_factory=list)


class Options(_Base):
    default_recipient_limit: Positive = 10
    case_limit_grace: NonNegative = 10
    run_retention_days: Positive = 180
    lookup_concurrency: Positive = 2


class Config(_Base):
    organizations: list[Organization] = msgspec.field(default_factory=list)
    schedule: Schedule = msgspec.field(default_factory=Schedule)
    settings: Options = msgspec.field(default_factory=Options)

    def __post_init__(self) -> None:
        if dupes := _duplicates(c.name for c in self.organizations):
            # not named: they are customers
            raise ValueError(f"{len(dupes)} duplicate organization name(s)")
        if dupes := _duplicates(s.spreadsheet_id for _, s in self.sheets()):
            # keys are not named: they identify organizations' spreadsheets
            raise ValueError(f"{len(dupes)} duplicate spreadsheet ID(s)")
        if dupes := _duplicates(r.name for r in self.schedule.runs):
            raise ValueError(f"duplicate schedule names: {', '.join(dupes)}")
        for run in self.schedule.runs:
            try:
                schedule_config(run, self.schedule.timezone)
            except ValueError as exc:
                raise ValueError(f"schedule {run.name!r}: {exc}") from exc

    def sheets(self) -> Iterator[tuple[Organization, Sheet]]:
        for organization in self.organizations:
            for sheet in organization.sheets:
                yield organization, sheet

    def organization_of(self, spreadsheet_id: str) -> Organization | None:
        """Find the organization a sheet belongs to, enabled or not."""
        return next(
            (c for c, s in self.sheets() if s.spreadsheet_id == spreadsheet_id), None
        )

    def recipient_limit(self, organization: Organization) -> int:
        return organization.recipient_limit or self.settings.default_recipient_limit


def schedule_config(run: ScheduledRun, timezone: str) -> ScheduleConfig:
    """Build the queue schedule for a run; raise ValueError on a bad cron or timezone."""
    return ScheduleConfig(task_name=run.task_name, cron=run.cron, timezone=timezone)


def load_config(path: Path) -> Config:
    try:
        with path.open("rb") as f:
            raw = tomllib.load(f)
    except OSError as exc:
        raise ConfigError(f"cannot read config {path}: {exc.strerror}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"invalid TOML in {path}: {exc}") from exc
    return parse_config(raw, source=str(path))


def parse_config(raw: dict, *, source: str = "config") -> Config:
    try:
        return msgspec.convert(raw, Config)
    except (msgspec.ValidationError, ValueError) as exc:
        raise ConfigError(f"invalid config {source}: {exc}") from exc


def scheduled_sheets(config: Config) -> list[str]:
    """Return the spreadsheet_id of every enabled sheet."""
    return [s.spreadsheet_id for _, s in config.sheets() if s.enabled]


def _duplicates(values: Iterable[str]) -> list[str]:
    return sorted(v for v, c in Counter(values).items() if c > 1)
