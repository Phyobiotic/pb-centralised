"""Import the board's existing spreadsheets.

* VWTS workbook: tabs named like "Year1 Namelist" with columns
  Class | Reg No. | Name | Student ID | (blank) | Name of Prefect 1 | Date | Offence | Name of Prefect 2 | ...
  Gives the student name list and, optionally, the warnings already recorded.
* Duty roster workbook: tabs "RS Morning Duty", "PIT Morning Duty", "Break Duty", "Morning Duty IC".
"""
from __future__ import annotations

import io
import re
from datetime import date, datetime

import openpyxl

from . import db

OFFENCE_ALIASES = {"dm": "Device Misuse", "device": "Device Misuse", "device misuse": "Device Misuse",
                   "eating": "Eating/Drinking", "drinking": "Eating/Drinking", "eating/drinking": "Eating/Drinking",
                   "fm": "Facility Misuse", "facility misuse": "Facility Misuse", "attire": "Attire", "hair": "Hair"}


def _s(v) -> str:
    return re.sub(r"\s+", " ", str(v)).strip() if v is not None else ""


def _date(v) -> str:
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    from .ocr.match import parse_date
    return parse_date(_s(v))


def parse_vwts(data: bytes):
    wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
    students, warnings, sheets, seen = [], [], [], set()
    for ws in wb.worksheets:
        if not re.search(r"namelist", ws.title, re.I) or re.search(r"standard", ws.title, re.I):
            continue
        rows = list(ws.iter_rows(values_only=True))
        if not rows:
            continue
        sheets.append(ws.title)
        head = [_s(h) for h in rows[0]]
        triples = [i for i, h in enumerate(head) if re.search(r"prefect", h, re.I)]
        for r in rows[1:]:
            r = list(r) + [None] * 4
            cls, name, sno = _s(r[0]).upper(), _s(r[2]), _s(r[3])
            try:
                reg = int(float(r[1]))
            except (TypeError, ValueError):
                continue
            if not name or not re.fullmatch(r"[1-6][A-Z]", cls):
                continue
            sid = sno or f"{cls}-{reg}"
            if sid in seen:
                continue
            seen.add(sid)
            students.append({"id": sid, "class": cls, "reg": reg, "name": name, "student_no": sno})
            for i in triples:
                p, d, o = (r[i] if i < len(r) else None), (r[i + 1] if i + 1 < len(r) else None), (r[i + 2] if i + 2 < len(r) else None)
                if not _s(p) and not _s(o):
                    continue
                off = OFFENCE_ALIASES.get(_s(o).lower(), _s(o) or "Unspecified")
                warnings.append({"student_id": sid, "prefect_name": _s(p) or "Unknown", "date": _date(d), "offence": off})
    return {"sheets": sheets, "students": students, "warnings": warnings}


def save_vwts(parsed, include_warnings: bool, replace: bool):
    with db.tx() as con:
        if replace:
            con.execute("UPDATE students SET active = 0")
        # in bulk: over the network to a hosted database, one round trip per row would take minutes
        con.executemany("""INSERT INTO students(id, class, reg, name, student_no, active) VALUES (?,?,?,?,?,1)
                           ON CONFLICT(id) DO UPDATE SET class=excluded.class, reg=excluded.reg, name=excluded.name,
                           student_no=excluded.student_no, active=1""",
                        [(s["id"], s["class"], s["reg"], s["name"], s["student_no"]) for s in parsed["students"]])
        n_w = 0
        if include_warnings:
            have = {tuple(r) for r in con.execute("SELECT student_id, date, offence, prefect_name FROM warnings")}
            new = []
            for w in parsed["warnings"]:
                key = (w["student_id"], w["date"], w["offence"], w["prefect_name"])
                if key in have:
                    continue
                have.add(key)
                new.append((db.new_id(), w["student_id"], w["offence"], w["date"] or "", w["prefect_name"],
                            "Imported from spreadsheet" + ("" if w["date"] else "; date unclear"), db.now()))
            con.executemany("INSERT INTO warnings(id, student_id, offence, date, prefect_name, note, created_at) VALUES (?,?,?,?,?,?,?)", new)
            n_w = len(new)
    return {"students": len(parsed["students"]), "warnings": n_w}


def _week(v) -> int | None:
    m = re.match(r"\s*week\s*(\d+)", _s(v), re.I)
    return int(m.group(1)) if m else None


def _names(v) -> list[str]:
    """The people in one cell. Line breaks, commas and semicolons separate them, so split before whitespace is tidied (a cell with
    one name per line used to be squashed into a single long name, and nobody in it could be marked)."""
    if v is None or str(v).strip().startswith("="):
        return []
    return [n for part in db.split_names(str(v)) if (n := _s(part)) and len(n) >= 2 and n not in ("/", "-")]


def parse_roster(data: bytes):
    wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
    posts, brk, ic = [], [], {}
    for ws in wb.worksheets:
        title = ws.title.lower()
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        if not rows:
            continue
        if "morning duty ic" in title:
            for r in rows:
                w = _week(r[0] if r else None)
                if w and len(r) > 1 and _names(r[1]):
                    ic[w] = _s(r[1])
        elif "morning duty" in title:
            kind = "pit" if "pit" in title else "rs"
            head = [_s(h) for h in rows[0]]
            week = None
            for r in rows[1:]:
                week = _week(r[0]) or week
                if not week:
                    continue
                for c in range(1, len(r)):
                    loc = head[c] if c < len(head) else ""
                    if not loc:
                        continue
                    loc = re.sub(r"\s*\(.*?people\)\s*", "", loc).strip()
                    for n in _names(r[c]):
                        posts.append({"kind": kind, "week": week, "location": loc, "prefect_name": n})
        elif "break" in title:
            head = [_s(h) for h in rows[0]]
            for r in rows[1:]:
                m = re.match(r"\s*(monday|tuesday|wednesday|thursday|friday)\s*,\s*(\d{4})\s*-\s*(\d{4})", _s(r[0] if r else ""), re.I)
                if not m:
                    continue
                day, slot = m.group(1).title(), f"{m.group(2)}-{m.group(3)}"
                for c in range(1, len(r)):
                    loc = head[c] if c < len(head) else ""
                    for n in _names(r[c]):
                        if re.match(r"(monday|tuesday|wednesday|thursday|friday)", n, re.I):
                            continue
                        brk.append({"day": day, "slot": slot, "location": loc or "Break duty", "prefect_name": n})
    return {"posts": posts, "break": brk, "ic": ic}


def save_roster(parsed):
    with db.tx() as con:
        con.execute("DELETE FROM roster_posts")
        con.execute("DELETE FROM roster_break")
        con.execute("DELETE FROM roster_ic")
        con.executemany("INSERT INTO roster_posts(kind, week, location, prefect_name) VALUES (?,?,?,?)",
                        [(p["kind"], p["week"], p["location"], p["prefect_name"]) for p in parsed["posts"]])
        con.executemany("INSERT INTO roster_break(day, slot, location, prefect_name) VALUES (?,?,?,?)",
                        [(p["day"], p["slot"], p["location"], p["prefect_name"]) for p in parsed["break"]])
        con.executemany("INSERT INTO roster_ic(week, prefect_name) VALUES (?,?)", list(parsed["ic"].items()))
    return {"posts": len(parsed["posts"]), "break": len(parsed["break"]), "ic": len(parsed["ic"])}
