from __future__ import annotations

import datetime as dt

import pytest
from acis_core.diff import ChangeKind
from syrupy.extensions.single_file import SingleFileSnapshotExtension, WriteMode

from eoir_notifier.eoir import LookupStatus
from eoir_notifier.report import (
    DECIDED_CAP,
    PLAIN,
    Report,
    RowStatus,
    render_html,
    render_text,
)
from tools.preview import NOW, SCENARIOS, build, make_report_row

TODAY = NOW.date()


def make_report(rows, *, title="Sanctuary Coalition Cases", now=NOW) -> Report:
    return Report.build(
        title=title,
        spreadsheet_url="https://docs.google.com/spreadsheets/d/abc",
        rows=rows,
        now=now,
    )


class TestReportBuckets:
    def test_changes_lists_moved_earlier_first(self):
        report = make_report(
            [
                make_report_row(ChangeKind.MOVED_LATER, name="Later Case"),
                make_report_row(ChangeKind.MOVED_EARLIER, name="Earlier Case"),
            ]
        )
        assert [r.name for r in report.changes] == ["Earlier Case", "Later Case"]

    @pytest.mark.parametrize(
        ("offset", "included"),
        [(0, True), (30, True), (60, True), (61, False), (400, False), (-1, False)],
    )
    def test_upcoming_is_the_window_only(self, offset, included):
        date = (TODAY + dt.timedelta(days=offset)).isoformat()
        report = make_report([make_report_row(date=date)])
        assert bool(report.upcoming) is included

    def test_next_later_is_the_soonest_hearing_past_the_window(self):
        report = make_report(
            [
                make_report_row(name="Far", date="2027-01-04"),
                make_report_row(name="Near", date="2026-09-01"),
                make_report_row(name="Past", date="2026-05-01"),
            ]
        )
        assert report.next_later is not None
        assert report.next_later.name == "Near"

    def test_upcoming_shows_the_ten_nearest_hearings(self):
        rows = [
            make_report_row(
                name=f"Case {i}",
                date=(TODAY + dt.timedelta(days=i)).isoformat(),
            )
            for i in range(15)
        ]
        report = make_report(list(reversed(rows)))
        assert [r.name for r in report.upcoming.shown] == [
            f"Case {i}" for i in range(10)
        ]
        assert len(report.upcoming) == 15
        assert (
            report.overflow_note(report.upcoming, PLAIN)
            == "+5 more in the spreadsheet."
        )

    def test_upcoming_sorted_by_date_then_time(self):
        report = make_report(
            [
                make_report_row(name="Late same day", date="2026-06-02", time="13:00"),
                make_report_row(name="Later date", date="2026-06-09", time="08:30"),
                make_report_row(name="Early same day", date="2026-06-02", time="08:30"),
            ]
        )
        assert [r.name for r in report.upcoming] == [
            "Early same day",
            "Late same day",
            "Later date",
        ]

    def test_affirmative_lookup_errors_are_not_reported(self):
        report = make_report(
            [
                make_report_row(
                    RowStatus.LOOKUP_ERROR,
                    status=LookupStatus.NOT_FOUND,
                    notes="Affirmative",
                )
            ]
        )
        assert report.errors == []
        assert report.should_send is False

    def test_affirmative_invalid_lookup_is_reported(self):
        report = make_report(
            [
                make_report_row(
                    RowStatus.LOOKUP_ERROR,
                    status=LookupStatus.INVALID,
                    notes="Affirmative",
                )
            ]
        )
        assert len(report.errors) == 1

    @pytest.mark.parametrize(
        "status", [LookupStatus.NOT_FOUND, LookupStatus.UNAVAILABLE]
    )
    def test_final_lookup_status_counts_as_change_only_when_new(self, status):
        new = make_report_row(RowStatus.LOOKUP_ERROR, status=status)
        repeat = make_report_row(
            RowStatus.LOOKUP_ERROR, status=status, prior_status=status.value
        )
        assert new.counts_as_change is True
        assert repeat.counts_as_change is False

    def test_not_found_is_not_reported_again_on_later_runs(self):
        report = make_report(
            [
                make_report_row(
                    RowStatus.LOOKUP_ERROR,
                    status=LookupStatus.NOT_FOUND,
                    prior_status=LookupStatus.NOT_FOUND.value,
                )
            ]
        )
        assert report.errors == []
        assert report.should_send is False

    @pytest.mark.parametrize(
        "prior_status", ["", LookupStatus.OK.value, LookupStatus.ERROR.value]
    )
    def test_not_found_is_reported_the_first_run_it_happens(self, prior_status):
        report = make_report(
            [
                make_report_row(
                    RowStatus.LOOKUP_ERROR,
                    status=LookupStatus.NOT_FOUND,
                    prior_status=prior_status,
                )
            ]
        )
        assert len(report.errors) == 1

    def test_invalid_lookup_is_reported_every_run(self):
        report = make_report(
            [
                make_report_row(
                    RowStatus.LOOKUP_ERROR,
                    status=LookupStatus.INVALID,
                    prior_status=LookupStatus.INVALID.value,
                )
            ]
        )
        assert len(report.errors) == 1

    def test_lookup_error_wins_over_now_tracking(self):
        row = make_report_row(RowStatus.NOW_TRACKING, status=LookupStatus.NOT_FOUND)
        assert row.kind is RowStatus.LOOKUP_ERROR

    @pytest.mark.parametrize("last_checked", ["", "2026-05-22 06:00"])
    def test_case_found_after_not_found_is_now_in_eoir(self, last_checked):
        row = make_report_row(
            prior_status=LookupStatus.NOT_FOUND.value,
            prior_last_checked=last_checked,
            date="",
        )
        report = make_report([row])
        assert list(report.now_in_eoir) == [row]
        assert not report.now_tracking
        assert not report.changes
        assert report.should_send is True

    def test_now_in_eoir_has_its_own_heading(self):
        report = make_report([make_report_row(RowStatus.NOW_IN_EOIR)])
        assert "Now in EOIR" in render_html(report)
        assert "NOW IN EOIR" in render_text(report)
        assert "New cases in the spreadsheet" not in render_html(report)

    def test_unavailable_is_reported_the_day_it_starts(self):
        report = make_report(
            [make_report_row(RowStatus.LOOKUP_ERROR, status=LookupStatus.UNAVAILABLE)]
        )
        assert len(report.errors) == 1
        assert report.should_send is True

    def test_unavailable_is_not_reported_again_on_later_runs(self):
        report = make_report(
            [
                make_report_row(
                    RowStatus.LOOKUP_ERROR,
                    status=LookupStatus.UNAVAILABLE,
                    prior_status=LookupStatus.UNAVAILABLE.value,
                )
            ]
        )
        assert report.errors == []
        assert report.should_send is False

    @pytest.mark.parametrize(
        "kind",
        [
            ChangeKind.MOVED_EARLIER,
            ChangeKind.MOVED_LATER,
            ChangeKind.NEW_HEARING,
            ChangeKind.HEARING_REMOVED,
            ChangeKind.DETAILS_CHANGED,
            ChangeKind.CASE_DECIDED,
            RowStatus.NOW_TRACKING,
            RowStatus.NOW_IN_EOIR,
        ],
    )
    def test_should_send_for_every_change_kind(self, kind):
        assert make_report([make_report_row(kind)]).should_send is True

    def test_should_send_for_a_lookup_error_the_team_can_fix(self):
        report = make_report(
            [make_report_row(RowStatus.LOOKUP_ERROR, status=LookupStatus.NOT_FOUND)]
        )
        assert report.should_send is True

    def test_temporary_error_alone_is_not_worth_an_email(self):
        report = make_report(
            [make_report_row(RowStatus.LOOKUP_ERROR, status=LookupStatus.ERROR)]
        )
        assert report.should_send is False

    def test_should_send_is_false_for_unchanged_upcoming_hearings(self):
        report = make_report([make_report_row(date="2026-06-02")])
        assert report.upcoming  # there is something to report, but nothing new
        assert report.should_send is False


