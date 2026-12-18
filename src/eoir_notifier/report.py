"""Build the daily report email from diff results."""

from __future__ import annotations

import datetime as dt
import html
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, replace
from enum import Enum, auto
from typing import TYPE_CHECKING, Literal

import structlog
from acis_core.diff import ChangeKind

from eoir_notifier.eoir import LookupStatus
from eoir_notifier.format import (
    a_number,
    count,
    court_name,
    decision_phrase,
    human_date,
    human_time,
    in_days,
    judge_name,
    medium_phrase,
    past_when,
    relative,
    type_abbr,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from acis_core.case import Decision, Hearing
    from acis_core.diff import Change, DetailField

    from eoir_notifier.eoir import CaseResult
    from eoir_notifier.sheet import CaseRow

logger = structlog.get_logger()

UPCOMING_WINDOW_DAYS = 60
UPCOMING_COUNT = 10
UPCOMING_LABEL = f"Next {UPCOMING_WINDOW_DAYS} days"
CHANGES_CAP = 20
NOW_TRACKING_CAP = 10
DECIDED_CAP = 20
DEADLINES_CAP = 20
# Past this many, an outage is summarized as a count instead of a list of names.
RETRYING_LIST_MAX = 5

ACIS_URL = "https://acis.eoir.justice.gov/en/"

OTHER_CHANGE_KINDS = (
    ChangeKind.MOVED_LATER,
    ChangeKind.NEW_HEARING,
    ChangeKind.HEARING_REMOVED,
    ChangeKind.DETAILS_CHANGED,
)


##### Data model #####


type DeadlineKind = Literal["appeal", "brief"]

DEADLINE_PHRASES: dict[DeadlineKind, str] = {
    "appeal": "an appeal",
    "brief": "an appeal brief",
}

APPEAL_CAVEAT = (
    "Appeal dates are sourced from EOIR's portal. The judge's order or the "
    "case's circumstances may set a different date."
)


class RowStatus(Enum):
    NOW_TRACKING = auto()
    NOW_IN_EOIR = auto()
    LOOKUP_ERROR = auto()


@dataclass(frozen=True)
class ReportRow:
    row: CaseRow
    result: CaseResult
    change: Change | None

    @property
    def kind(self) -> ChangeKind | RowStatus | None:
        if not self.result.ok:
            return RowStatus.LOOKUP_ERROR
        if self.row.prior.is_baseline:
            if self.row.prior.lookup_status == LookupStatus.NOT_FOUND:
                return RowStatus.NOW_IN_EOIR
            return RowStatus.NOW_TRACKING
        return self.change.kind if self.change else None

    @property
    def changed(self) -> bool:
        return self.kind is not None

    @property
    def counts_as_change(self) -> bool:
        """Whether the row counts toward the run's change total."""
        status = self.result.status
        if status in (LookupStatus.NOT_FOUND, LookupStatus.UNAVAILABLE):
            return self.row.prior.lookup_status != status.value
        return self.changed

    @property
    def updated_today(self) -> bool:
        return self.changed and self.kind not in (
            RowStatus.NOW_TRACKING,
            RowStatus.NOW_IN_EOIR,
        )

    @property
    def name(self) -> str:
        return (
            self.row.name
            or self.result.case.name
            or f"A-Number {a_number(self.row.a_number_raw)}"
        )

    @property
    def hearing(self) -> Hearing | None:
        return self.result.case.hearing

    @property
    def date(self) -> dt.date | None:
        return self.hearing.date if self.hearing else None

    @property
    def time(self) -> dt.time | None:
        return self.hearing.time if self.hearing else None

    @property
    def judge(self) -> str | None:
        return self.hearing.judge if self.hearing else None

    @property
    def location(self) -> str | None:
        if not (self.hearing and self.hearing.location):
            return None
        return court_name(self.hearing.location)

    @property
    def hearing_type(self) -> str | None:
        return self.hearing.type if self.hearing else None

    @property
    def medium(self) -> str | None:
        return self.hearing.medium if self.hearing else None

    @property
    def decision(self) -> Decision | None:
        return self.result.case.decision

    @property
    def decided(self) -> bool:
        return self.kind is ChangeKind.CASE_DECIDED

    @property
    def transfer(self) -> Decision | None:
        """A new venue change or BIA transfer that came with a hearing change."""
        decision = self.decision
        if (
            isinstance(self.kind, ChangeKind)
            and not self.decided
            and decision is not None
            and decision.is_transfer
            and decision.date != self.row.prior.decision_date
        ):
            return decision
        return None

    @property
    def appeal_due_date(self) -> dt.date | None:
        appeal = self.result.case.appeal
        return appeal.due if self.result.ok and not appeal.filed else None

    @property
    def brief_due_date(self) -> dt.date | None:
        appeal = self.result.case.appeal
        return appeal.brief_due if self.result.ok and not appeal.brief_filed else None

    @property
    def deadlines(self) -> list[Deadline]:
        appeal_due, brief_due = self.appeal_due_date, self.brief_due_date
        prior = self.row.prior
        deadlines = []
        if appeal_due:
            deadlines.append(Deadline("appeal", appeal_due, self))
        if brief_due:
            deadlines.append(
                Deadline(
                    "brief",
                    brief_due,
                    self,
                    prior=prior.brief_due,
                    changed=not prior.is_baseline and brief_due != prior.brief_due,
                )
            )
        return deadlines

    @property
    def prior_date(self) -> dt.date | None:
        return self.row.prior.hearing_date

    @property
    def prior_time(self) -> dt.time | None:
        return self.row.prior.hearing_time

    @property
    def prior_type(self) -> str | None:
        return self.row.prior.hearing_type

    @property
    def prior_judge(self) -> str | None:
        return self.row.prior.judge

    @property
    def error(self) -> str:
        return str(self.result.status)

    @property
    def has_reportable_error(self) -> bool:
        """Whether a failed lookup is flagged in the emails."""
        status = self.result.status
        if status is LookupStatus.OK:
            return False
        is_new = self.row.prior.lookup_status != status.value
        if status is LookupStatus.UNAVAILABLE:
            # Can't be fixed, so it's only flagged the day it starts.
            return is_new
        if status is LookupStatus.NOT_FOUND:
            # Affirmative cases are expected to be missing until they're
            # referred to court. Anything else is flagged the day it starts.
            return not self.row.is_affirmative and is_new
        return True

    @property
    def delta(self) -> dict[DetailField, tuple[str, str]]:
        return self.change.details if self.change else {}

    @property
    def shows_prior(self) -> bool:
        if self.prior_date is None:
            return False
        return (self.prior_date, self.prior_time) != (self.date, self.time)

    @property
    def time_moved(self) -> bool:
        """The clock moved but the date held, so the time is the whole change."""
        return (
            self.time is not None
            and self.prior_date is not None
            and self.prior_date == self.date
            and self.prior_time != self.time
        )

    @property
    def sort_key(self) -> tuple[dt.date, dt.time]:
        return (self.date or dt.date.max, self.time or dt.time(0, 0))


@dataclass(frozen=True)
class Deadline:
    kind: DeadlineKind
    due: dt.date
    row: ReportRow
    prior: dt.date | None = None
    # set or moved since the last run
    changed: bool = False


@dataclass(frozen=True)
class Section[T](Sequence[T]):
    """Rows for one part of the email; only the first ``cap`` are rendered."""

    rows: list[T]
    cap: int

    def __getitem__(self, index):
        return self.rows[index]

    def __len__(self) -> int:
        return len(self.rows)

    @property
    def shown(self) -> list[T]:
        return self.rows[: self.cap]

    @property
    def n_hidden(self) -> int:
        return max(0, len(self.rows) - self.cap)


@dataclass(frozen=True)
class Report:
    title: str
    spreadsheet_url: str
    today: dt.date
    checked_at: str
    total_tracked: int
    moved_earlier: list[ReportRow]
    other_changes: list[ReportRow]
    decided: Section[ReportRow]
    deadlines: Section[Deadline]
    upcoming: Section[ReportRow]
    this_week: list[ReportRow]
    next_later: ReportRow | None
    now_tracking: Section[ReportRow]
    now_in_eoir: Section[ReportRow]
    errors: list[ReportRow]
    retrying: list[ReportRow]
    support_url: str | None = None

    @classmethod
    def build(
        cls,
        *,
        title: str,
        spreadsheet_url: str,
        rows: list[ReportRow],
        now: dt.datetime,
        support_url: str | None = None,
    ) -> Report:
        today = now.date()
        horizon = today + dt.timedelta(days=UPCOMING_WINDOW_DAYS)
        week = today + dt.timedelta(days=7)
        ahead = sorted(
            (r for r in rows if r.date and r.date >= today), key=lambda r: r.sort_key
        )
        later = [r for r in ahead if r.date and r.date > horizon]
        decided = Section([r for r in rows if r.decided], DECIDED_CAP)
        announced = {id(r) for r in announced_appeals(decided, today)}
        deadlines = sorted(
            (
                d
                for r in rows
                for d in r.deadlines
                if d.due >= today and not (d.kind == "appeal" and id(r) in announced)
            ),
            key=lambda deadline: deadline.due,
        )
        report = cls(
            title=title,
            spreadsheet_url=spreadsheet_url,
            support_url=support_url,
            today=today,
            checked_at=f"{human_time(now.time())} ET",
            total_tracked=len(rows),
            moved_earlier=[r for r in rows if r.kind == ChangeKind.MOVED_EARLIER],
            other_changes=[r for r in rows if r.kind in OTHER_CHANGE_KINDS],
            decided=decided,
            deadlines=Section(deadlines, DEADLINES_CAP),
            upcoming=Section(
                [r for r in ahead if r.date and r.date <= horizon], UPCOMING_COUNT
            ),
            this_week=[r for r in ahead if r.date and r.date <= week],
            next_later=later[0] if later else None,
            now_tracking=Section(
                [r for r in rows if r.kind == RowStatus.NOW_TRACKING], NOW_TRACKING_CAP
            ),
            now_in_eoir=Section(
                [r for r in rows if r.kind == RowStatus.NOW_IN_EOIR], NOW_TRACKING_CAP
            ),
            errors=[
                r
                for r in rows
                if r.has_reportable_error and not r.result.status.temporary
            ],
            retrying=[
                r for r in rows if r.has_reportable_error and r.result.status.temporary
            ],
        )
        for name, section in report.sections.items():
            if section.n_hidden:
                logger.info(
                    "report section truncated",
                    section=name,
                    shown=section.cap,
                    dropped=section.n_hidden,
                )
        return report

    @property
    def deadlines_this_week(self) -> list[Deadline]:
        return [d for d in self.deadlines if (d.due - self.today).days <= 7]

    @property
    def briefs_set(self) -> list[Deadline]:
        return [d for d in self.deadlines if d.changed]

    @property
    def has_news(self) -> bool:
        return bool(self.changes or self.decided or self.briefs_set)

    @property
    def changes(self) -> Section[ReportRow]:
        """Every hearing change in one list, biggest news first."""
        return Section([*self.moved_earlier, *self.other_changes], CHANGES_CAP)

    @property
    def sections(self) -> dict[str, Section]:
        return {
            "changes": self.changes,
            "decided": self.decided,
            "deadlines": self.deadlines,
            "upcoming": self.upcoming,
            "now_tracking": self.now_tracking,
            "now_in_eoir": self.now_in_eoir,
        }

    @property
    def listings(self) -> list[tuple[str, Section[ReportRow]]]:
        """Return the non-empty sections of newly tracked rows, labeled."""
        listings = [
            ("Now in EOIR", self.now_in_eoir),
            ("New cases in the spreadsheet", self.now_tracking),
        ]
        return [(label, section) for label, section in listings if section]

    def overflow_note(self, section: Section, style: Style) -> str:
        if not section.n_hidden:
            return ""
        return (
            f"+{section.n_hidden} more in the "
            f"{style.link('spreadsheet', self.spreadsheet_url)}."
        )

    @property
    def upcoming_empty_note(self) -> str:
        if self.next_later is None:
            return "No upcoming hearings scheduled."
        assert self.next_later.date is not None  # noqa: S101
        return (
            f"No hearings in the next {UPCOMING_WINDOW_DAYS} days. "
            f"Next up: {self.next_later.name}, "
            f"{human_date(self.next_later.date, self.today)}."
        )

    @property
    def clauses(self) -> list[str]:
        """What happened, most urgent first."""
        clauses = []
        if self.changes:
            clauses.append(f"{count(len(self.changes), 'case')} changed")
        if self.decided:
            clauses.append(f"{count(len(self.decided), 'case')} decided")
        if self.briefs_set:
            clauses.append(f"{count(len(self.briefs_set), 'brief deadline')} set")
        due = Counter(d.kind for d in self.deadlines_this_week)
        clauses += [
            f"{count(due[kind], kind)} due this week"
            for kind in DEADLINE_PHRASES
            if due[kind]
        ]
        if self.this_week:
            clauses.append(f"{count(len(self.this_week), 'hearing')} this week")
        return clauses

    @property
    def should_send(self) -> bool:
        return bool(
            self.has_news or self.now_tracking or self.now_in_eoir or self.errors
        )

    @property
    def subject(self) -> str:
        if not self.clauses:
            return self.headline
        return ", ".join(self.clauses)

    @property
    def headline(self) -> str:
        clauses = self.clauses
        if clauses:
            return clauses[0]
        return f"Case report for {human_date(self.today, self.today)}"

    @property
    def subhead(self) -> str:
        parts = self.clauses[1:]
        if not self.has_news:
            parts.insert(0, "No changes")
        checked = count(self.total_tracked, "case")
        if self.retrying:
            checked = f"{self.total_tracked - len(self.retrying)} of {checked}"
        parts.append(f"{checked} checked")
        return ", ".join(parts)

    @property
    def decided_caveat(self) -> str:
        # prevent the appeal date caveat from appearing twice
        if self.deadlines_caveat:
            return ""
        return APPEAL_CAVEAT if announced_appeals(self.decided, self.today) else ""

    @property
    def deadlines_caveat(self) -> str:
        shown = self.deadlines.shown
        return APPEAL_CAVEAT if any(d.kind == "appeal" for d in shown) else ""

    @property
    def retrying_note(self) -> str:
        n = len(self.retrying)
        if not n:
            return ""
        retry = "They'll be tried again tomorrow."
        if n > RETRYING_LIST_MAX:
            return (
                f"ACIS was unavailable for {n} of "
                f"{count(self.total_tracked, 'case')}. {retry}"
            )
        # semicolons: names are often "Last, First"
        who = "; ".join(_retry_label(r) for r in self.retrying)
        these = "This case" if n == 1 else "These cases"
        return (
            f"{these} couldn't be checked today because ACIS was "
            f"unavailable: {who}. {retry}"
        )

    @property
    def preheader(self) -> str:
        return f"{self.title} - {self.subhead} at {self.checked_at}"


##### Sentence composers #####


def _identity(text: str) -> str:
    return text


def _bare_link(text: str, _url: str) -> str:
    return text


@dataclass(frozen=True)
class Style:
    """Inline emphasis hooks; the defaults are the text renderer's answer."""

    escape: Callable[[str], str] = _identity
    strong: Callable[[str], str] = _identity
    faint: Callable[[str], str] = _identity
    link: Callable[[str, str], str] = _bare_link


PLAIN = Style()


def _moved_days(report_row: ReportRow) -> int:
    prior, current = report_row.prior_date, report_row.date
    if prior and current:
        return abs((current - prior).days)
    return 0


def _when(report_row: ReportRow, today: dt.date, style: Style) -> str:
    e = style.escape
    assert report_row.date is not None  # noqa: S101
    when = e(human_date(report_row.date, today))
    if report_row.time is not None:
        time = e(human_time(report_row.time))
        when += f" at {style.strong(time) if report_row.time_moved else time}"
    return when


def _move_direction(report_row: ReportRow) -> str:
    return "earlier" if report_row.kind == ChangeKind.MOVED_EARLIER else "later"


def _decision_sentence(decision: Decision, today: dt.date, style: Style) -> str:
    what = style.strong(style.escape(decision_phrase(decision.outcome)))
    when = style.escape(human_date(decision.date, today))
    return f"{what} on {when}."


def prose_lead(report_row: ReportRow, today: dt.date, style: Style = PLAIN) -> str:
    """Say what changed or was decided, with the respondent as the subject."""
    name = style.escape(report_row.name)
    if report_row.decided:
        assert report_row.decision is not None  # noqa: S101
        return f"{name}: {_decision_sentence(report_row.decision, today, style)}"
    if report_row.date is None:
        return f"{name}: No hearing currently scheduled."
    when = _when(report_row, today, style)
    abbr = type_abbr(report_row.hearing_type)
    if report_row.kind in (ChangeKind.MOVED_EARLIER, ChangeKind.MOVED_LATER):
        # the size of the move is the whole point, so it leads and it's emphasized
        if days := _moved_days(report_row):
            delta = style.strong(f"{count(days, 'day')} {_move_direction(report_row)}")
            return f"{name} had their {abbr} moved {delta}, to {when}."
        # same-day move: there's no day count to report, just the new time
        return f"{name}'s {abbr} is now on {when}."
    if report_row.kind == ChangeKind.NEW_HEARING:
        return f"{name} has {_article(abbr)} {abbr} scheduled for {when}."
    return f"{name}'s {abbr} is on {when}."


def prose_transfer(report_row: ReportRow, today: dt.date, style: Style = PLAIN) -> str:
    """The transfer behind a hearing change, which the row would otherwise hide."""
    transfer = report_row.transfer
    return _decision_sentence(transfer, today, style) if transfer else ""


def _held_sentence(
    report_row: ReportRow,
    today: dt.date,
    style: Style,
    *,
    with_judge: bool = False,
) -> str:
    assert report_row.prior_date is not None  # noqa: S101
    e = style.escape
    abbr = type_abbr(report_row.prior_type)
    sentence = f"{abbr} was {e(past_when(report_row.prior_date, today))}"
    if with_judge and report_row.prior_judge:
        sentence += f" with Judge {e(judge_name(report_row.prior_judge))}"
    return f"{sentence}."


def prose_history(report_row: ReportRow, today: dt.date, style: Style = PLAIN) -> str:
    e = style.escape
    kind = report_row.kind
    if kind == ChangeKind.CASE_DECIDED:
        if report_row.prior_date and report_row.prior_date <= today:
            return _held_sentence(report_row, today, style)
        if report_row.prior_date:
            was = e(human_date(report_row.prior_date, today))
            return f"The hearing on {was} is off the calendar."
        return ""
    if kind == ChangeKind.NEW_HEARING:
        return "No hearing was previously on file."
    if kind == ChangeKind.HEARING_REMOVED and report_row.prior_date:
        if report_row.prior_date <= today:
            return _held_sentence(report_row, today, style, with_judge=True)
        was = e(human_date(report_row.prior_date, today))
        if report_row.prior_time:
            was += f" at {e(human_time(report_row.prior_time))}"
        return f"Was {was}."
    if (
        kind in (ChangeKind.MOVED_EARLIER, ChangeKind.MOVED_LATER)
        and report_row.shows_prior
        and report_row.prior_date
    ):
        # the lead already named the direction and size, so this only says "from
        # what" — a same-day move is a time change, and naming the date twice
        # there reads as a bug
        if report_row.prior_date == report_row.date:
            return f"Was {e(human_time(report_row.prior_time))}."
        return f"Was {e(human_date(report_row.prior_date, today))}."
    sentences = []
    if "type" in report_row.delta:
        # the lead already names the new type
        abbr = type_abbr(report_row.delta["type"][0])
        sentences.append(f"Was {_article(abbr)} {abbr}.")
    if "medium" in report_row.delta:
        old, new = report_row.delta["medium"]
        sentences.append(f"Now {e(medium_phrase(new))} (was {e(medium_phrase(old))}).")
    return " ".join(sentences)


def prose_place(report_row: ReportRow, style: Style = PLAIN) -> str:
    e = style.escape
    delta = report_row.delta
    if report_row.decided:
        return ""
    parts = []
    # In person is the norm and saying so every time is noise; video changes
    # whether anyone travels. When it *changed*, the history sentence said so.
    if report_row.medium == "internet" and "medium" not in delta:
        parts.append(
            f"By video at {e(report_row.location)}"
            if report_row.location
            else "By video"
        )
    elif report_row.location:
        parts.append(e(report_row.location))
    if report_row.judge or "judge" in delta:
        parts.append(f"with Judge {_judge_value(report_row, style)}")
    return " ".join(parts) + "." if parts else ""


def _judge_value(report_row: ReportRow, style: Style) -> str:
    """A judge-only change has no history sentence, so this is the whole signal."""
    delta = report_row.delta.get("judge")
    if delta:
        old, new = delta
        return (
            f"{style.strong(style.escape(judge_name(new)))} "
            f"{style.faint(f'(was {style.escape(judge_name(old))})')}"
        )
    return style.escape(judge_name(report_row.judge))


def prose_appeal(report_row: ReportRow, today: dt.date, style: Style = PLAIN) -> str:
    due = report_row.appeal_due_date
    if not (report_row.decided and due and due >= today):
        return ""
    return f"Appeal due {style.escape(f'{due:%A}, {human_date(due, today)}')}."


def announced_appeals(decided: Section[ReportRow], today: dt.date) -> list[ReportRow]:
    """Return the shown decided cases that state their appeal deadline."""
    return [r for r in decided.shown if prose_appeal(r, today)]


def deadline_line(
    deadline: Deadline, today: dt.date, style: Style = PLAIN
) -> tuple[str, str, str]:
    """Return the due date, the predicate, and the context sentence."""
    report_row = deadline.row
    context = ""
    if deadline.changed and deadline.prior:
        context = f"Was {style.escape(human_date(deadline.prior, today))}."
    elif deadline.kind == "appeal" and report_row.decision:
        context = _decision_sentence(
            report_row.decision, today, replace(style, strong=_identity)
        )
    return (
        style.escape(human_date(deadline.due, today)),
        f"has {DEADLINE_PHRASES[deadline.kind]} due {in_days(deadline.due, today)}.",
        context,
    )


def identity(report_row: ReportRow) -> str:
    """The pair you paste into ACIS, in the order the form asks for them."""
    return f"{a_number(report_row.row.a_number_raw)} ({report_row.row.nationality})"


def _retry_label(report_row: ReportRow) -> str:
    number = a_number(report_row.row.a_number_raw)
    nationality = report_row.row.nationality
    if not report_row.row.name:
        return f"A-Number {number} ({nationality})"
    return f"{report_row.row.name} ({number}, {nationality})"


def _article(abbr: str) -> str:
    return "a" if abbr == "Hearing" else "an"


def listing_line(
    report_row: ReportRow, today: dt.date, style: Style = PLAIN
) -> tuple[str, str]:
    e = style.escape
    if report_row.date is None:
        return "", "has no hearing currently scheduled"
    abbr = type_abbr(report_row.hearing_type)
    clause = f"has {_article(abbr)} {abbr} {relative(report_row.date, today)}"
    if report_row.time is not None:
        clause += f", {e(human_time(report_row.time))}"
    if report_row.medium == "internet":
        clause += " by video"
    parts = [clause]
    if report_row.location:
        parts.append(f"at {e(report_row.location)}")
    if report_row.judge:
        parts.append(f"with Judge {e(judge_name(report_row.judge))}.")
    return e(human_date(report_row.date, today)), " ".join(parts)


##### HTML #####

SANS = (
    "-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, "
    "Helvetica, Arial, sans-serif"
)
# one body size everywhere: the details are as readable as the headline sentence
BODY = f"400 15px/1.5 {SANS}"
INK = "#111111"
MUTED = "#6a6a6a"
HAIR = "#e2e2e2"
RULE = "#111111"
LINK = "#0b57d0"
PAPER = "#ffffff"

DOC_HEAD = """<!doctype html>
<html lang="en" style="margin:0;padding:0;">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<meta name="supported-color-schemes" content="light dark">
<meta http-equiv="x-ua-compatible" content="ie=edge">
<title>__TITLE__</title>
<!--[if mso]>
<style>* { font-family: Arial, sans-serif !important; }</style>
<xml><o:OfficeDocumentSettings><o:PixelsPerInch>96</o:PixelsPerInch></o:OfficeDocumentSettings></xml>
<![endif]-->
<style>
  body { margin:0; padding:0; -webkit-text-size-adjust:100%; }
  table { border-collapse:collapse; }
  a { color:inherit; }
  @media (max-width:480px) {
    .pad { padding-left:18px !important; padding-right:18px !important; }
  }
</style>
</head>
"""

HTML_STYLE = Style(
    escape=html.escape,
    strong=lambda text: f"<strong>{text}</strong>",
    faint=lambda text: f'<span style="color:{MUTED};">{text}</span>',
    link=lambda text, url: (
        f'<a href="{html.escape(url)}" '
        f'style="color:{LINK};text-decoration:underline;">{text}</a>'
    ),
)


def _e(value: str | None) -> str:
    return html.escape(value or "")


def render_html(report: Report) -> str:
    parts = [_masthead(report)]
    if report.changes:
        # no section label: the headline already counts what's in here, and
        # repeating it two lines below flattens the hierarchy
        parts += [_case_block(r, report.today) for r in report.changes.shown]
        parts.append(_overflow(report.overflow_note(report.changes, HTML_STYLE)))
    if report.decided:
        parts.append(_section("Decided"))
        parts += [_case_block(r, report.today) for r in report.decided.shown]
        parts.append(_overflow(_e(report.decided_caveat)))
        parts.append(_overflow(report.overflow_note(report.decided, HTML_STYLE)))
    if report.deadlines:
        parts.append(_section("Appeal deadlines"))
        parts.append(_deadlines(report.deadlines.shown, report.today))
        parts.append(_overflow(_e(report.deadlines_caveat)))
        parts.append(_overflow(report.overflow_note(report.deadlines, HTML_STYLE)))
    parts.append(_section(UPCOMING_LABEL))
    parts.append(_upcoming(report))
    parts.append(_overflow(report.overflow_note(report.upcoming, HTML_STYLE)))
    for label, section in report.listings:
        parts.append(_section(label))
        parts.append(_listing(section.shown, report.today))
        parts.append(_overflow(report.overflow_note(section, HTML_STYLE)))
    if report.errors:
        parts.append(_section("Needs attention"))
        parts.append(_compact(report.errors))
    if report.retrying:
        parts.append(_overflow(_e(report.retrying_note), top=38))
    parts.append(_footer(report))
    return _shell(report, "".join(parts))


def _shell(report: Report, inner: str) -> str:
    return (
        DOC_HEAD.replace("__TITLE__", _e(report.subject))
        + f"""<body style="margin:0;padding:0;background:{PAPER};">
<div style="display:none;font-size:1px;color:{PAPER};line-height:1px;max-height:0;max-width:0;opacity:0;overflow:hidden;">{_e(report.preheader)}</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:{PAPER};">
  <tr><td align="center" style="padding:24px 10px 40px;">
<table role="presentation" width="640" cellpadding="0" cellspacing="0" border="0" style="width:100%;max-width:640px;background:{PAPER};">
{inner}
</table>
  </td></tr>
</table>
</body>
</html>
"""
    )


def _masthead(report: Report) -> str:
    return f"""
<tr><td class="pad" style="padding:34px 28px 0;">
  <div style="font:15px/1.5 {SANS};">
    <a href="{_e(report.spreadsheet_url)}" style="color:{MUTED};text-decoration:underline;">{_e(report.title)}</a>
  </div>
  <h1 style="margin:8px 0 0;font:700 26px/1.25 {SANS};letter-spacing:-.015em;color:{INK};">{_e(report.headline)}</h1>
  <div style="font:15px/1.7 {SANS};color:{MUTED};margin-top:5px;">{_e(report.subhead)}</div>
</td></tr>"""


def _section(label: str) -> str:
    return f"""
<tr><td class="pad" style="padding:38px 28px 0;">
  <div style="border-top:2px solid {RULE};padding-top:12px;font:700 15px/1.5 {SANS};color:{INK};">{_e(label)}</div>
</td></tr>"""


def _overflow(note: str, *, top: int = 16) -> str:
    if not note:
        return ""
    return f"""
<tr><td class="pad" style="padding:{top}px 28px 0;font:15px/1.6 {SANS};color:{MUTED};">
  {note}
</td></tr>"""


def _note(report_row: ReportRow) -> str:
    if not report_row.row.notes:
        return ""
    return (
        f'<div style="font:{BODY};color:{INK};padding:0 0 0 11px;'
        f'border-left:2px solid {HAIR};margin:8px 0;">'
        f"{_e(report_row.row.notes)}</div>"
    )


def _case_block(report_row: ReportRow, today: dt.date) -> str:
    lines = [
        (
            f'<div style="font:{BODY};color:{INK};">'
            f"{prose_lead(report_row, today, HTML_STYLE)}</div>"
        )
    ]
    transfer = prose_transfer(report_row, today, HTML_STYLE)
    if transfer:
        lines.append(f'<div style="font:{BODY};color:{INK};">{transfer}</div>')
    history = prose_history(report_row, today, HTML_STYLE)
    if history:
        lines.append(f'<div style="font:{BODY};color:{MUTED};">{history}</div>')
    appeal = prose_appeal(report_row, today, HTML_STYLE)
    if appeal:
        lines.append(f'<div style="font:{BODY};color:{INK};">{appeal}</div>')
    place = prose_place(report_row, HTML_STYLE)
    if place:
        lines.append(f'<div style="font:{BODY};color:{INK};">{place}</div>')
    lines.append(_note(report_row))
    lines.append(
        f'<div style="font:{BODY};color:{MUTED};padding-top:3px;">'
        f"{_e(identity(report_row))}</div>"
    )
    # no rule between blocks: the name is the largest thing in each one, so
    # whitespace already groups them
    return f"""
<tr><td class="pad" style="padding:26px 28px 0;">
  {"".join(lines)}
</td></tr>"""


def _compact(rows: list[ReportRow]) -> str:
    """Two columns: who (with the A-Number to paste into ACIS) and what."""
    cells = []
    for report_row in rows:
        note = ""
        if report_row.row.notes:
            note = (
                f'<div style="font:{BODY};color:{MUTED};">'
                f"{_e(report_row.row.notes)}</div>"
            )
        cells.append(
            f"<tr>"
            f'<td width="180" style="width:180px;font:700 15px/1.5 {SANS};'
            f'color:{INK};padding:7px 16px 7px 0;vertical-align:top;">'
            f"{_e(report_row.name)}"
            f'<div style="font:{BODY};color:{MUTED};">'
            f"{_e(identity(report_row))}</div></td>"
            f'<td style="font:{BODY};color:{INK};padding:7px 0;'
            f'vertical-align:top;">'
            f"{_e(report_row.error)}{note}</td>"
            f"</tr>"
        )
    return _table(cells)


def _deadlines(deadlines: list[Deadline], today: dt.date) -> str:
    """Date over a sentence, then the context."""
    cells = []
    for deadline in deadlines:
        date, predicate, context = deadline_line(deadline, today, HTML_STYLE)
        blocks = [
            f'<div style="font:{BODY};color:{MUTED};">{date}</div>',
            (
                f'<div style="font:{BODY};color:{INK};">'
                f"{_e(deadline.row.name)} {predicate}</div>"
            ),
        ]
        if context:
            blocks.append(f'<div style="font:{BODY};color:{MUTED};">{context}</div>')
        cells.append(f'<tr><td style="padding:0 0 16px;">{"".join(blocks)}</td></tr>')
    return _table(cells)


def _table(cells: list[str]) -> str:
    return f"""
<tr><td class="pad" style="padding:14px 28px 0;">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">{"".join(cells)}</table>
</td></tr>"""


def _listing(
    rows: list[ReportRow],
    today: dt.date,
    *,
    legend: str = "",
    identify: bool = True,
) -> str:
    """Date over a sentence, one entry per row."""
    cells = []
    for report_row in rows:
        date, predicate = listing_line(report_row, today, HTML_STYLE)
        name = _e(report_row.name)
        if report_row.updated_today:
            name = f"<strong>{name}</strong>"
        blocks = []
        if date:
            blocks.append(f'<div style="font:{BODY};color:{MUTED};">{date}</div>')
        blocks.append(f'<div style="font:{BODY};color:{INK};">{name} {predicate}</div>')
        blocks.append(_note(report_row))
        if identify:
            blocks.append(
                f'<div style="font:{BODY};color:{MUTED};">'
                f"{_e(identity(report_row))}</div>"
            )
        body = "".join(blocks)
        # no rule between entries: the date line already opens each one
        cells.append(f'<tr><td style="padding:0 0 16px;">{body}</td></tr>')
    return f"""
<tr><td class="pad" style="padding:14px 28px 0;">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">{"".join(cells)}</table>
  {legend}
</td></tr>"""


def _upcoming(report: Report) -> str:
    if not report.upcoming:
        return f"""
<tr><td class="pad" style="padding:16px 28px 0;font:16px/1.6 {SANS};color:{MUTED};">{_e(report.upcoming_empty_note)}</td></tr>"""
    legend = (
        f'<div style="font:{BODY};color:{MUTED};padding-top:6px;">Bold = changed today.</div>'
        if any(r.updated_today for r in report.upcoming.shown)
        else ""
    )
    return _listing(report.upcoming.shown, report.today, legend=legend, identify=False)


def _footer(report: Report) -> str:
    support = (
        f"""
    <div style="font:13px/1.7 {SANS};color:{MUTED};margin-top:8px;">
      <a href="{_e(report.support_url)}" style="color:{MUTED};text-decoration:underline;">Support the developer</a>
    </div>"""
        if report.support_url
        else ""
    )
    return f"""
<tr><td class="pad" style="padding:38px 28px 36px;">
  <div style="border-top:2px solid {RULE};padding-top:14px;">
    <div style="font:15px/1.7 {SANS};color:{INK};">
      <a href="{_e(report.spreadsheet_url)}" style="color:{LINK};text-decoration:underline;">Open spreadsheet</a>
    </div>
    <div style="font:13px/1.7 {SANS};color:{MUTED};margin-top:8px;">
      Source: <a href="{ACIS_URL}" style="color:{MUTED};text-decoration:underline;">EOIR Automated Case Information</a>
    </div>
    <div style="font:13px/1.7 {SANS};color:{MUTED};margin-top:8px;">
      To unsubscribe, open the &ldquo;Notifications&rdquo; tab in the
      <a href="{_e(report.spreadsheet_url)}" style="color:{MUTED};text-decoration:underline;">spreadsheet</a>
      and remove your email from the list.
    </div>{support}
  </div>
</td></tr>"""


##### Plain text #####


def render_text(report: Report) -> str:
    lines = [
        report.title,
        report.headline,
        report.subhead,
    ]
    if report.changes:
        lines += _text_section("Changes")
        for report_row in report.changes.shown:
            lines += _text_case(report_row, report.today)
        lines += _text_overflow(report, report.changes)
    if report.decided:
        lines += _text_section("Decided")
        for report_row in report.decided.shown:
            lines += _text_case(report_row, report.today)
        lines += _text_note(report.decided_caveat)
        lines += _text_overflow(report, report.decided)
    if report.deadlines:
        lines += _text_section("Appeal deadlines")
        for deadline in report.deadlines.shown:
            date, predicate, context = deadline_line(deadline, report.today)
            lines += ["", date, f"{deadline.row.name} {predicate}"]
            if context:
                lines.append(context)
        lines += _text_note(report.deadlines_caveat)
        lines += _text_overflow(report, report.deadlines)
    lines += _text_section(UPCOMING_LABEL)
    lines += _text_upcoming(report)
    lines += _text_overflow(report, report.upcoming)
    for label, section in report.listings:
        lines += _text_section(label)
        lines += _text_listing(section.shown, report.today)
        lines += _text_overflow(report, section)
    if report.errors:
        lines += _text_section("Needs attention")
        lines += _text_compact(report.errors)
    if report.retrying:
        lines += ["", "", report.retrying_note]
    lines += [
        "",
        "-" * 60,
        f"Open spreadsheet: {report.spreadsheet_url}",
        f"Source: EOIR Automated Case Information, {ACIS_URL}",
        "",
        (
            'To unsubscribe, open the "Notifications" tab in the spreadsheet '
            f"({report.spreadsheet_url}) and remove your email from the list."
        ),
    ]
    if report.support_url:
        lines += [
            "",
            f"Support the developer: {report.support_url}",
        ]
    return "\n".join(lines) + "\n"


def _text_overflow(report: Report, section: Section) -> list[str]:
    return _text_note(report.overflow_note(section, PLAIN))


def _text_note(note: str) -> list[str]:
    return ["", note] if note else []


def _text_section(label: str) -> list[str]:
    heading = label.upper()
    return ["", "", heading, "-" * len(heading)]


def _text_case(report_row: ReportRow, today: dt.date) -> list[str]:
    lines = ["", prose_lead(report_row, today)]
    transfer = prose_transfer(report_row, today)
    if transfer:
        lines.append(transfer)
    history = prose_history(report_row, today)
    if history:
        lines.append(history)
    appeal = prose_appeal(report_row, today)
    if appeal:
        lines.append(appeal)
    place = prose_place(report_row)
    if place:
        lines.append(place)
    if report_row.row.notes:
        lines.append(f"Note: {report_row.row.notes}")
    lines.append(identity(report_row))
    return lines


def _text_compact(rows: list[ReportRow]) -> list[str]:
    lines = [""]
    for report_row in rows:
        lines.append(f"{report_row.name}, {identity(report_row)} - {report_row.error}")
        if report_row.row.notes:
            lines.append(f"  Note: {report_row.row.notes}")
    return lines


def _text_listing(
    rows: list[ReportRow], today: dt.date, *, identify: bool = True
) -> list[str]:
    lines = []
    for report_row in rows:
        date, predicate = listing_line(report_row, today)
        lines.append("")
        if date:
            marker = "* " if report_row.updated_today else ""
            lines.append(f"{marker}{date}")
        lines.append(f"{report_row.name} {predicate}")
        if report_row.row.notes:
            lines.append(f"Note: {report_row.row.notes}")
        if identify:
            lines.append(identity(report_row))
    return lines


def _text_upcoming(report: Report) -> list[str]:
    if not report.upcoming:
        return ["", report.upcoming_empty_note]
    lines = _text_listing(report.upcoming.shown, report.today, identify=False)
    if any(r.updated_today for r in report.upcoming.shown):
        lines += ["", "* = changed today."]
    return lines
