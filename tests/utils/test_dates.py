"""Dates and times are read by rule, or not at all."""

from datetime import date, time

import pytest

from app.utils.dates import (
    find_date_phrase,
    find_time_phrase,
    resolve_dates,
    resolve_times,
)

TODAY = date(2031, 6, 4)  # a Wednesday


@pytest.mark.parametrize(("phrase", "start", "end"), [
    ("2031-12-15", date(2031, 12, 15), date(2031, 12, 15)),
    ("15 December 2031", date(2031, 12, 15), date(2031, 12, 15)),
    ("15th of Dec 2031", date(2031, 12, 15), date(2031, 12, 15)),
    ("December 15, 2031", date(2031, 12, 15), date(2031, 12, 15)),
    ("15/12/2031", date(2031, 12, 15), date(2031, 12, 15)),
    ("15-17 December 2031", date(2031, 12, 15), date(2031, 12, 17)),
    ("Dec 15 to 17, 2031", date(2031, 12, 15), date(2031, 12, 17)),
    ("2031-12-15 to 2031-12-17", date(2031, 12, 15), date(2031, 12, 17)),
    ("3 March", date(2032, 3, 3), date(2032, 3, 3)),
    ("tomorrow", date(2031, 6, 5), date(2031, 6, 5)),
    ("next Wednesday", date(2031, 6, 11), date(2031, 6, 11)),
])
def test_dates(phrase: str, start: date, end: date) -> None:
    found = resolve_dates(phrase, TODAY)

    assert found is not None and (found.start, found.end) == (start, end)


@pytest.mark.parametrize("phrase", ["31 February 2031", "someday", "", "17-15 December 2031", "2031-13-01"])
def test_unreadable_dates(phrase: str) -> None:
    assert resolve_dates(phrase, TODAY) is None


def test_the_users_own_words_are_found() -> None:
    text = "Host a meetup on 28 November 2031 from 10am to 5pm for 80 people"

    assert find_date_phrase(text) == "28 November 2031"
    assert find_time_phrase(text) == "10am to 5pm"
    assert find_date_phrase("We may need 5 rooms") is None
    assert find_time_phrase("for 10 to 20 people on 2031-12-15") is None


@pytest.mark.parametrize(("phrase", "expected"), [
    ("10am to 5pm", (time(10), time(17))),
    ("10 to 5pm", (time(10), time(17))),
    ("2-4 pm", (time(14), time(16))),
    ("18:30", (time(18, 30), None)),
    ("at 6 p.m.", (time(18), None)),
    ("noon", (time(12), None)),
    ("12am", (time(0), None)),
])
def test_times(phrase: str, expected: tuple) -> None:
    assert resolve_times(phrase) == expected