class TestSubject:
    def test_changes_lead(self):
        report = make_report(
            [
                make_report_row(ChangeKind.MOVED_EARLIER, date="2026-05-01"),
                make_report_row(ChangeKind.MOVED_LATER, date="2026-05-01"),
            ]
        )
        assert report.subject == "2 cases changed"

    def test_this_week_clause_includes_the_seventh_day(self):
        report = make_report([make_report_row(date="2026-05-30")])
        assert report.subject == "1 hearing this week"

    def test_this_week_clause_excludes_the_eighth_day(self):
        report = make_report([make_report_row(date="2026-05-31")])
        assert report.subject == "Case report for May 23"

    def test_clause_order(self):
        report = make_report(
            [
                make_report_row(ChangeKind.MOVED_EARLIER, date="2026-05-26"),
                make_report_row(ChangeKind.MOVED_LATER, date="2026-05-01"),
                make_report_row(
                    RowStatus.LOOKUP_ERROR, status=LookupStatus.NOT_FOUND, date=""
                ),
            ]
        )
        assert report.subject == "2 cases changed, 1 hearing this week"
        assert "attention" not in report.subject

    def test_falls_back_to_the_headline(self):
        # nothing changed and no hearing is scheduled ahead
        report = make_report([make_report_row(date="2026-05-01")])
        assert report.subject == report.headline == "Case report for May 23"


