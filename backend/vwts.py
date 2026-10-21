"""Verbal Warning Tracking System rules.

Level 0 Nil, 1 First warning, 2 Final warning, 3 Book.
Only warnings not yet counted in a booking are active. Settings decide whether the count is per
offence ('same', 3 of the same offence) or across all offences ('any').
"""
from __future__ import annotations

from collections import Counter

LEVELS = ["Nil", "First warning", "Final warning", "Book"]

# VWTS offence -> booking slip type
SLIP_TYPE = {"Attire": "Attire", "Hair": "Hair", "Device Misuse": "Electronics Usage"}


def active(con, student_id: str) -> list[dict]:
    return [dict(r) for r in con.execute(
        "SELECT * FROM warnings WHERE student_id = ? AND booking_id IS NULL AND voided = 0 ORDER BY date, created_at",
        (student_id,))]


def level(warnings: list[dict], rule: str, extra_offence: str | None = None) -> dict:
    offences = [w["offence"] for w in warnings] + ([extra_offence] if extra_offence else [])
    if not offences:
        return {"level": 0, "label": LEVELS[0], "offence": None}
    if rule == "any":
        n, off = len(offences), extra_offence or offences[-1]
    elif extra_offence:
        n, off = Counter(offences)[extra_offence], extra_offence
    else:
        off, n = Counter(offences).most_common(1)[0]
    n = min(n, 3)
    return {"level": n, "label": LEVELS[n], "offence": off}


def counted_in_booking(warnings: list[dict], rule: str, offence: str) -> list[dict]:
    """The warnings a new booking uses up."""
    return warnings if rule == "any" else [w for w in warnings if w["offence"] == offence]
