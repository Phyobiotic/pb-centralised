"""The school terms, so a date can be turned into a roster week. Weeks restart at 1 every term and school holidays
have no week at all (the June holidays are not 'week 21': they are simply not in any term).

2026 comes from the Raffles Institution calendar, which follows MOE's secondary-school terms
(https://www.moe.gov.sg/news/press-releases/20250730-school-terms-and-holidays-for-2026).
Week 1 is the first Monday on or after the term opens, so Term 1 (opening Fri 2 Jan) has its week 1 on Mon 5 Jan.
For years not listed here, set the term start in Admin and weeks count on from that Monday.
"""
from __future__ import annotations

from datetime import date, timedelta

# (name, first school day, last school day)
TERMS = [
    ("Term 1", date(2026, 1, 2), date(2026, 3, 13)),
    ("Term 2", date(2026, 3, 23), date(2026, 5, 29)),
    ("Term 3", date(2026, 6, 29), date(2026, 9, 4)),
    ("Term 4", date(2026, 9, 14), date(2026, 10, 29)),     # the board's term 4 ends on the Thursday of week 7; MOE's runs to 20 Nov
]


def _end(e: date) -> date:
    """Last day a term still counts: a term ending on a Friday keeps its weekend; one ending mid-week stops there."""
    return e + timedelta(days=2) if e.weekday() == 4 else e


def _key(name: str, start: date) -> str:
    return f"{start.year} {name}"


def covers(year: int) -> bool:
    return any(s.year == year for _, s, _ in TERMS)


def keys() -> list[str]:
    return [_key(n, s) for n, s, _ in TERMS]


def _monday1(start: date) -> date:
    return start + timedelta(days=(7 - start.weekday()) % 7)


def term_of(d: date, upcoming: bool = False):
    """(key, name) of the term that d falls in. With upcoming=True a date in the holidays gives the next term."""
    for n, s, e in TERMS:
        if s <= d <= _end(e):          # the weekend after the last day is still that term's week
            return _key(n, s), n
    if upcoming:
        for n, s, e in TERMS:
            if s > d:
                return _key(n, s), n
    return None


def week_of(d: date):
    """(key, name, week) for a date in a term, or None in the school holidays and outside the listed years."""
    for n, s, e in TERMS:
        if s <= d <= _end(e):
            return _key(n, s), n, max(1, (d - _monday1(s)).days // 7 + 1)
    return None