class TestMasthead:
    """The H1 and subhead are slices of the same clause list as the subject, so
    the inbox line and the first screen of the body can't disagree."""

    def test_headline_leads_with_the_finding(self):
        report = make_report(
            [
                make_report_row(ChangeKind.MOVED_EARLIER, date="2026-05-26"),
                make_report_row(ChangeKind.MOVED_LATER, date="2026-05-01"),
            ]
        )
        assert report.headline == "2 cases changed"
        assert report.subject.startswith(report.headline)

    def test_subhead_carries_the_remaining_clauses_and_the_count(self):
        report = make_report(
            [
                make_report_row(ChangeKind.MOVED_EARLIER, date="2026-05-26"),
                make_report_row(ChangeKind.MOVED_LATER, date="2026-05-01"),
            ]
        )
        assert report.subhead == "1 hearing this week, 2 cases checked"

    def test_a_wholly_quiet_day_says_so_in_the_headline(self):
        report = make_report([make_report_row(date="2026-05-01")])
        assert report.headline == "Case report for May 23"
        assert report.subhead == "No changes, 1 case checked"


class TestRetrying:
    def test_note_lists_each_case_with_what_to_paste_into_acis(self):
        report = make_report(
            [
                make_report_row(
                    RowStatus.LOOKUP_ERROR,
                    name="Doe, JOHN",
                    a_number="A999-000-001",
                    nationality="Venezuela",
                    status=LookupStatus.ERROR,
                ),
                make_report_row(
                    RowStatus.LOOKUP_ERROR,
                    name="Elena Vasquez",
                    a_number="A999-000-016",
                    nationality="Colombia",
                    status=LookupStatus.ERROR,
                ),
            ]
        )
        assert report.retrying_note == (
            "These cases couldn't be checked today because ACIS was unavailable: "
            "Doe, JOHN (A999000001, Venezuela); "
            "Elena Vasquez (A999000016, Colombia). "
            "They'll be tried again tomorrow."
        )

    def test_note_for_one_unnamed_case_falls_back_to_the_a_number(self):
        report = make_report(
            [
                make_report_row(
                    RowStatus.LOOKUP_ERROR,
                    name="",
                    a_number="A999-000-001",
                    nationality="Venezuela",
                    status=LookupStatus.ERROR,
                )
            ]
        )
        assert report.retrying_note.startswith(
            "This case couldn't be checked today because ACIS was unavailable: "
            "A-Number A999000001 (Venezuela)."
        )

    def test_an_outage_is_summarized_as_a_count(self):
        rows = [
            make_report_row(
                RowStatus.LOOKUP_ERROR, name=f"Case {i}", status=LookupStatus.ERROR
            )
            for i in range(6)
        ]
        report = make_report([*rows, make_report_row()])
        assert report.retrying_note == (
            "ACIS was unavailable for 6 of 7 cases. They'll be tried again tomorrow."
        )


