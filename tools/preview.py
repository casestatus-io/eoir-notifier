"""Render the report email against fake data and open it in a browser.

Writes an inbox list and, per scenario, the email inside a message view
with desktop and phone widths.

uv run python tools/preview.py [scenario] [--no-open]
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import os
import webbrowser
from pathlib import Path

from acis_core.case import Appeal, Case, Decision, Hearing
from acis_core.diff import Change, ChangeKind

from eoir_notifier.diff import PriorState, cell_date
from eoir_notifier.eoir import CaseResult, LookupStatus
from eoir_notifier.report import Report, ReportRow, RowStatus, render_html
from eoir_notifier.sheet import CaseRow

OUT = Path(__file__).resolve().parent.parent / ".scratch" / "preview"

# Frozen so two runs are diffable while you tweak the renderer.
NOW = dt.datetime(2026, 5, 23, 6, 4, tzinfo=dt.UTC)

TITLE = "EOIR Notifier"
SPREADSHEET_URL = "https://docs.google.com/spreadsheets/d/1FaKeSpReAdSh3etK3y/edit"
SUPPORT_URL = "https://example.com/support"
# What a mail client shows around the message.
SENDER_NAME = "EOIR Notifier"
SENDER_ADDRESS = "notifier@example.com"
RECIPIENT = "you@example.com"


def make_report_row(
    kind: ChangeKind | RowStatus | None = None,
    *,
    name="Jane Doe",
    a_number="A999-999-999",
    nationality="Venezuela",
    notes="",
    date="2026-06-02",
    time="08:30",
    judge="Roe, Alex",
    location="26 Federal Plz, New York, NY",
    hearing_type="individual",
    medium="in_person",
    status=None,
    prior_status="",
    prior_last_checked=None,
    prior_date="",
    prior_time="",
    prior_type="",
    prior_judge="",
    prior_decision_date="",
    decision_outcome=None,
    decision_date="2026-05-19",
    appeal_due="",
    appeal_filed=False,
    brief_due="",
    brief_filed="",
    prior_brief_due="",
    details=None,
) -> ReportRow:
    """The one fake-``ReportRow`` factory; tests/test_report.py imports it too."""
    if status is None:
        failed = kind is RowStatus.LOOKUP_ERROR
        status = LookupStatus.ERROR if failed else LookupStatus.OK
    if prior_last_checked is None:
        new = kind is RowStatus.NOW_TRACKING
        prior_last_checked = "" if new else "2026-05-22 06:00"
    if kind is RowStatus.NOW_IN_EOIR and not prior_status:
        prior_status = LookupStatus.NOT_FOUND.value
    hearing = (
        Hearing(
            date=dt.date.fromisoformat(date),
            time=dt.time.fromisoformat(time) if time else None,
            type=hearing_type,
            medium=medium,
            judge=judge,
            location=location,
        )
        if date and status == LookupStatus.OK
        else None
    )
    decision = (
        Decision(date=dt.date.fromisoformat(decision_date), outcome=decision_outcome)
        if decision_outcome or kind == ChangeKind.CASE_DECIDED
        else None
    )
    return ReportRow(
        row=CaseRow(
            row_number=2,
            a_number_raw=a_number,
            nationality=nationality,
            name=name,
            notes=notes,
            prior=PriorState.from_cells(
                date=prior_date,
                time=prior_time,
                hearing_type=prior_type,
                judge=prior_judge,
                decision_date=prior_decision_date,
                brief_due=prior_brief_due,
                last_checked=prior_last_checked,
                lookup_status=prior_status,
            ),
        ),
        result=CaseResult(
            status=status,
            case=Case(
                name=name.upper(),
                hearing=hearing,
                decision=decision,
                appeal=Appeal(
                    filed=appeal_filed,
                    due=cell_date(appeal_due),
                    brief_due=cell_date(brief_due),
                    brief_filed=cell_date(brief_filed),
                ),
            ),
        ),
        change=Change(kind=kind, details=details or {})
        if isinstance(kind, ChangeKind)
        else None,
    )


_row = make_report_row  # short alias for the scenario tables below


##### Scenarios #####


def busy() -> list[ReportRow]:
    """Every bucket populated — the render to review when changing anything."""
    return [
        # --- moved earlier ---
        _row(
            ChangeKind.MOVED_EARLIER,
            name="Maria Gonzalez",
            a_number="999000001",
            date="2026-06-02",
            time="08:30",
            prior_date="2026-11-14",
            prior_time="09:00",
        ),
        _row(
            ChangeKind.MOVED_EARLIER,
            name="Samuel Adeyemi",
            a_number="999000002",
            nationality="Nigeria",
            notes="Needs travel assistance from Poughkeepsie.",
            date="2026-06-18",
            time="13:00",
            judge="Nguyen, Thanh",
            location="201 Varick St, New York, NY",
            hearing_type="master",
            medium="internet",
            prior_date="2026-07-30",
            prior_time="13:00",
        ),
        # same-day move: the history sentence should name the time, not the date
        _row(
            ChangeKind.MOVED_EARLIER,
            name="Beatriz Quispe",
            a_number="999000003",
            nationality="Peru",
            date="2026-06-05",
            time="08:30",
            judge="Smith, Patricia",
            prior_date="2026-06-05",
            prior_time="13:00",
        ),
        # --- decided ---
        _row(
            ChangeKind.CASE_DECIDED,
            name="Juan Reyes",
            a_number="999000004",
            date="",
            time="",
            judge=None,
            location=None,
            hearing_type="master",
            medium=None,
            prior_date="2026-05-22",
            prior_time="08:30",
            prior_type="Master",
            decision_outcome="removal_ordered",
            decision_date="2026-05-19",
            appeal_due="2026-06-18",
        ),
        _row(
            ChangeKind.CASE_DECIDED,
            name="Fatima Barre",
            a_number="999000005",
            nationality="Somalia",
            notes="Counsel notified.",
            date="",
            time="",
            judge=None,
            location=None,
            hearing_type=None,
            medium=None,
            decision_outcome="terminated",
            decision_date="2026-05-21",
        ),
        # --- other changes ---
        _row(
            ChangeKind.MOVED_LATER,
            name="Jean-Baptiste Toussaint",
            a_number="999000006",
            nationality="Haiti",
            date="2027-01-20",
            time="08:30",
            prior_date="2026-08-01",
            prior_time="08:30",
        ),
        _row(
            ChangeKind.DETAILS_CHANGED,
            name="Wei Chen",
            a_number="999000007",
            nationality="China",
            date="2026-09-15",
            time="08:30",
            judge="Smith, Patricia",
            medium="internet",
            prior_date="2026-09-15",
            prior_time="08:30",
            # raw values, exactly as diff.py hands them over
            details={
                "judge": ("Roe, Alex", "Smith, Patricia"),
                "medium": ("in_person", "internet"),
            },
        ),
        _row(
            ChangeKind.DETAILS_CHANGED,
            name="Aleksander Nowak",
            a_number="999000008",
            nationality="Poland",
            date="2026-06-24",
            time="09:00",
            judge="Okafor, Ndidi",
            location="970 Broad St, Newark, NJ",
            hearing_type="master",
            prior_date="2026-06-24",
            prior_time="09:00",
            details={
                "location": (
                    "26 Federal Plz, New York, NY",
                    "970 Broad St, Newark, NJ",
                ),
            },
        ),
        _row(
            ChangeKind.NEW_HEARING,
            name="Rosa Delgado",
            a_number="999000009",
            nationality="El Salvador",
            notes="Pro bono intake completed 4/12.",
            date="2026-08-11",
            time="09:00",
            judge="Okafor, Ndidi",
            location="970 Broad St, Newark, NJ",
            hearing_type="master",
        ),
        _row(
            ChangeKind.HEARING_REMOVED,
            name="Ivan Petrov",
            a_number="999000010",
            nationality="Russia",
            date="",
            time="",
            judge=None,
            location=None,
            hearing_type=None,
            medium=None,
            prior_date="2026-05-22",
            prior_time="09:00",
            prior_type="Master",
            prior_judge="Roe, Alex",
        ),
        # --- now tracking ---
        _row(
            RowStatus.NOW_TRACKING,
            name="Amara Okonkwo",
            a_number="999000011",
            nationality="Nigeria",
            date="2026-05-28",
            time="08:30",
        ),
        _row(
            RowStatus.NOW_TRACKING,
            name="Hector Villalobos",
            a_number="999000012",
            nationality="Guatemala",
            date="2026-10-02",
            time="13:00",
            judge="Nguyen, Thanh",
            location="201 Varick St, New York, NY",
            hearing_type="master",
            medium="internet",
        ),
        # --- now in EOIR ---
        _row(
            RowStatus.NOW_IN_EOIR,
            name="Lucia Ramirez",
            a_number="999000013",
            nationality="El Salvador",
            notes="Affirmative.",
            date="2026-11-17",
            time="09:00",
            hearing_type="master",
        ),
        # --- errors ---
        _row(
            RowStatus.LOOKUP_ERROR,
            name="Diego Morales",
            a_number="999000014",
            nationality="Honduras",
            status=LookupStatus.NOT_FOUND,
        ),
        _row(
            RowStatus.LOOKUP_ERROR,
            name="Nadia Haddad",
            a_number="999000015",
            nationality="Syria",
            status=LookupStatus.UNAVAILABLE,
        ),
        # no name on file: the block should fall back to the A-Number
        _row(
            RowStatus.LOOKUP_ERROR,
            name="",
            a_number="12456",
            nationality="Guatemala",
            status=LookupStatus.INVALID,
        ),
        _row(
            RowStatus.LOOKUP_ERROR,
            name="Elena Vasquez",
            a_number="999000016",
            nationality="Colombia",
            status=LookupStatus.ERROR,
        ),
        # --- unchanged, but upcoming ---
        _row(
            name="Fatima Al-Rashid",
            a_number="999000017",
            nationality="Syria",
            date="2026-05-26",
            time="09:00",
            judge="Okafor, Ndidi",
            location="201 Varick St, New York, NY",
            hearing_type="master",
        ),
        _row(
            name="Luis Ramirez",
            a_number="999000018",
            nationality="Guatemala",
            date="2026-05-29",
            time="08:30",
        ),
        _row(
            name="Grace Mbeki",
            a_number="999000019",
            nationality="Cameroon",
            date="2026-06-01",
            time="13:00",
            judge="Nguyen, Thanh",
            location="201 Varick St, New York, NY",
            hearing_type="master",
            medium="internet",
        ),
        _row(
            name="Tenzin Dorjee",
            a_number="999000020",
            nationality="China",
            date="2026-06-04",
            time="08:30",
            judge="Smith, Patricia",
        ),
        _row(
            name="Carlos Pineda",
            a_number="999000021",
            nationality="Honduras",
            date="2026-06-09",
            time="09:00",
            judge="Okafor, Ndidi",
            location="970 Broad St, Newark, NJ",
            hearing_type="master",
        ),
        _row(
            name="Yusuf Demir",
            a_number="999000022",
            nationality="Turkey",
            date="2026-06-11",
            time="13:00",
            judge="Nguyen, Thanh",
            location="201 Varick St, New York, NY",
            medium="internet",
        ),
        _row(
            name="Ana Sofía Reyes",
            a_number="999000023",
            nationality="Nicaragua",
            date="2026-06-15",
            time="08:30",
        ),
        _row(
            name="Oksana Kovalenko",
            a_number="999000024",
            nationality="Ukraine",
            date="2026-06-22",
            time="09:00",
            judge="Okafor, Ndidi",
            location="970 Broad St, Newark, NJ",
            hearing_type="master",
        ),
        # far out — tracked, but outside the 30-day window
        _row(
            name="Mohamed Farah",
            a_number="999000025",
            nationality="Somalia",
            date="2027-03-08",
            time="08:30",
            judge="Smith, Patricia",
        ),
    ]


def quiet() -> list[ReportRow]:
    """Nothing moved — just a few hearings on the horizon."""
    return [
        _row(
            name="Fatima Al-Rashid",
            a_number="999000017",
            nationality="Syria",
            date="2026-05-26",
            time="09:00",
            judge="Okafor, Ndidi",
            location="201 Varick St, New York, NY",
            hearing_type="master",
        ),
        _row(
            name="Luis Ramirez",
            a_number="999000018",
            nationality="Guatemala",
            date="2026-05-29",
            time="08:30",
        ),
        _row(
            name="Tenzin Dorjee",
            a_number="999000020",
            nationality="China",
            date="2026-06-04",
            time="08:30",
            judge="Smith, Patricia",
        ),
        _row(
            name="Mohamed Farah",
            a_number="999000025",
            nationality="Somalia",
            date="2027-03-08",
            time="08:30",
            judge="Smith, Patricia",
        ),
    ]


def distant() -> list[ReportRow]:
    """Everything is past the 60-day window: the "next up" empty state."""
    return [
        _row(
            name="Fatima Al-Rashid",
            a_number="999000017",
            nationality="Syria",
            date="2026-09-14",
            time="09:00",
            judge="Okafor, Ndidi",
            location="201 Varick St, New York, NY",
            hearing_type="master",
        ),
        _row(
            ChangeKind.MOVED_LATER,
            name="Luis Ramirez",
            a_number="999000018",
            nationality="Guatemala",
            date="2027-03-08",
            time="08:30",
            prior_date="2026-11-02",
            prior_time="08:30",
        ),
    ]


def errors() -> list[ReportRow]:
    """Every failure status, and no hearings at all."""
    return [
        _row(
            RowStatus.LOOKUP_ERROR,
            name="Diego Morales",
            a_number="999000014",
            nationality="Honduras",
            status=LookupStatus.NOT_FOUND,
        ),
        _row(
            RowStatus.LOOKUP_ERROR,
            name="Nadia Haddad",
            a_number="999000015",
            nationality="Syria",
            status=LookupStatus.UNAVAILABLE,
        ),
        _row(
            RowStatus.LOOKUP_ERROR,
            name="",
            a_number="12456",
            nationality="Guatemala",
            status=LookupStatus.INVALID,
        ),
        _row(
            RowStatus.LOOKUP_ERROR,
            name="Elena Vasquez",
            a_number="999000016",
            nationality="Colombia",
            status=LookupStatus.ERROR,
        ),
    ]


def decided() -> list[ReportRow]:
    """Decisions only, including one outcome we could not map."""
    return [
        _row(
            ChangeKind.CASE_DECIDED,
            name="Juan Reyes",
            a_number="999000004",
            date="",
            time="",
            judge=None,
            location=None,
            hearing_type="master",
            medium=None,
            prior_date="2026-05-22",
            prior_time="08:30",
            prior_type="Master",
            decision_outcome="removal_ordered",
            decision_date="2026-05-19",
            appeal_due="2026-06-18",
        ),
        _row(
            ChangeKind.CASE_DECIDED,
            name="Fatima Barre",
            a_number="999000005",
            nationality="Somalia",
            date="",
            time="",
            judge=None,
            location=None,
            hearing_type=None,
            medium=None,
            decision_outcome="voluntary_departure_granted",
            decision_date="2026-05-21",
            appeal_due="2026-06-20",
        ),
        _row(
            ChangeKind.CASE_DECIDED,
            name="Andres Pineda",
            a_number="999000026",
            nationality="Guatemala",
            date="",
            time="",
            judge=None,
            location=None,
            hearing_type=None,
            medium=None,
            prior_date="2026-06-30",
            prior_time="09:00",
            prior_type="Individual",
            decision_outcome=None,
            decision_date="2026-05-20",
        ),
    ]


def appeals() -> list[ReportRow]:
    """No hearing changed, but deadlines send the email anyway."""
    return [
        _row(
            name="Kwame Mensah",
            a_number="999000027",
            nationality="Ghana",
            date="",
            time="",
            decision_outcome="voluntary_departure_granted",
            decision_date="2026-04-30",
            appeal_due="2026-05-30",
        ),
        _row(
            name="Juan Reyes",
            a_number="999000004",
            date="",
            time="",
            decision_outcome="removal_ordered",
            decision_date="2026-04-24",
            appeal_due="2026-05-24",
        ),
        _row(
            name="Lucia Fernandez",
            a_number="999000028",
            nationality="Ecuador",
            date="",
            time="",
            decision_outcome="removal_ordered",
            decision_date="2026-05-11",
            appeal_due="2026-06-10",
        ),
        # filed: off the list
        _row(
            name="Fatima Barre",
            a_number="999000005",
            nationality="Somalia",
            date="",
            time="",
            decision_outcome="voluntary_departure_granted",
            decision_date="2026-05-01",
            appeal_due="2026-05-31",
            appeal_filed=True,
        ),
        # brief deadline, set today
        _row(
            name="Amina Diallo",
            a_number="999000029",
            nationality="Guinea",
            date="",
            time="",
            appeal_due="2026-03-20",
            appeal_filed=True,
            brief_due="2026-06-12",
        ),
        # brief deadline, extended
        _row(
            name="Carlos Mejia",
            a_number="999000030",
            nationality="Honduras",
            date="",
            time="",
            appeal_filed=True,
            brief_due="2026-05-28",
            prior_brief_due="2026-05-07",
        ),
        # brief filed: off the list
        _row(
            name="Ngoc Tran",
            a_number="999000031",
            nationality="Vietnam",
            date="",
            time="",
            appeal_filed=True,
            brief_due="2026-05-29",
            brief_filed="2026-05-20",
            prior_brief_due="2026-05-29",
        ),
        _row(
            name="Luis Ramirez",
            a_number="999000018",
            nationality="Guatemala",
            date="2026-06-29",
            time="08:30",
        ),
    ]


def readme() -> list[ReportRow]:
    """A few changes, a decision and an upcoming hearing, for the README screenshot."""
    return [
        _row(
            ChangeKind.MOVED_EARLIER,
            name="Maria Gonzalez",
            a_number="999000001",
            date="2026-06-02",
            time="08:30",
            prior_date="2026-11-14",
            prior_time="09:00",
        ),
        _row(
            ChangeKind.MOVED_LATER,
            name="Jean-Baptiste Toussaint",
            a_number="999000006",
            nationality="Haiti",
            date="2027-01-20",
            time="08:30",
            prior_date="2026-08-01",
            prior_time="08:30",
        ),
        _row(
            ChangeKind.DETAILS_CHANGED,
            name="Wei Chen",
            a_number="999000007",
            nationality="China",
            date="2026-09-15",
            time="08:30",
            judge="Smith, Patricia",
            medium="internet",
            prior_date="2026-09-15",
            prior_time="08:30",
            details={
                "judge": ("Roe, Alex", "Smith, Patricia"),
                "medium": ("in_person", "internet"),
            },
        ),
        _row(
            ChangeKind.CASE_DECIDED,
            name="Juan Reyes",
            a_number="999000004",
            date="",
            time="",
            judge=None,
            location=None,
            hearing_type="master",
            medium=None,
            prior_date="2026-05-22",
            prior_time="08:30",
            prior_type="Master",
            decision_outcome="removal_ordered",
            decision_date="2026-05-19",
            appeal_due="2026-06-18",
        ),
        _row(
            name="Luis Ramirez",
            a_number="999000018",
            nationality="Guatemala",
            date="2026-05-29",
            time="08:30",
        ),
    ]


SCENARIOS = {
    "busy": busy,
    "quiet": quiet,
    "distant": distant,
    "decided": decided,
    "appeals": appeals,
    "errors": errors,
    "readme": readme,
}


##### Rendering #####


def build(name: str) -> Report:
    return Report.build(
        title=TITLE,
        spreadsheet_url=SPREADSHEET_URL,
        rows=SCENARIOS[name](),
        now=NOW,
        support_url=SUPPORT_URL,
    )


PAGE_CSS = """
body {
  background: #f1f3f4;
  color: #202124;
  font: 14px/1.4 system-ui, sans-serif;
  margin: 0;
}
a { color: inherit; }

