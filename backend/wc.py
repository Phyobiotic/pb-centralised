"""Working committees (Orientation, Elections, ...): prefects join one on top of their standing department.
The allocation sheet has one tab per committee, titled like "WC Allocation: 2027 Orientation (Ivfan)", with the head's
name in brackets and the members' names in column B."""
from __future__ import annotations

import io
import re

from . import db
from .ocr.match import name_sim, norm

SKIP_TABS = ("summary", "full roster")


def parse_csv(data: bytes) -> list[dict]:
    """The same from a CSV with the columns name, working_committee and (optionally) head. A row marked head = yes
    names that committee's head; it can be just a first name, and it is looked up among the logins."""
    import csv
    rows = list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))
    if not rows or not {"name", "working_committee"} <= set(rows[0]):
        raise ValueError("the first row must have the columns name and working_committee")
    byname: dict[str, dict] = {}
    for r in rows:
        nm, wc = " ".join((r.get("name") or "").split()), (r.get("working_committee") or "").strip()
        if not nm or not wc:
            continue
        c = byname.setdefault(wc, {"name": wc, "head": "", "members": []})
        if (r.get("head") or "").strip().lower() in ("yes", "y", "1", "true", "head"):
            c["head"] = nm
        else:
            c["members"].append(nm)
    return [c for c in byname.values() if c["members"] or c["head"]]


def parse(data: bytes, filename: str = "") -> list[dict]:
    """[{name, head, members: [name, ...]}] from the allocation workbook (.xlsx) or the CSV made from it."""
    if filename.lower().endswith(".csv"):
        return parse_csv(data)
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
    out = []
    for ws in wb.worksheets:
        if ws.title.lower().startswith(SKIP_TABS):
            continue
        rows = list(ws.iter_rows(values_only=True))
        if not rows:
            continue
        title = str(rows[0][0] or "")
        m = re.search(r"\(([^()]+)\)\s*$", title)
        members = []
        for r in rows[1:]:
            v = r[1] if len(r) > 1 else None
            if isinstance(v, str) and v.strip() and v.strip().lower() not in ("member name", "name"):
                members.append(" ".join(v.split()))
        if members:
            out.append({"name": ws.title.strip(), "head": m.group(1).strip() if m else "", "members": members})
    return out


def _find(users, text, floor=0.85, margin=0.04):
    """The one user this name is, or None when it is unclear."""
    scored = sorted(((name_sim(text, u["name"]), u) for u in users), key=lambda t: -t[0])
    if not scored or scored[0][0] < floor:
        return None
    if len(scored) > 1 and scored[0][0] - scored[1][0] < margin:
        return None
    return scored[0][1]


def _find_head(users, head):
    toks = norm(head).split()
    hits = [u for u in users if toks and all(t in norm(u["name"]).split() for t in toks)]
    return hits[0] if len(hits) == 1 else None


def apply(con, committees: list[dict]) -> dict:
    """Replace the working committees and everyone's membership with this allocation. Names are matched to logins the way
    slip names are: spelling slips and word order don't matter. Returns what matched and what didn't."""
    users = db.rows(con.execute("SELECT id, name FROM users WHERE active = 1 AND role != 'teacher'"))
    con.execute("UPDATE users SET wc = NULL")
    con.execute("DELETE FROM working_committees")
    report = {"committees": [], "unmatched": [], "heads_unclear": []}
    for c in committees:
        con.execute("INSERT INTO working_committees(name, head) VALUES (?, ?) ON CONFLICT (name) DO UPDATE SET head = excluded.head", (c["name"], c["head"]))
        done = 0
        member_users = []
        for nm in c["members"]:
            u = _find(users, nm)
            if not u:
                report["unmatched"].append({"name": nm, "committee": c["name"]})
                continue
            con.execute("UPDATE users SET wc = ? WHERE id = ?", (c["name"], u["id"]))
            member_users.append(u)
            done += 1
        if c["head"]:
            h = _find_head(member_users, c["head"]) or _find_head(users, c["head"])
            if h:
                row = db.one(con.execute("SELECT position FROM users WHERE id = ?", (h["id"],)))
                pos = (row or {}).get("position") or ""
                if not re.search(r"\bwc\s*(chair|sec)", pos.lower()):         # the head is written into their position, which is what gives them the right to post
                    pos = (pos + ", " if pos else "") + "WC Chair"
                con.execute("UPDATE users SET wc = ?, position = ? WHERE id = ?", (c["name"], pos, h["id"]))
            else:
                report["heads_unclear"].append({"head": c["head"], "committee": c["name"]})
        report["committees"].append({"name": c["name"], "head": c["head"], "members": done, "of": len(c["members"])})
    return report