class TestPreheader:
    def test_agrees_with_the_subhead_and_adds_the_check_time(self):
        report = make_report([make_report_row(date="2026-05-26")])
        assert report.preheader == (
            "Sanctuary Coalition Cases - No changes, 1 case checked at 6:04 AM ET"
        )


class TestRenderHtml:
    def test_preheader_is_the_first_thing_in_the_body(self):
        html = render_html(make_report([make_report_row()]))
        body = html.split("<body", 1)[1]
        assert body.index("Sanctuary Coalition Cases -") < body.index("<table")

    def test_empty_state_when_nothing_is_scheduled_ahead(self):
        html = render_html(make_report([make_report_row(date="2026-05-01")]))
        assert "No upcoming hearings scheduled." in html

    def test_empty_sections_are_omitted(self):
        html = render_html(make_report([make_report_row(date="2026-06-02")]))
        for heading in (
            "Decided",
            "Appeal deadlines",
            "New cases in the spreadsheet",
            "Now in EOIR",
            "Needs attention",
        ):
            assert heading not in html

    def test_a_listing_note_sits_above_the_a_number(self):
        html = render_html(
            make_report(
                [make_report_row(RowStatus.NOW_TRACKING, notes="Needs interpreter.")]
            )
        )
        assert html.index("Needs interpreter.") < html.index("A999999999")

    def test_a_temporary_failure_is_not_under_needs_attention(self):
        html = render_html(
            make_report(
                [make_report_row(RowStatus.LOOKUP_ERROR, status=LookupStatus.ERROR)]
            )
        )
        assert "tried again tomorrow" in html
        assert "Needs attention" not in html

    def test_a_moved_time_is_emphasized(self):
        html = render_html(
            make_report(
                [
                    make_report_row(
                        ChangeKind.MOVED_EARLIER,
                        date="2026-06-02",
                        time="08:30",
                        prior_date="2026-06-02",
                        prior_time="13:00",
                    )
                ]
            )
        )
        assert "at <strong>8:30 AM</strong>." in html

    def test_an_unmoved_time_is_not_emphasized(self):
        html = render_html(
            make_report(
                [
                    make_report_row(
                        ChangeKind.MOVED_EARLIER,
                        date="2026-06-02",
                        time="08:30",
                        prior_date="2026-11-14",
                        prior_time="08:30",
                    )
                ]
            )
        )
        assert "at 8:30 AM." in html

    def test_judge_change_is_emphasized_in_html(self):
        # a judge-only change produces no history sentence, so this
        # parenthetical is the entire signal
        html = render_html(
            make_report(
                [
                    make_report_row(
                        ChangeKind.DETAILS_CHANGED,
                        judge="Smith, Patricia",
                        details={"judge": ("Roe, Alex", "Smith, Patricia")},
                    )
                ]
            )
        )
        assert "<strong>Smith</strong>" in html
        assert "(was Roe)" in html

    def test_changed_rows_are_marked_and_the_legend_appears(self):
        html = render_html(
            make_report([make_report_row(ChangeKind.MOVED_EARLIER, date="2026-06-02")])
        )
        assert "Bold = changed today." in html

    def test_legend_is_omitted_when_nothing_changed(self):
        html = render_html(make_report([make_report_row(date="2026-06-02")]))
        assert "Bold = changed today." not in html

    def test_newly_tracked_rows_are_not_marked(self):
        # nothing changed for them today — bolding reads as "rescheduled"
        report = make_report(
            [make_report_row(RowStatus.NOW_TRACKING, date="2026-06-02")]
        )
        assert "Bold = changed today." not in render_html(report)
        assert "* = changed today." not in render_text(report)


OVERFLOW_NOTE = (
    '+5 more in the <a href="https://docs.google.com/spreadsheets/d/abc" '
    'style="color:#0b57d0;text-decoration:underline;">spreadsheet</a>.'
)