.inbox {
  background: #fff;
  margin: 2rem auto;
  max-width: 64rem;

  & h1 { font-size: 1rem; margin: 0; padding: 1rem; }
  & ul { list-style: none; margin: 0; padding: 0; }
}
.inbox-row {
  border-top: 1px solid #e0e0e0;
  display: flex;
  gap: 1rem;
  padding: 0.75rem 1rem;
  text-decoration: none;

  &:hover { background: #f6f8fa; }
}
.inbox-sender { flex: none; font-weight: 700; width: 10rem; }
.inbox-summary {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.inbox-subject { font-weight: 700; margin-right: 0.5rem; }
.inbox-preheader, .inbox-time { color: #5f6368; }
.inbox-time { flex: none; }

.message-page { display: flex; flex-direction: column; height: 100vh; }
.toolbar {
  align-items: center;
  display: flex;
  gap: 1.5rem;
  padding: 0.75rem 1rem;

  & fieldset { border: 0; display: flex; gap: 1rem; margin: 0; padding: 0; }
  & small { color: #5f6368; }
}
.message {
  background: #fff;
  display: flex;
  flex: 1;
  flex-direction: column;
  margin: 0 auto;
  max-width: 100%;
  min-height: 0;
  width: 50rem;

  & iframe { border: 0; flex: 1; width: 100%; }
}
.message-page:has([value="phone"]:checked) .message { width: 375px; }
.message-head {
  border-bottom: 1px solid #e0e0e0;
  padding: 1rem;

  & h1 { font-size: 1.25rem; font-weight: 400; margin: 0 0 0.75rem; }
  & dl { display: grid; gap: 0 0.75rem; grid-template-columns: auto 1fr; margin: 0; }
  & dt { color: #5f6368; }
  & dd { margin: 0; overflow-wrap: anywhere; }
}
"""


def _page(title: str, body: str) -> str:
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<style>{PAGE_CSS}</style>
</head>
{body}
</html>
"""


def _index(reports: dict[str, Report]) -> str:
    """The message list: sender, subject and preheader on one truncated line."""
    rows = "".join(
        f'<li><a class="inbox-row" href="{name}.view.html" title="{name}">'
        f'<span class="inbox-sender">{SENDER_NAME}</span>'
        f'<span class="inbox-summary">'
        f'<span class="inbox-subject">{html.escape(report.subject)}</span>'
        f'<span class="inbox-preheader">{html.escape(report.preheader)}</span>'
        f"</span>"
        f'<span class="inbox-time">{NOW:%b %-d}</span>'
        f"</a></li>"
        for name, report in reports.items()
    )
    return _page(
        "Email previews (sample data)",
        f"""<body>
<main class="inbox">
  <h1>Inbox</h1>
  <ul>{rows}</ul>
</main>
</body>""",
    )


def _view(name: str, report: Report) -> str:
    """One message as a client opens it: headers above the email in a frame."""
    return _page(
        f"{name}: {report.subject}",
        f"""<body class="message-page">
<nav class="toolbar">
  <a href="index.html">Inbox</a>
  <fieldset>
    <label><input type="radio" name="width" value="desktop" checked> Desktop</label>
    <label><input type="radio" name="width" value="phone"> Phone</label>
  </fieldset>
  <small>{name}</small>
</nav>
<article class="message">
  <header class="message-head">
    <h1>{html.escape(report.subject)}</h1>
    <dl>
      <dt>From</dt><dd>{SENDER_NAME} &lt;{SENDER_ADDRESS}&gt;</dd>
      <dt>To</dt><dd>{RECIPIENT}</dd>
      <dt>Date</dt><dd>{NOW:%a, %b %-d, %Y, %-I:%M %p}</dd>
    </dl>
  </header>
  <iframe src="{name}.html" title="{html.escape(report.subject)}"></iframe>
</article>
</body>""",
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "scenario",
        nargs="?",
        choices=sorted(SCENARIOS),
        help="render just this one (default: all, opening the index)",
    )
    parser.add_argument(
        "--no-open",
        action="store_true",
        help="write the files but don't open a browser",
    )
    args = parser.parse_args()

    names = [args.scenario] if args.scenario else list(SCENARIOS)
    OUT.mkdir(parents=True, exist_ok=True)
    reports = {}
    for name in names:
        report = build(name)
        reports[name] = report
        (OUT / f"{name}.html").write_text(render_html(report), encoding="utf-8")
        (OUT / f"{name}.view.html").write_text(_view(name, report), encoding="utf-8")
        print(f"{name:10} {report.subject}")

    if args.scenario:
        target = OUT / f"{args.scenario}.view.html"
    else:
        target = OUT / "index.html"
        target.write_text(_index(reports), encoding="utf-8")

    print(f"\nwrote {target}")
    if not args.no_open:
        webbrowser.open("file://" + os.path.realpath(target))


if __name__ == "__main__":
    main()
