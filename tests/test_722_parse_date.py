"""#722 item 5: ``parse_date`` gives None for an impossible day, as its docstring says, instead
of raising ValueError (a mod with another calendar would print one)."""

from __future__ import annotations

from hoi4_harness.adapters.logtail import parse_date


def test_722_impossible_day_is_none_not_an_error():
    assert parse_date("1936.2.30") is None
    assert parse_date("1936.13.1.12") is None
    assert parse_date("30 February, 1936") is None


def test_722_real_dates_still_parse():
    assert parse_date("1936.2.28.12") == "1936-02-28"
    assert parse_date("12:00, 1 January, 1936") == "1936-01-01"