class TestSectionCaps:
    def test_changes_is_capped(self):
        rows = [
            make_report_row(ChangeKind.MOVED_LATER, name=f"Case {i}", date="2026-11-02")
            for i in range(25)
        ]
        html = render_html(make_report(rows))
        assert "Case 19" in html
        assert "Case 20" not in html
        assert OVERFLOW_NOTE in html

    def test_now_tracking_is_capped(self):
        # dated well past the window, so Upcoming doesn't list them too
        rows = [
            make_report_row(RowStatus.NOW_TRACKING, name=f"Case {i}", date="2026-12-25")
            for i in range(15)
        ]
        html = render_html(make_report(rows))
        assert "Case 9" in html
        assert "Case 10" not in html
        assert OVERFLOW_NOTE in html

    def test_truncation_is_logged(self, capsys):
        rows = [
            make_report_row(ChangeKind.MOVED_LATER, name=f"Case {i}", date="2026-06-02")
            for i in range(30)
        ]
        make_report(rows)
        assert "report section truncated" in capsys.readouterr().out


HOSTILE = '"><script>alert(1)</script>'


class TestEscaping:
    def report(self) -> Report:
        row = make_report_row(
            ChangeKind.DETAILS_CHANGED,
            name=HOSTILE,
            a_number=HOSTILE,
            nationality=HOSTILE,
            notes=HOSTILE,
            judge=HOSTILE,
            location=HOSTILE,
            hearing_type=HOSTILE,
            medium=HOSTILE,
            details={"judge": (HOSTILE, HOSTILE), "medium": (HOSTILE, HOSTILE)},
        )
        return Report.build(
            title=HOSTILE,
            spreadsheet_url=HOSTILE,
            rows=[row, make_report_row(name=HOSTILE, date="2026-06-02")],
            now=NOW,
        )

    def test_no_markup_survives_into_the_html(self):
        html = render_html(self.report())
        assert "<script" not in html
        assert "alert(1)" in html  # present, but as text
        assert "&lt;script&gt;" in html

    def test_the_raw_payload_never_appears(self):
        # the leading `">` is there to break out of an attribute; if the whole
        # string survives verbatim anywhere, something skipped escaping
        rendered = render_html(self.report())
        assert HOSTILE not in rendered

    def test_the_text_part_is_not_escaped(self):
        # it isn't HTML, so escaping there would just corrupt the copy
        assert HOSTILE in render_text(self.report())

    def test_the_text_part_has_no_markup(self):
        text = render_text(make_report([make_report_row(name="Jane <b>Doe</b>")]))
        assert "<div" not in text
        assert "&lt;" not in text  # unescaped: it's not HTML
        assert "Jane <b>Doe</b>" in text


def due_in(days: int) -> str:
    return (TODAY + dt.timedelta(days=days)).isoformat()


