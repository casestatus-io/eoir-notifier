"""Value formatters."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import datetime as dt

    from acis_core.case import DecisionOutcome, HearingMedium, HearingType

MEDIUM_PHRASES = {"in_person": "in person", "internet": "by video"}
TYPE_ABBR = {"master": "MCH", "individual": "IH"}

MEDIUM_LABELS: dict[HearingMedium, str] = {
    "in_person": "In person",
    "internet": "Video",
}
TYPE_LABELS: dict[HearingType, str] = {"master": "Master", "individual": "Individual"}

DECISION_LABELS: dict[str, str] = {
    "removal_ordered": "Removal",
    "deportation_ordered": "Deportation ordered",
    "excluded": "Exclusion ordered",
    "voluntary_departure_granted": "Voluntary departure granted",
    "removal_cancelled": "Removal cancelled",
    "deportation_suspended": "Deportation suspended",
    "relief_granted": "Application granted",
    "ina_withholding_granted": "INA withholding granted",
    "cat_withholding_granted": "CAT withholding granted",
    "cat_deferral_granted": "CAT deferral granted",
    "application_denied": "Application denied",
    "adjustment_denied": "Adjustment of status denied",
    "withholding_denied": "Withholding of removal denied",
    "application_withdrawn": "Application withdrawn",
    "case_dismissed": "Case dismissed",
    "dismissal_ordered": "Dismissal ordered",
    "terminated": "Proceedings terminated",
    "proceedings_closed": "Proceedings closed",
    "admin_closed": "Administratively closed",
    "failure_to_prosecute": "Closed - failure to prosecute",
    "venue_changed": "Venue changed",
    "transferred_to_bia": "Transferred to the BIA",
    "affirmed": "Decision affirmed",
    "admitted": "Admittance granted",
    "sustained": "Status sustained",
    "vacated": "Decision vacated",
    "status_rescinded": "Status rescinded",
    "tps_granted": "Temporary protected status granted",
    "decision_issued": "Decision issued",
    "bond_contact_court": "Bond - contact the court",
}

DECISION_PHRASES: dict[str, str] = {
    "removal_ordered": "Ordered removal",
    "deportation_ordered": "Ordered deportation",
    "excluded": "Ordered exclusion",
    "voluntary_departure_granted": "Granted voluntary departure",
    "removal_cancelled": "Cancelled removal",
    "deportation_suspended": "Suspended deportation",
    "relief_granted": "Granted an application",
    "ina_withholding_granted": "Granted INA withholding",
    "cat_withholding_granted": "Granted CAT withholding",
    "cat_deferral_granted": "Granted CAT deferral",
    "application_denied": "Denied an application",
    "adjustment_denied": "Denied adjustment of status",
    "withholding_denied": "Denied withholding of removal",
    "application_withdrawn": "Allowed an application to be withdrawn",
    "case_dismissed": "Dismissed the case",
    "dismissal_ordered": "Ordered dismissal",
    "terminated": "Terminated proceedings",
    "proceedings_closed": "Closed proceedings",
    "admin_closed": "Administratively closed the case",
    "failure_to_prosecute": "Closed the case for failure to prosecute",
    "venue_changed": "Changed venue",
    "transferred_to_bia": "Transferred the case to the BIA",
    "affirmed": "Affirmed the decision",
    "admitted": "Granted admittance",
    "sustained": "Sustained the status",
    "vacated": "Vacated the decision",
    "status_rescinded": "Rescinded the status",
    "tps_granted": "Granted temporary protected status",
    "decision_issued": "Issued a decision",
    "bond_contact_court": "Issued a bond decision",
}

COURT_PATTERNS = (
    (r"26 federal (?:plz|plaza)", "26 Federal Plaza"),
    (r"290 broadway", "290 Broadway"),
    (r"201 varick (?:st|street)", "201 Varick Street"),
    (r"970 broad (?:st|street)", "970 Broad Street, Newark"),
)
COURTS = tuple(
    (re.compile(rf"\b{pattern}\b"), name) for pattern, name in COURT_PATTERNS
)


def human_date(date: dt.date, today: dt.date) -> str:
    if date.year == today.year:
        return f"{date.strftime('%B')} {date.day}"
    return f"{date.strftime('%B')} {date.day}, {date.year}"


def human_time(time: dt.time | None) -> str:
    if time is None:
        return ""
    hour = time.hour % 12 or 12
    meridiem = "AM" if time.hour < 12 else "PM"
    if time.minute == 0:
        return f"{hour} {meridiem}"
    return f"{hour}:{time.minute:02d} {meridiem}"


def relative(date: dt.date, today: dt.date) -> str:
    days = (date - today).days
    if days < 0:
        return "passed - no update yet"
    if days == 0:
        return "today"
    if days == 1:
        return "tomorrow"
    if days <= 21:
        return f"in {days} days"
    if days < 60:
        return f"in {round(days / 7)} weeks"
    months = round(days / 30.44)
    if months < 18:
        return f"in {months} months"
    return f"in {round(days / 365.25)} years"


def in_days(date: dt.date, today: dt.date) -> str:
    """Like ``relative``, but never rounds to weeks: for deadlines."""
    days = (date - today).days
    if days == 0:
        return "today"
    if days == 1:
        return "tomorrow"
    return f"in {days} days"


def past_when(date: dt.date, today: dt.date) -> str:
    """A mid-sentence phrase for a date at or before today, preposition included."""
    days = (today - date).days
    if days == 0:
        return "today"
    if days == 1:
        return "yesterday"
    if days <= 6:
        return f"last {date.strftime('%A')}"
    return f"on {human_date(date, today)}"


def type_abbr(value: str | None) -> str:
    return TYPE_ABBR.get(value or "", "Hearing")


def medium_phrase(value: str | None) -> str:
    return MEDIUM_PHRASES.get(value or "", "")


def type_label(value: str | None) -> str:
    return TYPE_LABELS.get(value or "", "")


def medium_label(value: str | None) -> str:
    return MEDIUM_LABELS.get(value or "", "")


def decision_label(value: DecisionOutcome | None) -> str:
    return DECISION_LABELS.get(value or "", "")


def decision_phrase(value: DecisionOutcome | None) -> str:
    return DECISION_PHRASES.get(value or "", "Issued a decision")


def court_name(value: str | None) -> str:
    if not value:
        return ""
    normalized = re.sub(r"[^a-z0-9]+", " ", value.lower())
    for pattern, name in COURTS:
        if pattern.search(normalized):
            return name
    return value


def judge_name(value: str | None) -> str:
    if not value:
        return ""
    surname, _, _ = value.partition(",")
    surname = surname.strip()
    # Last name only
    if surname != value.strip():
        return surname
    return value.split()[-1] if value.split() else ""


def a_number(raw: str) -> str:
    return raw.replace("-", "")


def count(number: int, noun: str) -> str:
    return f"{number} {noun}" + ("" if number == 1 else "s")
