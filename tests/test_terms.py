"""Roster weeks follow the school terms: they restart each term and school holidays have none."""
from datetime import date

from backend import terms


def wk(y, m, d):
    hit = terms.week_of(date(y, m, d))
    return hit and (hit[1], hit[2])


def test_weeks_restart_each_term_and_skip_holidays():
    assert wk(2026, 1, 2) == ("Term 1", 1)          # opening Friday counts as week 1
    assert wk(2026, 1, 5) == ("Term 1", 1) and wk(2026, 1, 12) == ("Term 1", 2)
    assert wk(2026, 3, 13) == ("Term 1", 10)
    assert wk(2026, 3, 16) is None and wk(2026, 3, 20) is None          # March holidays
    assert wk(2026, 3, 23) == ("Term 2", 1) and wk(2026, 5, 29) == ("Term 2", 10)
    assert wk(2026, 6, 15) is None                                        # June holidays: no week 21
    assert wk(2026, 6, 29) == ("Term 3", 1) and wk(2026, 9, 4) == ("Term 3", 10)
    assert wk(2026, 9, 9) is None                                         # September holidays
    assert wk(2026, 9, 14) == ("Term 4", 1) and wk(2026, 10, 26) == ("Term 4", 7) and wk(2026, 10, 29) == ("Term 4", 7)
    assert wk(2026, 10, 30) is None and wk(2026, 11, 2) is None          # the board's term 4 ends on the Thursday of week 7
    assert wk(2026, 11, 25) is None and wk(2026, 12, 25) is None          # year-end holidays
    assert wk(2026, 3, 14) == ("Term 1", 10) and wk(2026, 3, 15) == ("Term 1", 10)   # the weekend ending a term


def test_a_holiday_date_points_to_the_next_term():
    assert terms.term_of(date(2026, 9, 9), upcoming=True) == ("2026 Term 4", "Term 4")
    assert terms.term_of(date(2026, 8, 3), upcoming=True) == ("2026 Term 3", "Term 3")
    assert terms.term_of(date(2026, 12, 25), upcoming=True) is None