class TestAppealDeadlines:
    @pytest.mark.parametrize(
        "row",
        [
            make_report_row(appeal_due=due_in(5), appeal_filed=True),
            make_report_row(appeal_due=due_in(-1)),
            make_report_row(
                RowStatus.LOOKUP_ERROR, status=LookupStatus.ERROR, appeal_due=due_in(5)
            ),
            make_report_row(),
        ],
        ids=["filed", "past due", "failed lookup", "no deadline"],
    )
    def test_excludes_cases_without_a_pending_deadline(self, row):
        assert make_report([row]).deadlines.rows == []

    def test_is_capped(self):
        rows = [make_report_row(appeal_due=due_in(5)) for _ in range(25)]
        report = make_report(rows)
        assert len(report.deadlines.shown) == 20
        assert (
            report.overflow_note(report.deadlines, PLAIN)
            == "+5 more in the spreadsheet."
        )

    @pytest.mark.parametrize("days", [14, 7, 3, 1, 0])
    def test_pending_deadline_alone_does_not_send(self, days):
        report = make_report([make_report_row(appeal_due=due_in(days))])
        assert report.should_send is False

    def test_subject_counts_deadlines_within_a_week(self):
        report = make_report(
            [
                make_report_row(appeal_due=due_in(2), date=""),
                make_report_row(appeal_due=due_in(7), date=""),
                make_report_row(appeal_due=due_in(8), date=""),
            ]
        )
        assert report.subject == "2 appeals due this week"

    def test_subject_clause_sits_between_decided_and_hearings(self):
        report = make_report(
            [
                make_report_row(ChangeKind.CASE_DECIDED, date=""),
                make_report_row(date="", appeal_due=due_in(3)),
                make_report_row(date="2026-05-26"),
            ]
        )
        assert report.subject == (
            "1 case decided, 1 appeal due this week, 1 hearing this week"
        )

    def test_subject_does_not_count_a_case_decided_today(self):
        report = make_report(
            [make_report_row(ChangeKind.CASE_DECIDED, date="", appeal_due=due_in(3))]
        )
        assert report.subject == "1 case decided"

    def test_keeps_a_decided_case_hidden_by_the_cap(self):
        rows = [
            make_report_row(ChangeKind.CASE_DECIDED, date="", appeal_due=due_in(30))
            for _ in range(DECIDED_CAP + 1)
        ]
        assert len(make_report(rows).deadlines) == 1

    def test_html_row(self):
        html = render_html(
            make_report([make_report_row(name="Jane <Doe>", appeal_due=due_in(12))])
        )
        assert "June 4" in html
        assert "Jane &lt;Doe&gt; has an appeal due in 12 days." in html

    def test_caveats_a_decided_case_with_an_appeal_date(self):
        report = make_report(
            [make_report_row(ChangeKind.CASE_DECIDED, date="", appeal_due=due_in(30))]
        )
        assert render_text(report).count("sourced from EOIR") == 1

    def test_caveats_once_after_appeal_deadlines(self):
        report = make_report(
            [
                make_report_row(
                    ChangeKind.CASE_DECIDED, date="", appeal_due=due_in(30)
                ),
                make_report_row(appeal_due=due_in(12)),
            ]
        )
        for rendered in (render_text(report), render_html(report)):
            assert rendered.count("sourced from EOIR") == 1
            assert rendered.index("sourced from EOIR") > rendered.index("12 days")

    def test_no_caveat_without_an_appeal_date(self):
        report = make_report(
            [
                make_report_row(brief_due=due_in(20)),
                make_report_row(ChangeKind.CASE_DECIDED, date="", appeal_filed=True),
            ]
        )
        assert "sourced from EOIR" not in render_html(report)
        assert "sourced from EOIR" not in render_text(report)


class TestTransfer:
    def test_transfer_with_a_hearing_change_is_one_change(self):
        report = make_report(
            [make_report_row(ChangeKind.NEW_HEARING, decision_outcome="venue_changed")]
        )
        assert report.subject == "1 case changed"
        assert "Changed venue</strong> on May 19." in render_html(report)

    def test_known_transfer_is_not_repeated(self):
        row = make_report_row(
            ChangeKind.NEW_HEARING,
            decision_outcome="venue_changed",
            prior_decision_date="2026-05-19",
        )
        assert "Changed venue" not in render_text(make_report([row]))

    def test_decided_transfer_is_mentioned_once(self):
        row = make_report_row(
            ChangeKind.CASE_DECIDED, date="", decision_outcome="venue_changed"
        )
        assert render_text(make_report([row])).count("Changed venue") == 1


class TestBriefDeadlines:
    @pytest.mark.parametrize(
        "row",
        [
            make_report_row(brief_due=due_in(-1)),
            make_report_row(
                RowStatus.LOOKUP_ERROR, status=LookupStatus.ERROR, brief_due=due_in(5)
            ),
        ],
        ids=["past due", "failed lookup"],
    )
    def test_excludes_cases_without_a_pending_deadline(self, row):
        assert make_report([row]).deadlines.rows == []

    def test_known_deadline_does_not_send(self):
        due = due_in(7)
        report = make_report([make_report_row(brief_due=due, prior_brief_due=due)])
        assert report.should_send is False

    def test_new_deadline_sends(self):
        report = make_report([make_report_row(brief_due=due_in(20), date="")])
        assert report.should_send is True
        assert report.subject == "1 brief deadline set"
        assert "No changes" not in report.subhead

    def test_moved_deadline_sends(self):
        report = make_report(
            [make_report_row(brief_due=due_in(20), prior_brief_due=due_in(6))]
        )
        assert report.should_send is True

    def test_new_case_is_not_a_new_deadline(self):
        report = make_report(
            [make_report_row(RowStatus.NOW_TRACKING, brief_due=due_in(20))]
        )
        assert "brief deadline" not in report.subject


