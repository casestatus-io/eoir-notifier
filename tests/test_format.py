from __future__ import annotations

import datetime as dt

import pytest

from eoir_notifier.format import (
    a_number,
    count,
    court_name,
    human_date,
    human_time,
    in_days,
    judge_name,
    medium_phrase,
    past_when,
    relative,
    type_abbr,
)

TODAY = dt.date(2026, 5, 23)


class TestDates:
    def test_does_not_zero_pad_the_day(self):
        assert human_date(dt.date(2026, 6, 9), TODAY) == "June 9"

    @pytest.mark.parametrize(
        ("date", "expected"),
        [
            (dt.date(2027, 1, 4), "January 4, 2027"),
            (dt.date(2025, 12, 31), "December 31, 2025"),
        ],
    )
    def test_keeps_the_year_outside_this_calendar_year(self, date, expected):
        assert human_date(date, TODAY) == expected


class TestHumanTime:
    @pytest.mark.parametrize(
        ("time", "expected"),
        [
            (dt.time(9, 0), "9 AM"),
            (dt.time(8, 30), "8:30 AM"),
            (dt.time(13, 0), "1 PM"),
            (dt.time(0, 0), "12 AM"),
            (dt.time(12, 0), "12 PM"),
            (dt.time(12, 30), "12:30 PM"),
            (dt.time(23, 59), "11:59 PM"),
        ],
    )
    def test_formats(self, time, expected):
        assert human_time(time) == expected

    def test_none_is_empty(self):
        assert human_time(None) == ""


class TestRelative:
    @pytest.mark.parametrize(
        ("days", "expected"),
        [
            (-1, "passed - no update yet"),
            (0, "today"),
            (1, "tomorrow"),
            (2, "in 2 days"),
            (21, "in 21 days"),  # last day expressed in days
            (22, "in 3 weeks"),  # first day expressed in weeks
            (59, "in 8 weeks"),  # last day expressed in weeks
            (60, "in 2 months"),  # first day expressed in months
            (365, "in 12 months"),
            (365 * 2, "in 2 years"),
        ],
    )
    def test_grain(self, days, expected):
        assert relative(TODAY + dt.timedelta(days=days), TODAY) == expected


@pytest.mark.parametrize(
    ("days", "expected"),
    [(0, "today"), (1, "tomorrow"), (2, "in 2 days"), (30, "in 30 days")],
)
def test_in_days_never_rounds_to_weeks(days, expected):
    assert in_days(TODAY + dt.timedelta(days=days), TODAY) == expected


class TestPastWhen:
    @pytest.mark.parametrize(
        ("days_ago", "expected"),
        [
            (0, "today"),
            (1, "yesterday"),
            (2, "last Thursday"),
            (6, "last Sunday"),  # last day expressed as a weekday
            (7, "on May 16"),  # a week back names the same weekday, so use the date
            (400, "on April 18, 2025"),
        ],
    )
    def test_grain(self, days_ago, expected):
        assert past_when(TODAY - dt.timedelta(days=days_ago), TODAY) == expected


class TestTypeAbbr:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            ("master", "MCH"),
            ("individual", "IH"),
            ("bond", "Hearing"),
            (None, "Hearing"),
        ],
    )
    def test_abbreviations(self, value, expected):
        assert type_abbr(value) == expected


class TestMediumPhrase:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            ("in_person", "in person"),
            ("internet", "by video"),
            (None, ""),
        ],
    )
    def test_phrases(self, value, expected):
        assert medium_phrase(value) == expected


class TestJudgeName:
    def test_last_first_keeps_last_name(self):
        assert judge_name("Roe, Alex") == "Roe"

    def test_extra_whitespace_is_trimmed(self):
        assert judge_name("Roe ,  Alex") == "Roe"

    def test_suffix_is_dropped(self):
        assert judge_name("Roe, Alex, Jr.") == "Roe"

    def test_multiword_surname_is_kept_whole(self):
        assert judge_name("Van Der Berg, Alex") == "Van Der Berg"

    def test_no_comma_takes_final_token(self):
        assert judge_name("Alex Roe") == "Roe"

    def test_empty(self):
        assert judge_name(None) == ""
        assert judge_name("") == ""


class TestCourtName:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            ("26 FEDERAL PLZ, 12TH FL RM1237, NEW YORK, NY 10278", "26 Federal Plaza"),
            ("26 Federal Plz", "26 Federal Plaza"),
            ("290 BROADWAY, 12TH FLOOR, NEW YORK, NY 10007", "290 Broadway"),
            ("201 Varick St, New York, NY", "201 Varick Street"),
            ("970 Broad St, Newark, NJ", "970 Broad Street, Newark"),
            # the street line is not always first, nor comma-delimited
            ("26 FEDERAL PLZ 12TH FL RM1237", "26 Federal Plaza"),
            ("IMMIGRATION COURT, 26 FEDERAL PLZ, NEW YORK, NY", "26 Federal Plaza"),
            ("201 Varick Street, Rm. 1140", "201 Varick Street"),
        ],
    )
    def test_known_courts_are_named(self, value, expected):
        assert court_name(value) == expected

    def test_unknown_address_passes_through(self):
        address = "1234 Main St, Anytown, ZZ 00000"
        assert court_name(address) == address

    def test_a_longer_street_number_is_not_a_match(self):
        address = "1290 Broadway, New York, NY"
        assert court_name(address) == address

    def test_empty(self):
        assert court_name(None) == ""
        assert court_name("") == ""


class TestCount:
    def test_singular(self):
        assert count(1, "case") == "1 case"

    def test_plural(self):
        assert count(2, "case") == "2 cases"

    def test_zero_is_plural(self):
        assert count(0, "case") == "0 cases"


class TestANumber:
    def test_dashes_are_stripped(self):
        assert a_number("A999-999-999") == "A999999999"

    def test_undashed_passes_through(self):
        assert a_number("A999999999") == "A999999999"