##### Snapshots #####


class TextFile(SingleFileSnapshotExtension):
    _write_mode = WriteMode.TEXT
    file_extension = "txt"


class HtmlFile(TextFile):
    file_extension = "html"


@pytest.mark.parametrize("name", SCENARIOS)
def test_scenario_text(name, snapshot):
    assert render_text(build(name)) == snapshot(extension_class=TextFile)


# one scenario for HTML: the general wording is tested by the text snapshots
def test_busy_scenario_html(snapshot):
    assert render_html(build("busy")) == snapshot(extension_class=HtmlFile)


def text_sections(report: Report) -> str:
    """Render the text part without its masthead and footer."""
    _, masthead_end, rest = render_text(report).partition("\n\n\n")
    sections, footer_start, _ = rest.partition(f"\n\n{'-' * 60}\n")
    assert masthead_end
    assert footer_start
    return sections


def case(case_id: str, *rows):
    return pytest.param(list(rows), id=case_id)


CASES = [
    case(
        "moved earlier",
        make_report_row(
            ChangeKind.MOVED_EARLIER,
            name="Maria Gonzalez",
            date="2026-06-02",
            prior_date="2026-11-14",
        ),
    ),
    case(
        "moved later, into next year",
        make_report_row(
            ChangeKind.MOVED_LATER, date="2027-01-20", prior_date="2026-08-01"
        ),
    ),
    case(
        "same-day move names the time, not the date",
        make_report_row(
            ChangeKind.MOVED_EARLIER,
            name="Maria Gonzalez",
            date="2026-06-02",
            time="08:30",
            prior_date="2026-06-02",
            prior_time="10:00",
        ),
    ),
    case(
        "new hearing",
        make_report_row(ChangeKind.NEW_HEARING, date="2026-08-11", time="09:00"),
    ),
    case(
        "hearing removed before it was held",
        make_report_row(
            ChangeKind.HEARING_REMOVED,
            date="",
            prior_date="2026-06-30",
            prior_time="09:00",
        ),
    ),
    case(
        "hearing removed after it was held",
        make_report_row(
            ChangeKind.HEARING_REMOVED,
            date="",
            prior_date="2026-05-22",
            prior_time="09:00",
            prior_type="Master",
            prior_judge="Roe, Alex",
        ),
    ),
    case(
        "hearing of unknown type removed after it was held",
        make_report_row(
            ChangeKind.HEARING_REMOVED,
            date="",
            prior_date="2026-05-22",
            prior_time="09:00",
        ),
    ),
    case(
        "decided before the hearing",
        make_report_row(
            ChangeKind.CASE_DECIDED,
            name="Juan Reyes",
            date="",
            prior_date="2026-06-30",
            prior_time="09:00",
            decision_outcome="removal_ordered",
            decision_date="2026-05-19",
        ),
    ),
    case(
        "decided at the hearing",
        make_report_row(
            ChangeKind.CASE_DECIDED,
            name="Juan Reyes",
            date="",
            prior_date="2026-05-22",
            prior_time="09:00",
            prior_type="Individual",
            prior_judge="Roe, Alex",
            decision_outcome="removal_ordered",
            decision_date="2026-05-22",
        ),
    ),
    case(
        "decided without a prior hearing",
        make_report_row(
            ChangeKind.CASE_DECIDED,
            name="Fatima Barre",
            date="",
            decision_outcome="terminated",
            decision_date="2026-05-21",
        ),
    ),
    case(
        "decided with an outcome we could not map",
        make_report_row(
            ChangeKind.CASE_DECIDED,
            name="Andres Pineda",
            date="",
            decision_outcome=None,
            decision_date="2026-05-20",
        ),
    ),
    case(
        "decided with an appeal deadline",
        make_report_row(ChangeKind.CASE_DECIDED, date="", appeal_due="2026-06-18"),
    ),
    case(
        "decided with the appeal already filed",
        make_report_row(
            ChangeKind.CASE_DECIDED,
            date="",
            appeal_due="2026-06-18",
            appeal_filed=True,
        ),
    ),
    case(
        "master calendar hearing, in person",
        make_report_row(ChangeKind.DETAILS_CHANGED, hearing_type="master"),
    ),
    case(
        "unknown hearing type",
        make_report_row(ChangeKind.DETAILS_CHANGED, hearing_type="bond"),
    ),
    case(
        "by video",
        make_report_row(ChangeKind.DETAILS_CHANGED, medium="internet"),
    ),
    case(
        "judge changed",
        make_report_row(
            ChangeKind.DETAILS_CHANGED,
            judge="Smith, Patricia",
            details={"judge": ("Roe, Alex", "Smith, Patricia")},
        ),
    ),
    case(
        "medium changed",
        make_report_row(
            ChangeKind.DETAILS_CHANGED,
            medium="internet",
            details={"medium": ("in_person", "internet")},
        ),
    ),
    case(
        "type changed",
        make_report_row(
            ChangeKind.DETAILS_CHANGED,
            hearing_type="individual",
            details={"type": ("master", "individual")},
        ),
    ),
    case(
        "note on a changed case",
        make_report_row(
            ChangeKind.MOVED_EARLIER,
            prior_date="2026-11-14",
            notes="Needs interpreter.",
        ),
    ),
    case(
        "unchanged case",
        make_report_row(
            name="Fatima Al-Rashid",
            date="2026-05-26",
            time="09:00",
            hearing_type="master",
            location="201 Varick St, New York, NY",
            judge="Okafor, Ndidi",
        ),
    ),
    case(
        "unchanged case on the last day of the window",
        make_report_row(name="Ana Ruiz", date="2026-07-22"),
    ),
    case("hearing date already passed", make_report_row(date="2026-05-01")),
    case(
        "next hearing is past the window",
        make_report_row(name="Ana Ruiz", date="2027-01-04"),
    ),
    case("new case", make_report_row(RowStatus.NOW_TRACKING)),
    case(
        "new case past the window",
        make_report_row(
            RowStatus.NOW_TRACKING, name="Amara Okonkwo", date="2026-12-25"
        ),
    ),
    case(
        "note on a new case",
        make_report_row(RowStatus.NOW_TRACKING, notes="Needs interpreter."),
    ),
    case(
        "not found",
        make_report_row(RowStatus.LOOKUP_ERROR, status=LookupStatus.NOT_FOUND, date=""),
    ),
    case(
        "temporary failure",
        make_report_row(
            RowStatus.LOOKUP_ERROR, name="Elena Vasquez", status=LookupStatus.ERROR
        ),
    ),
    case(
        "newly unavailable",
        make_report_row(
            RowStatus.LOOKUP_ERROR, name="Nadia Haddad", status=LookupStatus.UNAVAILABLE
        ),
    ),
    case(
        "unavailable case is left out",
        make_report_row(
            RowStatus.LOOKUP_ERROR,
            name="Nadia Haddad",
            status=LookupStatus.UNAVAILABLE,
            prior_status=LookupStatus.UNAVAILABLE.value,
        ),
        make_report_row(
            ChangeKind.MOVED_EARLIER, date="2026-05-26", prior_date="2026-06-30"
        ),
    ),
    case("appeal deadline", make_report_row(appeal_due=due_in(12))),
    case(
        "venue change with a new hearing",
        make_report_row(
            ChangeKind.NEW_HEARING,
            hearing_type="master",
            location="8940 Fourwinds Dr, San Antonio, TX",
            decision_outcome="venue_changed",
            decision_date="2026-05-20",
        ),
    ),
    case(
        "appeal deadline names the decision",
        make_report_row(
            date="",
            decision_outcome="removal_ordered",
            decision_date="2026-05-05",
            appeal_due=due_in(12),
        ),
    ),
]


@pytest.mark.parametrize("rows", CASES)
def test_case_text(rows, snapshot):
    assert text_sections(make_report(rows)) == snapshot
