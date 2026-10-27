"""RIPB Hub web server: JSON API under /api, the site itself from /frontend.

Run:  python -m backend.serve      (or run.bat)
"""
from __future__ import annotations

import asyncio
import contextlib
import csv
import io
import json
import logging
import os
import re
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.middleware.gzip import GZipMiddleware
from starlette.staticfiles import StaticFiles

from . import auth, config, db, importers, mailer, terms, vwts
from .auth import MANAGERS, VWTS_ALL, require

log = logging.getLogger("pb")
FRONTEND = config.ROOT / "frontend"
_READ_LOCK = asyncio.Lock()
MAX_UPLOAD = 15 * 1024 * 1024
SLIP_TYPES = ["Attire", "Hair", "Electronics Usage", "Others"]
STATUSES = ["Awaiting slip", "Submitted", "Under review", "Processed", "Rejected"]
OPEN = ("Submitted", "Under review")   # waiting on a teacher


def err(msg, code=400):
    return JSONResponse({"error": msg}, status_code=code)


async def body(request: Request) -> dict:
    try:
        data = await request.json()
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def s(v, n=500) -> str:
    return str(v or "").strip()[:n]


def who(st: dict | None) -> str:
    return f"{st['name']} ({st['reg']}) {st['class']}" if st else "Unknown student"


def student(con, sid):
    return db.one(con.execute("SELECT * FROM students WHERE id = ?", (sid,)))


def site_url(request: Request) -> str:
    return str(request.base_url).rstrip("/")


# ---------------- public ----------------

async def public_home(request: Request):
    today = date.today().isoformat()
    signed_in = auth.current_user(request) is not None
    with db.tx() as con:
        news = _news_visible(con, auth.current_user(request), 5)
        q = "SELECT * FROM events WHERE date >= ? AND scope = 'board'" + ("" if signed_in else " AND public = 1") + " ORDER BY date LIMIT 50"
        events = db.rows(con.execute(q, (today,)))
    return JSONResponse({"news": news, "events": events})


# ---------------- auth ----------------

async def login(request: Request):
    b = await body(request)
    email, pw = s(b.get("email"), 200).lower(), str(b.get("password") or "")
    if auth.too_many_attempts(email):
        return err("Too many attempts. Wait 15 minutes and try again.", 429)
    with db.tx() as con:
        u = db.one(con.execute("SELECT * FROM users WHERE email = ? AND active = 1", (email,)))
    if not u or not auth.verify_password(pw, u["password_hash"]):
        auth.record_fail(email)
        return err("That email and password don't match.", 401)
    request.session.clear()
    request.session["uid"] = u["id"]
    return JSONResponse({"ok": True})


async def logout(request: Request):
    request.session.clear()
    return JSONResponse({"ok": True})


async def me(request: Request):
    u = auth.current_user(request)
    return JSONResponse({"user": u})


@require()
async def change_password(request: Request):
    b = await body(request)
    u = request.state.user
    with db.tx() as con:
        row = db.one(con.execute("SELECT password_hash FROM users WHERE id = ?", (u["id"],)))
        if not auth.verify_password(str(b.get("current") or ""), row["password_hash"]):
            return err("Your current password is wrong.")
        new = str(b.get("new") or "")
        if p := auth.password_problem(new):
            return err(p)
        con.execute("UPDATE users SET password_hash = ?, must_change_password = 0 WHERE id = ?", (auth.hash_password(new), u["id"]))
    auth.forget_users()
    return JSONResponse({"ok": True})


# ---------------- dashboard ----------------

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _term_start(con) -> date | None:
    """The Monday of week 1 set by hand in Admin: only used for years the term calendar (terms.py) doesn't list."""
    v = db.settings(con).get("term_start") or ""
    try:
        d = date.fromisoformat(v)
        return d - timedelta(days=d.weekday())        # always count weeks from a Monday
    except ValueError:
        return None


def _roster_terms(st: dict) -> set:
    """The terms the loaded roster is used for, e.g. {'2026 Term 3', '2026 Term 4'} (a roster is often reused). Empty = any term."""
    got = {x.strip() for x in (st.get("roster_term") or "").split(",") if x.strip()}
    if got:
        return got
    try:
        hit = terms.term_of(date.fromisoformat(st.get("term_start") or ""), upcoming=True)
    except ValueError:
        return set()
    return {hit[0]} if hit else set()


def week_fn(con):
    """A function date -> the roster week number on that date, or None. Weeks restart each term; school holidays,
    and terms the loaded roster isn't used for, have none."""
    st = db.settings(con)
    rt, legacy = _roster_terms(st), _term_start(con)

    def f(d: date):
        hit = terms.week_of(d)
        if hit:
            return hit[2] if (not rt or hit[0] in rt) else None
        if legacy and d >= legacy and not terms.covers(d.year):
            return (d - legacy).days // 7 + 1
        return None
    return f


def term_week(con, d: date) -> int | None:
    """The school week for display ('Week 5'), whatever roster is loaded."""
    hit = terms.week_of(d)
    if hit:
        return hit[2]
    t = _term_start(con)
    return (d - t).days // 7 + 1 if t and d >= t and not terms.covers(d.year) else None


def _slot_time(slot: str) -> str:
    """'0900-0920' -> '9:00–9:20'; anything else is shown as written."""
    m = re.fullmatch(r"\s*(\d{1,2}):?(\d{2})\s*[-–]\s*(\d{1,2}):?(\d{2})\s*", slot or "")
    return f"{int(m[1])}:{m[2]}–{int(m[3])}:{m[4]}" if m else (slot or "")


def my_duties(con, u: dict, start: date, end: date) -> dict:
    """The signed-in prefect's duties on each school day from start to end (inclusive), as real dates.
    Morning duty and duty IC are by roster week, so they need the term start; break duty repeats every
    week on its weekday, limited to the roster's weeks when the term start is known."""
    from .ocr.match import name_sim
    mine = lambda n: name_sim(n, u["name"]) >= 0.88 or name_sim(u["name"], n) >= 0.88
    posts = [p for p in db.rows(con.execute("SELECT kind, week, location, prefect_name FROM roster_posts")) if mine(p["prefect_name"])]
    ics = [i for i in db.rows(con.execute("SELECT week, prefect_name FROM roster_ic")) if mine(i["prefect_name"])]
    brk = [x for x in db.rows(con.execute("SELECT day, slot, location, prefect_name FROM roster_break")) if mine(x["prefect_name"])]
    weeks = [r[0] for r in con.execute("SELECT week FROM roster_posts UNION SELECT week FROM roster_ic")]
    last_week = max(weeks) if weeks else None
    wkf = week_fn(con)                # read once: asking the database for it on every day cost a round trip each
    known = terms.covers(start.year) or _term_start(con) is not None
    out = []
    d = start
    while d <= end:
        if d.weekday() < 5:
            wk = wkf(d)
            if known and wk is not None and (last_week is None or wk <= last_week):
                for p in posts:
                    if p["week"] == wk:
                        out.append({"date": d.isoformat(), "time": "Morning", "sort": "0", "duty": "RS morning duty" if p["kind"] == "rs" else "PIT morning duty", "where": p["location"]})
                for i in ics:
                    if i["week"] == wk:
                        out.append({"date": d.isoformat(), "time": "Morning", "sort": "0", "duty": "Morning duty IC", "where": "All posts"})
            if not known or (wk is not None and (last_week is None or wk <= last_week)):
                for x in brk:
                    if x["day"] == DAYS[d.weekday()]:
                        out.append({"date": d.isoformat(), "time": _slot_time(x["slot"]), "sort": x["slot"], "duty": "Break duty", "where": x["location"]})
        d += timedelta(days=1)
    out.sort(key=lambda r: (r["date"], r["sort"]))
    for r in out:
        r.pop("sort")
        if r["where"].strip().lower() == r["duty"].lower():   # some roster rows name the post "Break duty"
            r["where"] = ""
    return {"duties": out, "needs_term_start": not (terms.covers(date.today().year) or _term_start(con) is not None) and bool(posts or ics), "on_roster": bool(posts or ics or brk)}


def _audience_sql(u: dict) -> tuple[str, list]:
    """SQL (starting with OR) and its arguments for the department and working-committee posts this person can see."""
    vd, vw = auth.visible_depts(u), auth.visible_wcs(u)
    sql, args = "", []
    for scope, names in (("dept", vd), ("wc", vw)):
        if names:
            sql += f" OR (scope = '{scope}' AND dept IN ({','.join('?' * len(names))}))"
            args += names
    return sql, args


def _news_visible(con, u: dict | None, limit: int) -> list[dict]:
    """Announcements this person may see: the whole board's, their department's (or their branch's), and their own."""
    q = "SELECT * FROM news WHERE scope = 'board'"
    args: list = []
    if u:
        more, extra = _audience_sql(u)
        q += " OR owner_id = ?" + more
        args += [u["id"]] + extra
    return db.rows(con.execute(q + " ORDER BY date DESC, id DESC LIMIT ?", args + [limit]))


def _events_between(con, start: str, end: str, u: dict | None) -> list[dict]:
    """Events in a date range that this person may see: board events, their department's, and their own."""
    q = "SELECT * FROM events WHERE date <= ? AND COALESCE(NULLIF(end_date, ''), date) >= ?"
    args = [end, start]
    if u is None:
        q += " AND scope = 'board' AND public = 1"
    else:
        more, extra = _audience_sql(u)
        q += " AND (scope = 'board' OR (scope = 'me' AND owner_id = ?)" + more + ")"
        args += [u["id"]] + extra
    return db.rows(con.execute(q + " ORDER BY date, COALESCE(time, '')", args))


@require()
async def dashboard(request: Request):
    u = request.state.user
    t = date.today()
    with db.tx() as con:
        out = {"today": t.isoformat(), "week": term_week(con, t)}
        if u["role"] != "teacher":
            out.update(my_duties(con, u, t, t + timedelta(days=13)))
            out["my_slips"] = db.rows(con.execute(   # this prefect's recent bookings and where each one is
                """SELECT b.id, b.offence, b.type, b.status, b.date, b.notes, b.reviewed_at, s.name, s.class, s.reg FROM bookings b
                   JOIN students s ON s.id = b.student_id WHERE b.prefect_id = ? AND b.status != 'Awaiting slip'
                   AND (b.status IN ('Submitted','Under review') OR b.updated_at >= ?) ORDER BY b.updated_at DESC LIMIT 6""",
                (u["id"], (t - timedelta(days=21)).isoformat())))
            out["my_awaiting_slip"] = db.rows(con.execute(
                """SELECT b.id, b.offence, b.status, s.name, s.class, s.reg FROM bookings b JOIN students s ON s.id = b.student_id
                   WHERE b.prefect_id = ? AND b.status = 'Awaiting slip' ORDER BY b.created_at DESC""", (u["id"],)))
        out["events"] = _events_between(con, t.isoformat(), (t + timedelta(days=20)).isoformat(), u)[:6]
        out["news"] = _news_visible(con, u, 3)
        if u["role"] == "teacher":   # the processing queue is for teachers only
            out["to_process"] = db.rows(con.execute(
                """SELECT b.id, b.offence, b.type, b.status, b.date, s.name, s.class, s.reg FROM bookings b
                   JOIN students s ON s.id = b.student_id WHERE b.status IN ('Submitted','Under review')
                   ORDER BY b.created_at LIMIT 30"""))
        if u["role"] in ("standards", "teacher"):   # who is one warning from a booking
            st = db.settings(con)
            # two queries for everyone, not two per student: the database can be far away, and every query costs a round trip
            by_student: dict = {}
            for w in con.execute("SELECT * FROM warnings WHERE booking_id IS NULL AND voided = 0 ORDER BY date, created_at"):
                by_student.setdefault(w["student_id"], []).append(dict(w))
            near = []
            if by_student:
                studs = {r["id"]: dict(r) for r in con.execute("SELECT * FROM students")}
                for sid, ws in by_student.items():
                    lv = vwts.level(ws, st["vwts_rule"])
                    if lv["level"] >= 2 and sid in studs:
                        near.append({**studs[sid], **lv})
            out["final_warnings"] = near[:20]
    return JSONResponse(out)


async def calendar(request: Request):
    """Events (and, when signed in, your duties) between ?from= and ?to= (YYYY-MM-DD)."""
    u = auth.current_user(request)
    a, b = request.query_params.get("from", ""), request.query_params.get("to", "")
    try:
        da, dbb = date.fromisoformat(a), date.fromisoformat(b)
    except ValueError:
        return err("Give from and to dates.")
    if dbb < da or (dbb - da).days > 62:
        return err("Ask for up to two months at a time.")
    with db.tx() as con:
        out = {"events": _events_between(con, a, b, u), "duties": []}
        if u and u["role"] != "teacher":
            out["duties"] = my_duties(con, u, da, dbb)["duties"]
    return JSONResponse(out)


# ---------------- students ----------------

@require()
async def students_search(request: Request):
    q = s(request.query_params.get("q"), 80)
    with db.tx() as con:
        rule = db.settings(con)["vwts_rule"]
        m = re.fullmatch(r"([1-6][A-Za-z])\s*(\d{1,2})?", q)
        if m:
            args = [m.group(1).upper()]
            sql = "SELECT * FROM students WHERE active = 1 AND class = ?"
            if m.group(2):
                sql += " AND reg = ?"
                args.append(int(m.group(2)))
            res = db.rows(con.execute(sql + " ORDER BY reg LIMIT 40", args))
        elif len(q) >= 2:
            res = db.rows(con.execute("SELECT * FROM students WHERE active = 1 AND LOWER(name) LIKE ? ORDER BY class, reg LIMIT 25", (f"%{q.lower()}%",)))
            if not res:  # fuzzy fallback for misspellings
                from .ocr.match import name_sim
                allst = db.rows(con.execute("SELECT * FROM students WHERE active = 1"))
                res = [x for _, x in sorted(((name_sim(q, x["name"]), x) for x in allst), key=lambda t: -t[0]) if _ > 0.7][:15]
        else:
            res = []
        if res:     # everyone's active warnings in one query, not one query per student
            marks = ",".join("?" * len(res))
            ws: dict = {}
            for w in con.execute(f"SELECT * FROM warnings WHERE booking_id IS NULL AND voided = 0 AND student_id IN ({marks}) ORDER BY date, created_at",
                                 [r["id"] for r in res]):
                ws.setdefault(w["student_id"], []).append(dict(w))
            for r in res:
                r.update(vwts.level(ws.get(r["id"], []), rule))
    return JSONResponse({"students": res})


@require()
async def student_detail(request: Request):
    sid = request.path_params["sid"]
    u = request.state.user
    with db.tx() as con:
        stu = student(con, sid)
        if not stu:
            return err("Student not found.", 404)
        rule = db.settings(con)["vwts_rule"]
        stu.update(vwts.level(vwts.active(con, sid), rule))
        ws = db.rows(con.execute("SELECT id, offence, date, prefect_name, location, note, booking_id FROM warnings WHERE student_id = ? AND voided = 0 ORDER BY date", (sid,)))
        bq = "SELECT id, source, offence, type, date, status, prefect_name FROM bookings WHERE student_id = ?"
        args = [sid]
        if u["role"] != "teacher":
            bq += " AND prefect_id = ?"
            args.append(u["id"])
        bs = db.rows(con.execute(bq + " ORDER BY date DESC", args))
    return JSONResponse({"student": stu, "warnings": ws, "bookings": bs})


@require(*VWTS_ALL)
async def classes_tree(request: Request):
    """Every active student with their counts and current VWTS level (the Students table), plus
    level -> class -> students (the older tree view)."""
    with db.tx() as con:
        rows = db.rows(con.execute("""
            SELECT s.id, s.class, s.reg, s.name,
              (SELECT COUNT(*) FROM warnings w WHERE w.student_id = s.id AND w.voided = 0) AS warnings,
              (SELECT COUNT(*) FROM bookings b WHERE b.student_id = s.id) AS bookings,
              (SELECT MAX(d) FROM (SELECT MAX(date) AS d FROM warnings w WHERE w.student_id = s.id AND w.voided = 0
                                   UNION ALL SELECT MAX(date) FROM bookings b WHERE b.student_id = s.id)) AS last_date
            FROM students s WHERE s.active = 1 ORDER BY s.class, s.reg"""))
        rule = db.settings(con)["vwts_rule"]
        active = {}
        for w in db.rows(con.execute("SELECT student_id, offence, date, created_at FROM warnings WHERE booking_id IS NULL AND voided = 0 ORDER BY date, created_at")):
            active.setdefault(w["student_id"], []).append(w)
    for r in rows:
        lv = vwts.level(active.get(r["id"], []), rule)
        r["level"], r["level_offence"] = lv["level"], lv["offence"]
    tree = {}
    for r in rows:
        tree.setdefault(r["class"][0], {}).setdefault(r["class"], []).append(r)
    return JSONResponse({"tree": tree, "students": rows})


# ---------------- VWTS ----------------

@require()
async def warnings_list(request: Request):
    u = request.state.user
    mine = request.query_params.get("mine") == "1" or u["role"] not in VWTS_ALL
    with db.tx() as con:
        sql = """SELECT w.*, s.name, s.class, s.reg FROM warnings w JOIN students s ON s.id = w.student_id
                 WHERE w.voided = 0""" + (" AND w.prefect_id = ?" if mine else "") + " ORDER BY w.date DESC, w.created_at DESC LIMIT 500"
        res = db.rows(con.execute(sql, (u["id"],) if mine else ()))
    return JSONResponse({"warnings": res})


@require()
async def warnings_preview(request: Request):
    sid, off = request.query_params.get("student_id"), request.query_params.get("offence")
    with db.tx() as con:
        st = db.settings(con)
        return JSONResponse({"after": vwts.level(vwts.active(con, sid), st["vwts_rule"], off), "rule": st["vwts_rule"]})


@require("prefect", "exco")
async def warnings_create(request: Request):
    b = await body(request)
    u = request.state.user
    with db.tx() as con:
        st = db.settings(con)
        offences = st["offences"].split("|")
        stu = student(con, s(b.get("student_id"), 60))
        off = s(b.get("offence"), 60)
        if not stu:
            return err("Pick a student from the name list.")
        if off not in offences:
            return err("Pick an offence from the list.")
        d = s(b.get("date"), 10) or date.today().isoformat()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
            return err("Date must be YYYY-MM-DD.")
        act = vwts.active(con, stu["id"])
        after = vwts.level(act, st["vwts_rule"], off)
        wid = db.new_id()
        con.execute("""INSERT INTO warnings(id, student_id, offence, date, prefect_id, prefect_name, location, note, created_at)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                    (wid, stu["id"], off, d, u["id"], u["name"], s(b.get("location"), 120), s(b.get("note"), 300), db.now()))
        booking = None
        if after["level"] >= 3:
            used = vwts.counted_in_booking(act, st["vwts_rule"], off) + [{"id": wid, "offence": off, "date": d, "prefect_name": u["name"]}]
            bid = db.new_id()
            details = "\n".join(f"{w['date']} {w['offence']} (by {w['prefect_name']})" for w in used)
            con.execute("""INSERT INTO bookings(id, source, student_id, offence, type, details, location, date, prefect_id, prefect_name,
                           status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (bid, "vwts", stu["id"], f"3rd warning for {off}" if st["vwts_rule"] == "same" else "3rd warning",
                         vwts.SLIP_TYPE.get(off, "Others"), details, s(b.get("location"), 120), d, u["id"], u["name"],
                         "Awaiting slip", db.now(), db.now()))
            con.executemany("UPDATE warnings SET booking_id = ? WHERE id = ?", [(bid, w["id"]) for w in used])
            mailer.queue(con, st["teacher_ic_email"], f"VWTS booking: {who(stu)} · 3rd warning for {off}",
                         f"{who(stu)} has reached 3 warnings{' for ' + off if st['vwts_rule'] == 'same' else ''}, so a booking was created.\n\n"
                         f"Warnings:\n{details}\n\nA prefect needs to issue a booking slip for signing.\nReview: {site_url(request)}/#records", "vwts")
            booking = {"id": bid}
    return JSONResponse({"warning_id": wid, "level": after, "booking": booking})


@require(*MANAGERS)
async def warnings_void(request: Request):
    wid = request.path_params["wid"]
    with db.tx() as con:
        w = db.one(con.execute("SELECT * FROM warnings WHERE id = ?", (wid,)))
        if not w:
            return err("Warning not found.", 404)
        if w["booking_id"]:
            return err("This warning is already part of a booking.")
        con.execute("UPDATE warnings SET voided = 1 WHERE id = ?", (wid,))
    return JSONResponse({"ok": True})


# ---------------- booking slips ----------------

async def _publish():
    """Serverless: save new photos and training crops to the bucket before answering, because nothing is kept on disk afterwards."""
    if config.SERVERLESS:
        await run_in_threadpool(persist.sync_once)


def _save_upload(data: bytes, name: str) -> str:
    p = config.UPLOAD_DIR / name
    p.write_bytes(data)
    return p.name


@require("prefect", "exco")
async def slip_read(request: Request):
    """Analyse slip photos with the CV pipeline. Returns suggestions; nothing is booked yet."""
    form = await request.form(max_part_size=MAX_UPLOAD)
    front, back = form.get("front"), form.get("back")
    if not front or not hasattr(front, "read"):
        return err("Add a photo of the front of the slip.")
    fb = await front.read()
    bb = await back.read() if back and hasattr(back, "read") else None
    if len(fb) > MAX_UPLOAD or (bb and len(bb) > MAX_UPLOAD):
        return err("Photos must be under 15 MB.")
    with db.tx() as con:
        students = db.rows(con.execute("SELECT id, name, class, reg FROM students WHERE active = 1"))
        context = _speller_context(con)
    from .ocr.pipeline import analyze
    try:
        async with _READ_LOCK:          # one slip at a time: two reads at once would need twice the memory of a small host
            reading = await run_in_threadpool(analyze, fb, bb, students, context)
    except ValueError as e:
        return err(str(e))
    rid = db.new_id()
    crops = {k: v for k, v in reading.crops.items() if v is not None}
    np.savez_compressed(config.UPLOAD_DIR / f"{rid}_crops.npz", **crops)
    front_name = _save_upload(fb, f"{rid}_front.jpg")
    back_name = _save_upload(bb, f"{rid}_back.jpg") if bb else None
    await _publish()
    with db.tx() as con:
        con.execute("INSERT INTO slip_reads(id, user_id, created_at, front_path, back_path, crops_path, reading_json) VALUES (?,?,?,?,?,?,?)",
                    (rid, request.state.user["id"], db.now(), front_name, back_name, f"{rid}_crops.npz",
                     json.dumps({k: v for k, v in reading.public().items() if k != "previews"})))
    _save_lines(rid, reading.lines)
    await _publish()
    out = reading.public()
    out["read_id"] = rid
    return JSONResponse(out)


def _save_lines(rid: str, lines: dict):
    """Keep every clean line image with what the reader read, for the 'Teach the reader' page and training."""
    from .ocr import dataset
    try:
        with db.tx() as con:
            for field, items in lines.items():
                for i, (img, fixed, raw) in enumerate(items):
                    lid = db.new_id()
                    dataset.save_line(f"{lid}.png", img)
                    con.execute("INSERT INTO ocr_lines(id, read_id, field, idx, file, guess, fixed, status, split, created_at, updated_at)"
                                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                                (lid, rid, field, i, f"{lid}.png", raw or "", fixed or "", "new", dataset.split_for(lid), db.now(), db.now()))
    except Exception as e:   # training data is a bonus: never break a slip read over it
        log.warning("couldn't save line images: %s", e)


def _label_lines(con, rid: str, bid: str, confirmed: dict):
    """Give the slip's line images the text the prefect confirmed (status 'auto': good enough to train on,
    not checked by exco). Names aren't labelled here: the name list spells them differently from the slip."""
    from .ocr import dataset
    rows = db.rows(con.execute("SELECT id, field, idx, COALESCE(NULLIF(fixed, ''), guess) AS guess, status FROM ocr_lines"
                               " WHERE read_id = ? ORDER BY field, idx", (rid,)))
    for field in ("location", "offence", "details"):
        mine = [r for r in rows if r["field"] == field]
        text = (confirmed.get(field) or "").strip()
        if not mine or not text:
            continue
        conf = [l.strip() for l in text.split("\n") if l.strip()]
        # Only when the typed text plausibly is what the line shows (a prefect may type a shorter offence,
        # or pick a known one): a wrong label teaches the reader wrong, an unsure line goes to exco instead.
        labels = dataset.match_lines([r["guess"] or "" for r in mine], conf)
        for r, label in zip(mine, labels):
            if label and r["status"] != "verified":
                con.execute("UPDATE ocr_lines SET text = ?, status = 'auto', booking_id = ?, updated_at = ? WHERE id = ?",
                            (label, bid, db.now(), r["id"]))


def _speller_context(con) -> dict:
    """What prefects have written before, so the slip reader prefers those words and offences."""
    rows = db.rows(con.execute("SELECT offence, details, location FROM bookings WHERE status != 'Rejected' "
                               "ORDER BY created_at DESC LIMIT 3000"))
    texts = [r[k] for r in rows for k in ("offence", "location") if r[k]]   # fields that repeat
    free = [r["details"] for r in rows if r["details"]]                       # free text: words only
    offences = [r["offence"] for r in rows if r["offence"] and len(r["offence"]) <= 120]
    # the board's common phrases: offered first, and their words preferred (counted 3x, as if often booked)
    phrases = [p.strip() for p in (db.settings(con).get("phrases") or "").splitlines() if p.strip()]
    return {"texts": texts + phrases * 3, "free_texts": free, "offences": phrases + offences}


def _learn_from(rid: str, bid: str, confirmed: dict):
    """Save field crops + the text the prefect confirmed as OCR training data."""
    from .ocr import dataset
    p = config.UPLOAD_DIR / f"{rid}_crops.npz"
    if not persist.fetch(f"uploads/{p.name}"):
        return
    crops = np.load(p)
    for field, text in confirmed.items():
        if field in crops.files and text:
            try:
                dataset.save_example(bid, field, crops[field].astype(np.uint8), str(text))
            except Exception as e:
                log.warning("dataset save failed for %s: %s", field, e)


@require("prefect", "exco")
async def bookings_create(request: Request):
    b = await body(request)
    u = request.state.user
    with db.tx() as con:
        stu = student(con, s(b.get("student_id"), 60))
        if not stu:
            return err("Pick the offender from the name list.")
        typ = s(b.get("type"), 40)
        if typ not in SLIP_TYPES:
            return err("Pick the offence type.")
        rid = s(b.get("read_id"), 40)
        read = db.one(con.execute("SELECT * FROM slip_reads WHERE id = ? AND user_id = ?", (rid, u["id"]))) if rid else None
        sig = json.loads(read["reading_json"]).get("signature", {}) if read else {}
        if read and not sig.get("present") and not b.get("signature_override"):
            return err("No signature found on the slip. Get it signed, or tick that you've checked it is signed.")
        fields = dict(offence=s(b.get("offence")), type=typ, details=s(b.get("details"), 3000), location=s(b.get("location"), 200),
                      date=s(b.get("date"), 10), time=s(b.get("time"), 10), witness=s(b.get("witness"), 200))
        attach = s(b.get("attach_to"), 40)
        if attach:  # signed slip for a booking that VWTS created
            bk = db.one(con.execute("SELECT * FROM bookings WHERE id = ? AND status = 'Awaiting slip'", (attach,)))
            if not bk or bk["student_id"] != stu["id"]:
                return err("That booking isn't waiting for a slip for this student.")
            bid = attach
            con.execute("""UPDATE bookings SET offence=COALESCE(NULLIF(?,''),offence), type=?, details=COALESCE(NULLIF(?,''),details),
                           location=?, date=COALESCE(NULLIF(?,''),date), time=?, witness=?, signature_present=?, signature_ink=?,
                           front_path=?, back_path=?, ocr_json=?, status='Submitted', updated_at=? WHERE id=?""",
                        (fields["offence"], typ, fields["details"], fields["location"], fields["date"], fields["time"], fields["witness"],
                         1 if sig.get("present") else (0 if read else None), sig.get("ink_ratio"),
                         read["front_path"] if read else None, read["back_path"] if read else None,
                         read["reading_json"] if read else None, db.now(), bid))
        else:
            bid = db.new_id()
            con.execute("""INSERT INTO bookings(id, source, student_id, offence, type, details, location, date, time, prefect_id, prefect_name,
                           witness, signature_present, signature_ink, front_path, back_path, ocr_json, status, created_at, updated_at)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (bid, "slip", stu["id"], fields["offence"], typ, fields["details"], fields["location"], fields["date"] or date.today().isoformat(),
                         fields["time"], u["id"], u["name"], fields["witness"], 1 if sig.get("present") else (0 if read else None),
                         sig.get("ink_ratio"), read["front_path"] if read else None, read["back_path"] if read else None,
                         read["reading_json"] if read else None, "Submitted", db.now(), db.now()))
        st = db.settings(con)
        mailer.queue(con, st["teacher_ic_email"], f"New booking: {who(stu)} · {typ}",
                     f"{who(stu)} was booked by {u['name']}" + (f" ({u['reg']}) {u['class']}" if u.get("class") else "") + ".\n\n"
                     f"Offence: {fields['offence'] or '-'}\nType: {typ}\nWhere / when: {fields['location'] or '-'}, {fields['date']} {fields['time']}\n"
                     f"Witness: {fields['witness'] or 'none'}\nSignature on slip: {'yes' if sig.get('present') else ('NOT FOUND, prefect confirmed' if read else 'no photo')}\n\n"
                     f"Details:\n{fields['details'] or '-'}\n\nReview: {site_url(request)}/#records", "booking")
        if read:
            con.execute("DELETE FROM slip_reads WHERE id = ?", (rid,))
    if read:
        conf = {k: b.get(k) for k in ("offender_name", "offender_reg", "offender_class", "prefect_name", "prefect_reg", "prefect_class",
                                      "witness_name", "witness_reg", "witness_class")}
        conf.update(offender_name=stu["name"], offender_reg=stu["reg"], offender_class=stu["class"],
                    location=fields["location"], offence=fields["offence"], details=fields["details"],
                    date=b.get("date_as_written") or "", time=b.get("time_as_written") or "")
        if u.get("name"):
            conf.setdefault("prefect_name", u["name"])
        await run_in_threadpool(_learn_from, rid, bid, conf)
        try:
            with db.tx() as con:
                _label_lines(con, rid, bid, conf)
        except Exception as e:
            log.warning("couldn't label line images: %s", e)
        (config.UPLOAD_DIR / f"{rid}_crops.npz").unlink(missing_ok=True)
        await _publish()
    return JSONResponse({"id": bid})


def _booking_visible(u, b) -> bool:
    return auth.power(u) == "teacher" or b["prefect_id"] == u["id"]


@require()
async def bookings_list(request: Request):
    u = request.state.user
    status = request.query_params.get("status")
    with db.tx() as con:
        sql = """SELECT b.id, b.source, b.offence, b.type, b.date, b.time, b.status, b.prefect_name, b.prefect_id,
                 b.signature_present, b.go_date, b.created_at, b.reviewed_at, s.id AS student_id, s.name, s.class, s.reg
                 FROM bookings b JOIN students s ON s.id = b.student_id WHERE 1=1"""
        args = []
        if u["role"] != "teacher" and not (auth.power(u) == "teacher" and request.query_params.get("all") == "1"):   # an admin sees every slip on the Slips page, their own elsewhere
            sql += " AND b.prefect_id = ?"
            args.append(u["id"])
        if status in STATUSES:
            sql += " AND b.status = ?"
            args.append(status)
        res = db.rows(con.execute(sql + " ORDER BY b.created_at DESC LIMIT 500", args))
    return JSONResponse({"bookings": res})


@require()
async def booking_detail(request: Request):
    u = request.state.user
    with db.tx() as con:
        b = db.one(con.execute("""SELECT b.*, s.name, s.class, s.reg, s.student_no, r.name AS reviewer FROM bookings b
                                  JOIN students s ON s.id = b.student_id LEFT JOIN users r ON r.id = b.reviewed_by
                                  WHERE b.id = ?""", (request.path_params["bid"],)))
        if b and auth.power(u) == "teacher" and b["status"] == "Submitted":   # a teacher opening it starts the review
            con.execute("UPDATE bookings SET status = 'Under review', reviewed_by = ?, reviewed_at = ?, updated_at = ? WHERE id = ?",
                        (u["id"], db.now(), db.now(), b["id"]))
            b.update(status="Under review", reviewer=u["name"], reviewed_at=db.now())
    if not b or not _booking_visible(u, b):
        return err("Booking not found.", 404)
    b.pop("ocr_json", None)
    b["has_front"], b["has_back"] = bool(b.pop("front_path")), bool(b.pop("back_path"))
    return JSONResponse({"booking": b, "can_process": auth.power(u) == "teacher"})


@require()
async def booking_photo(request: Request):
    u = request.state.user
    side = request.path_params["side"]
    with db.tx() as con:
        b = db.one(con.execute("SELECT prefect_id, front_path, back_path FROM bookings WHERE id = ?", (request.path_params["bid"],)))
    if not b or not _booking_visible(u, b) or side not in ("front", "back") or not b[f"{side}_path"]:
        return err("Photo not found.", 404)
    if not persist.fetch(f"uploads/{b[f'{side}_path']}"):
        return err("Photo not found.", 404)
    return FileResponse(config.UPLOAD_DIR / b[f"{side}_path"], media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


@require("teacher")
async def booking_update(request: Request):
    """Teacher processing: status, report-to-GO date, notes."""
    b = await body(request)
    bid = request.path_params["bid"]
    status = s(b.get("status"), 20)
    if status and status not in STATUSES:
        return err("Unknown status.")
    go = s(b.get("go_date"), 10)
    if go and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", go):
        return err("Report-to-GO date must be YYYY-MM-DD.")
    with db.tx() as con:
        cur = db.one(con.execute("SELECT * FROM bookings WHERE id = ?", (bid,)))
        if not cur:
            return err("Booking not found.", 404)
        new = status or cur["status"]
        if new == "Rejected" and not s(b.get("notes")):
            return err("Say why it's rejected, so the prefect knows what to fix.")
        con.execute("UPDATE bookings SET status=?, go_date=?, notes=?, reviewed_by=?, reviewed_at=?, updated_at=? WHERE id=?",
                    (new, go or None, s(b.get("notes"), 2000), request.state.user["id"],
                     db.now() if new != cur["status"] else cur["reviewed_at"], db.now(), bid))
    return JSONResponse({"ok": True})


@require("teacher")
async def bookings_csv(request: Request):
    with db.tx() as con:
        rows = db.rows(con.execute("""SELECT b.date, s.class, s.reg, s.name, s.student_no, b.offence, b.type, b.details, b.location, b.time,
                                      b.prefect_name, b.witness, b.signature_present, b.source, b.status, b.go_date, b.notes
                                      FROM bookings b JOIN students s ON s.id = b.student_id ORDER BY b.date DESC"""))
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Date", "Class", "Reg No.", "Name", "Student ID", "Offence", "Type", "Details", "Location", "Time", "Prefect",
                "Witness", "Signed", "Source", "Status", "Report to GO on", "Notes"])
    for r in rows:
        r["signature_present"] = {1: "Yes", 0: "No"}.get(r["signature_present"], "")
        w.writerow(list(r.values()))
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="ripb-bookings-{date.today()}.csv"'})


# ---------------- rosters ----------------

@require()
async def rosters(request: Request):
    u = request.state.user
    from .ocr.match import name_sim
    with db.tx() as con:
        posts = db.rows(con.execute("SELECT kind, week, location, prefect_name FROM roster_posts ORDER BY kind, week, id"))
        brk = db.rows(con.execute("SELECT day, slot, location, prefect_name FROM roster_break ORDER BY id"))
        ic = db.rows(con.execute("SELECT week, prefect_name FROM roster_ic ORDER BY week"))
    mine_fn = lambda n: name_sim(n, u["name"]) >= 0.88 or name_sim(u["name"], n) >= 0.88
    mine = [{"when": f"Week {p['week']}", "duty": "RS morning duty" if p["kind"] == "rs" else "PIT morning duty", "where": p["location"]} for p in posts if mine_fn(p["prefect_name"])]
    mine += [{"when": f"Week {i['week']}", "duty": "Morning duty IC", "where": "All posts"} for i in ic if mine_fn(i["prefect_name"])]
    mine += [{"when": f"Every {x['day']}", "duty": f"Break duty {x['slot']}", "where": x["location"]} for x in brk if mine_fn(x["prefect_name"])]
    out = {"posts": posts, "break": brk, "ic": ic, "mine": mine}
    day = s(request.query_params.get("date"), 10)
    try:
        day = date.fromisoformat(day).isoformat()
    except ValueError:
        day = date.today().isoformat()
    d0 = date.fromisoformat(day)
    with db.tx() as con:
        wkf = week_fn(con)
        att = db.rows(con.execute("SELECT duty, prefect_name, status FROM duty_attendance WHERE date = ?", (day,))) if auth.power(u) in MANAGERS else []
    hit = terms.week_of(d0)
    out.update({"date": day, "weekday": DAYS[d0.weekday()], "week": wkf(d0), "term": hit[1] if hit else None,    # the week to show: by the school calendar, none in holidays
                "holiday": hit is None and terms.covers(d0.year) and d0.weekday() < 5})
    if auth.power(u) in MANAGERS:                       # exco and teachers take attendance
        out.update({"can_mark": True, "attendance": {f"{a['duty']}|{a['prefect_name']}": a["status"] for a in att}})
    return JSONResponse(out)


@require(*MANAGERS)
async def attendance_mark(request: Request):
    b = await body(request)
    day, duty, who, st = s(b.get("date"), 10), s(b.get("duty"), 40), s(b.get("prefect_name"), 120), s(b.get("status"), 20)
    try:
        date.fromisoformat(day)
    except ValueError:
        return err("Choose a date.")
    if not duty or not who or st not in ("present", "late", "late_valid", "absent", "absent_valid", ""):
        return err("Choose a status for that prefect.")
    with db.tx() as con:
        con.execute("DELETE FROM duty_attendance WHERE date = ? AND duty = ? AND prefect_name = ?", (day, duty, who))
        if st:
            con.execute("INSERT INTO duty_attendance(date, duty, prefect_name, status, marked_by, marked_at) VALUES (?,?,?,?,?,?)",
                        (day, duty, who, st, request.state.user["name"], datetime.now(timezone.utc).isoformat(timespec="seconds")))
    return JSONResponse({"ok": True})


def _duty_label(key: str) -> str:
    if key == "rs":
        return "RS morning duty"
    if key == "pit":
        return "PIT morning duty"
    if key == "flag":
        return "Flag raising"
    if key.startswith("break:"):
        return "Break duty " + key[6:]
    return key


def _att_rows(request: Request):
    q = request.query_params
    to = s(q.get("to"), 10) or date.today().isoformat()
    frm = s(q.get("from"), 10) or (date.fromisoformat(to) - timedelta(days=30)).isoformat() if re.fullmatch(r"\d{4}-\d{2}-\d{2}", to) else ""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", to) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", frm):
        return None, None, None
    with db.tx() as con:
        rows = db.rows(con.execute("SELECT date, duty, prefect_name, status, marked_by FROM duty_attendance WHERE date >= ? AND date <= ? ORDER BY date DESC, duty, prefect_name", (frm, to)))
    for r in rows:
        r["duty_label"] = _duty_label(r["duty"])
    return frm, to, rows


@require(*MANAGERS)
async def attendance_list(request: Request):
    frm, to, rows = _att_rows(request)
    if rows is None:
        return err("Choose a start and end date.")
    tally: dict = {}
    for r in rows:
        t = tally.setdefault(r["prefect_name"], {"prefect_name": r["prefect_name"], "present": 0, "late": 0, "absent": 0, "valid": 0})
        t["valid" if r["status"] == "absent_valid" else ("late" if r["status"] == "late_valid" else r["status"])] += 1
    people = sorted(tally.values(), key=lambda t: (-t["absent"], -t["late"], t["prefect_name"]))
    return JSONResponse({"from": frm, "to": to, "people": people, "log": rows})


@require(*MANAGERS)
async def attendance_csv(request: Request):
    frm, to, rows = _att_rows(request)
    if rows is None:
        return err("Choose a start and end date.")
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Date", "Duty", "Prefect", "Status", "Marked by"])
    for r in rows:
        w.writerow([r["date"], r["duty_label"], r["prefect_name"], {"absent": "absent, no valid reason", "absent_valid": "absent, valid reason"}.get(r["status"], r["status"]), r["marked_by"] or ""])
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="ripb-duty-attendance-{frm}-to-{to}.csv"'})


# ---------------- board meetings: an agenda and attendance for each standing comm ----------------

MEETING_STATUS = ("present", "late", "late_valid", "absent", "absent_valid", "")


def _meeting(con, u: dict, mid: str):
    """The event if this person may see it (every calendared event has its own page), else None."""
    ev = db.one(con.execute("SELECT * FROM events WHERE id = ?", (mid,)))
    if not ev:
        return None
    seen = _events_between(con, ev["date"], ev["date"], u)
    return ev if any(x["id"] == mid for x in seen) else None


def _can_edit(u: dict, ev: dict) -> bool:
    """Exco and teachers, and whoever added the event, write its agenda and materials."""
    return auth.power(u) in MANAGERS or ev.get("owner_id") == u["id"]


def _audience(con, ev: dict) -> list[dict]:
    """Everyone the event is for (the one who added it, for a personal event)."""
    base = "SELECT id, name, class, position, dept, wc FROM users WHERE active = 1 AND role != 'teacher'"
    if ev["scope"] == "board":
        return db.rows(con.execute(base + " ORDER BY name"))
    if ev["scope"] == "dept":
        return db.rows(con.execute(base + " AND dept = ? ORDER BY name", (ev["dept"],)))
    if ev["scope"] == "wc":
        return db.rows(con.execute(base + " AND wc = ? ORDER BY name", (ev["dept"],)))
    return []


def _can_mark(u: dict, ev: dict, member: dict) -> bool:
    """Exco, teachers and whoever added the event mark everyone; a standing comm's chair or sec marks their own comm; a working comm's chair or sec their own."""
    if _can_edit(u, ev):
        return True
    if ev["scope"] == "wc":
        return bool(auth.wc_lead(u) and u.get("wc") and u["wc"] == ev["dept"])
    return bool(auth.sc_lead(u) and member.get("dept") and u.get("dept") == member["dept"])


@require()
async def meetings_list(request: Request):
    u = request.state.user
    t = date.today()
    with db.tx() as con:
        evs = _events_between(con, (t - timedelta(days=400)).isoformat(), (t + timedelta(days=400)).isoformat(), u)
    keep = ("id", "title", "date", "end_date", "time", "note")
    return JSONResponse({"today": t.isoformat(), "meetings": [{k: e[k] for k in keep} for e in evs]})


@require()
async def meeting_get(request: Request):
    u = request.state.user
    with db.tx() as con:
        ev = _meeting(con, u, request.path_params["id"])
        if not ev:
            return err("Not found.", 404)
        groups = []
        got = {r["user_id"]: r["status"] for r in con.execute("SELECT user_id, status FROM meeting_attendance WHERE event_id = ?", (ev["id"],))}
        by: dict = {}
        for p in _audience(con, ev):
            if _can_mark(u, ev, p):
                label = ev["dept"] if ev["scope"] == "wc" else (p["dept"] or "No standing comm")
                by.setdefault(label, []).append({"id": p["id"], "name": p["name"], "class": p["class"], "position": p["position"] or "", "status": got.get(p["id"], "")})
        order = {d: i for i, d in enumerate(auth.DEPTS)}
        groups = [{"dept": d, "members": m} for d, m in sorted(by.items(), key=lambda kv: (order.get(kv[0], 99), kv[0]))]
        items = db.rows(con.execute("SELECT id, title, url, note, file_name, created_by FROM meeting_items WHERE event_id = ? ORDER BY created_at, id", (ev["id"],)))
    return JSONResponse({"event": {k: ev[k] for k in ("id", "title", "date", "end_date", "time", "note")}, "agenda": ev.get("agenda") or "",
                         "can_edit": _can_edit(u, ev), "groups": groups, "items": items, "scope": ev["scope"], "audience": ev["dept"] or ""})


@require()
async def meeting_agenda(request: Request):
    u = request.state.user
    b = await body(request)
    with db.tx() as con:
        ev = _meeting(con, u, request.path_params["id"])
        if not ev:
            return err("Not found.", 404)
        if not _can_edit(u, ev):
            return err("Only exco, teachers or whoever added the event can change this.", 403)
        con.execute("UPDATE events SET agenda = ? WHERE id = ?", (s(b.get("agenda"), 6000), ev["id"]))
    return JSONResponse({"ok": True})


@require()
async def meeting_item_add(request: Request):
    u = request.state.user
    form = await request.form(max_part_size=MAX_UPLOAD)
    title, url, note = s(form.get("title"), 200), s(form.get("url"), 500), s(form.get("note"), 2000)
    f = form.get("file")
    data = await f.read() if f is not None and hasattr(f, "read") and getattr(f, "filename", "") else b""
    if url and not re.match(r"https?://\S+$", url):
        if re.match(r"[\w-]+(\.[\w-]+)+(/\S*)?$", url):
            url = "https://" + url
        else:
            return err("That link doesn't look right. It should start with https://")
    if len(data) > MAX_UPLOAD:
        return err("That file is over 15 MB.")
    if not (url or note or data):
        return err("Add a file, a link or a note.")
    name = os.path.basename(getattr(f, "filename", "") or "")[:120] if data else ""
    title = title or name or url or note[:60]
    iid = db.new_id()
    with db.tx() as con:
        ev = _meeting(con, u, request.path_params["id"])
        if not ev:
            return err("Not found.", 404)
        if not _can_edit(u, ev):
            return err("Only exco, teachers or whoever added the event can change this.", 403)
        path = ""
        if data:
            ext = re.sub(r"[^A-Za-z0-9.]", "", os.path.splitext(name)[1])[:8]
            path = await run_in_threadpool(_save_upload, data, f"mtg_{iid}{ext}")
        con.execute("INSERT INTO meeting_items(id, event_id, title, url, note, file_path, file_name, created_by, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                    (iid, ev["id"], title, url, note, path, name, u["name"], datetime.now(timezone.utc).isoformat(timespec="seconds")))
    if data:
        await _publish()
    return JSONResponse({"ok": True})


@require()
async def meeting_item_delete(request: Request):
    u = request.state.user
    with db.tx() as con:
        ev = _meeting(con, u, request.path_params["id"])
        if ev and not _can_edit(u, ev):
            return err("Only exco, teachers or whoever added the event can change this.", 403)
        it = db.one(con.execute("SELECT id, file_path FROM meeting_items WHERE id = ? AND event_id = ?", (request.path_params["iid"], request.path_params["id"]))) if ev else None
        if not it:
            return err("Not found.", 404)
        con.execute("DELETE FROM meeting_items WHERE id = ?", (it["id"],))
    if it["file_path"]:
        (config.UPLOAD_DIR / it["file_path"]).unlink(missing_ok=True)
        await _publish()
    return JSONResponse({"ok": True})


@require()
async def meeting_item_file(request: Request):
    u = request.state.user
    with db.tx() as con:
        ev = _meeting(con, u, request.path_params["id"])
        it = db.one(con.execute("SELECT file_path, file_name FROM meeting_items WHERE id = ? AND event_id = ?", (request.path_params["iid"], request.path_params["id"]))) if ev else None
    if not it or not it["file_path"] or not persist.fetch(f"uploads/{it['file_path']}"):
        return err("File not found.", 404)
    return FileResponse(config.UPLOAD_DIR / it["file_path"], filename=it["file_name"] or it["file_path"], headers={"Cache-Control": "private, max-age=600"})


@require()
async def meeting_mark(request: Request):
    u = request.state.user
    b = await body(request)
    st, uid = s(b.get("status"), 20), s(b.get("user_id"), 60)
    if st not in MEETING_STATUS:
        return err("Choose a status for that person.")
    with db.tx() as con:
        ev = _meeting(con, u, request.path_params["id"])
        who = next((p for p in _audience(con, ev) if p["id"] == uid), None) if ev else None
        if not ev or not who:
            return err("Not found.", 404)
        if not _can_mark(u, ev, who):
            return err("Only exco, or the chair or sec of that comm, can take its attendance.", 403)
        con.execute("DELETE FROM meeting_attendance WHERE event_id = ? AND user_id = ?", (ev["id"], uid))
        if st:
            con.execute("INSERT INTO meeting_attendance(event_id, user_id, status, marked_by, marked_at) VALUES (?,?,?,?,?)",
                        (ev["id"], uid, st, u["name"], datetime.now(timezone.utc).isoformat(timespec="seconds")))
    return JSONResponse({"ok": True})


@require()
async def meeting_csv(request: Request):
    u = request.state.user
    with db.tx() as con:
        ev = _meeting(con, u, request.path_params["id"])
        if not ev:
            return err("Not found.", 404)
        if not _can_edit(u, ev):
            return err("Only exco, teachers or whoever added the event can download this.", 403)
        got = {r["user_id"]: r for r in db.rows(con.execute("SELECT user_id, status, marked_by FROM meeting_attendance WHERE event_id = ?", (ev["id"],)))}
        rows = [{**p, "status": (got.get(p["id"]) or {}).get("status", ""), "marked_by": (got.get(p["id"]) or {}).get("marked_by", "")} for p in _audience(con, ev)]
        rows.sort(key=lambda r: (r["dept"] or "", r["name"]))
    names = {"present": "present", "late": "late, no valid reason", "late_valid": "late, valid reason", "absent": "absent, no valid reason",
             "absent_valid": "absent, valid reason", "": "not marked"}
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Standing comm", "Name", "Class", "Position", "Status", "Marked by"])
    for r in rows:
        w.writerow([r["dept"] or "", r["name"], r["class"] or "", r["position"] or "", names.get(r["status"], r["status"]), r["marked_by"] or ""])
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="ripb-event-{ev["date"]}.csv"'})


# ---------------- management ----------------

@require(*VWTS_ALL)   # the name list and warnings are Student Standards' own data
async def import_namelist(request: Request):
    form = await request.form(max_part_size=MAX_UPLOAD)
    f = form.get("file")
    if not f or not hasattr(f, "read"):
        return err("Choose the VWTS spreadsheet.")
    try:
        parsed = await run_in_threadpool(importers.parse_vwts, await f.read())
    except Exception:
        return err("Couldn't read that file. Save it as .xlsx and try again.")
    if not parsed["students"]:
        return err('No namelist tabs found. Expected tabs like "Year1 Namelist" with Class, Reg No., Name, Student ID.')
    if form.get("confirm") != "1":
        return JSONResponse({"preview": {"sheets": parsed["sheets"], "students": len(parsed["students"]), "warnings": len(parsed["warnings"])}})
    res = await run_in_threadpool(importers.save_vwts, parsed, form.get("warnings") == "1", form.get("replace") == "1")
    return JSONResponse({"imported": res})


@require(*MANAGERS)
async def import_roster(request: Request):
    form = await request.form(max_part_size=MAX_UPLOAD)
    f = form.get("file")
    if not f or not hasattr(f, "read"):
        return err("Choose the duty roster spreadsheet.")
    try:
        parsed = await run_in_threadpool(importers.parse_roster, await f.read())
    except Exception:
        return err("Couldn't read that file. Save it as .xlsx and try again.")
    if not (parsed["posts"] or parsed["break"] or parsed["ic"]):
        return err("No roster tabs found (RS Morning Duty, PIT Morning Duty, Break Duty, Morning Duty IC).")
    res = await run_in_threadpool(importers.save_roster, parsed)
    hit = terms.term_of(date.today(), upcoming=True)          # a roster is loaded for the term that's on, or the one about to start
    if hit:
        with db.tx() as con:
            con.execute("INSERT INTO settings(key, value) VALUES ('roster_term', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (hit[0],))
    return JSONResponse({"imported": res})


@require(*MANAGERS)
async def users_list(request: Request):
    with db.tx() as con:
        return JSONResponse({"users": db.rows(con.execute("SELECT id, email, name, role, class, reg, dept, position, active, admin, wc FROM users ORDER BY role, name")), "depts": list(auth.DEPTS),
                             "wcs": db.rows(con.execute("SELECT name, head FROM working_committees ORDER BY name"))})


@require(*MANAGERS)
async def wc_import(request: Request):
    """Upload the working-committee allocation workbook: replaces the committees and everyone's membership."""
    from . import wc
    form = await request.form(max_part_size=MAX_UPLOAD)
    f = form.get("file")
    if not f or not hasattr(f, "read"):
        return err("Choose the allocation file (.csv or .xlsx).")
    try:
        committees = wc.parse(await f.read(), getattr(f, "filename", "") or "")
    except Exception:
        return err("Couldn't read that file. It should be the CSV (name, working_committee, head) or the .xlsx with one tab per committee.")
    if not committees:
        return err("No working committees found: each tab needs the member names in column B.")
    with db.tx() as con:
        report = wc.apply(con, committees)
    auth.forget_users()
    return JSONResponse({"ok": True, **report})


@require(*MANAGERS)
async def users_create(request: Request):
    import secrets
    b = await body(request)
    actor = request.state.user
    email, name, role = s(b.get("email"), 200).lower(), s(b.get("name"), 120), s(b.get("role"), 20)
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        return err("Enter a valid email.")
    if not name or role not in auth.ROLES:
        return err("Name and role are required.")
    if role == "teacher" and auth.power(actor) != "teacher":
        return err("Only a teacher can create teacher accounts.", 403)
    temp = secrets.token_urlsafe(9)
    try:
        reg = int(b["reg"]) if b.get("reg") not in (None, "") else None
    except (TypeError, ValueError):
        return err("Reg no. must be a number.")
    with db.tx() as con:
        if con.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone():
            return err("There's already an account with that email.")
        dept = s(b.get("dept"), 60)
        if role == "teacher":               # teachers have no class or reg no.
            b = {**b, "class": ""}; reg = None
        con.execute("INSERT INTO users(id, email, name, role, class, reg, dept, position, password_hash, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (db.new_id(), email, name, role, s(b.get("class"), 4).upper() or None, reg, dept if dept in auth.DEPTS else None,
                     s(b.get("position"), 60) or None, auth.hash_password(temp), db.now()))
    auth.forget_users()
    return JSONResponse({"ok": True, "temporary_password": temp})


@require(*MANAGERS)
async def users_import(request: Request):
    """Create many logins from a CSV (columns email,name,role,class,reg,dept,position). Returns the temporary passwords once."""
    import secrets
    from .cli import create_user
    actor = request.state.user
    form = await request.form(max_part_size=MAX_UPLOAD)
    f = form.get("file")
    if not f or not hasattr(f, "read"):
        return err("Choose a CSV file.")
    try:
        rows = list(csv.DictReader(io.StringIO((await f.read()).decode("utf-8-sig"))))
    except Exception:
        return err("Couldn't read that file. Save it as CSV (UTF-8).")
    if not rows or not {"email", "name", "role"} <= set(rows[0]):
        return err("The first row must have the columns email, name and role (class, reg, dept and position are optional).")
    if len(rows) > 500:
        return err("Up to 500 logins at a time.")
    made, skipped = [], []
    for r in rows:
        email, name, role = (r.get("email") or "").strip().lower(), " ".join((r.get("name") or "").split()), (r.get("role") or "").strip().lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or not name or role not in auth.ROLES:
            skipped.append({"email": email, "why": "needs a valid email, a name and a role"}); continue
        if role == "teacher" and auth.power(actor) != "teacher":
            skipped.append({"email": email, "why": "only a teacher can create teachers"}); continue
        dept = (r.get("dept") or "").strip()
        reg = (r.get("reg") or "").strip()
        pw = await run_in_threadpool(create_user, email, name, role, (r.get("class") or "").strip()[:4], int(reg) if reg.isdigit() else None,
                                     None, True, dept if dept in auth.DEPTS else None, (r.get("position") or "").strip()[:60] or None)
        (made.append({"email": email, "name": name, "temporary_password": pw}) if pw else skipped.append({"email": email, "why": "already has a login"}))
    return JSONResponse({"created": made, "skipped": skipped})


@require(*MANAGERS)
async def users_update(request: Request):
    import secrets
    b = await body(request)
    actor = request.state.user
    uid = request.path_params["uid"]
    with db.tx() as con:
        u = db.one(con.execute("SELECT * FROM users WHERE id = ?", (uid,)))
        if not u:
            return err("User not found.", 404)
        if u["role"] == "teacher" and auth.power(actor) != "teacher":
            return err("Only a teacher can change teacher accounts.", 403)
        out = {"ok": True}
        if "role" in b:
            role = s(b["role"], 20)
            if role not in auth.ROLES:
                return err("Unknown role.")
            if role == "teacher" and auth.power(actor) != "teacher":
                return err("Only a teacher can make someone a teacher.", 403)
            if uid == actor["id"] and role != actor["role"]:
                n = con.execute("SELECT COUNT(*) FROM users WHERE role = ? AND active = 1", (actor["role"],)).fetchone()[0]
                if actor["role"] == "teacher" and n <= 1:
                    return err("You're the only teacher. Make another teacher account first, or Bookings to process will have no one.")
            auth.forget_users()
            con.execute("UPDATE users SET role = ? WHERE id = ?", (role, uid))
        if "dept" in b:
            dept = s(b["dept"], 60)
            con.execute("UPDATE users SET dept = ? WHERE id = ?", (dept if dept in auth.DEPTS else None, uid))
        if "position" in b:
            con.execute("UPDATE users SET position = ? WHERE id = ?", (s(b["position"], 60) or None, uid))
        if "admin" in b:
            if auth.power(actor) != "teacher":
                return err("Only a teacher or an admin can make someone an admin.", 403)
            if uid == actor["id"] and not b["admin"] and actor["role"] != "teacher":
                return err("You can't remove your own admin access.")
            auth.forget_users()
            con.execute("UPDATE users SET admin = ? WHERE id = ?", (1 if b["admin"] else 0, uid))
        if "wc" in b:
            name = s(b["wc"], 80)
            if name and not con.execute("SELECT 1 FROM working_committees WHERE name = ?", (name,)).fetchone():
                return err("That working comm doesn't exist. Import the allocation sheet first.")
            auth.forget_users()
            con.execute("UPDATE users SET wc = ? WHERE id = ?", (name or None, uid))
        if "active" in b:
            if uid == actor["id"]:
                return err("You can't deactivate your own account.")
            auth.forget_users()
            con.execute("UPDATE users SET active = ? WHERE id = ?", (1 if b["active"] else 0, uid))
        if b.get("reset_password"):
            temp = secrets.token_urlsafe(9)
            con.execute("UPDATE users SET password_hash = ?, must_change_password = 1 WHERE id = ?", (auth.hash_password(temp), uid))
            out["temporary_password"] = temp
    auth.forget_users()
    return JSONResponse(out)


@require(*VWTS_ALL)
async def settings_get(request: Request):
    if request.state.user["role"] == "standards":     # standards see only the VWTS side of settings
        with db.tx() as con:
            st = db.settings(con)
            n = {k: con.execute(f"SELECT COUNT(*) FROM {k}").fetchone()[0] for k in ("students", "warnings")}
        return JSONResponse({"settings": {k: st.get(k, "") for k in ("vwts_rule", "phrases")}, "counts": n})
    from .ocr import dataset
    from .ocr.textocr import engine
    from .ocr.pipeline import char_model
    with db.tx() as con:
        st = db.settings(con)
        counts = {k: con.execute(f"SELECT COUNT(*) FROM {k}").fetchone()[0] for k in ("students", "warnings", "bookings", "users")}
    report = {}
    rp = config.MODEL_DIR / "chars.json"
    if rp.exists():
        report = json.loads(rp.read_text())
    eng = engine()
    st = {**st, "roster_term": ",".join(sorted(_roster_terms(st)))}
    return JSONResponse({"terms": terms.keys(), "settings": st, "counts": counts, "ocr": {"engine": eng.name if eng.ok else "none", "char_model": char_model.available,
                         "char_report": report, "dataset": dataset.stats(), "smtp": bool(config.SMTP_HOST),
                         "cloud": __import__("backend.ocr.cloudread", fromlist=["status"]).status()}})


@require(*VWTS_ALL)
async def settings_put(request: Request):
    b = await body(request)
    if request.state.user["role"] == "standards":
        b = {k: v for k, v in b.items() if k in ("vwts_rule", "phrases")}
    with db.tx() as con:
        if b.get("vwts_rule") in ("same", "any"):
            con.execute("UPDATE settings SET value = ? WHERE key = 'vwts_rule'", (b["vwts_rule"],))
        if "roster_term" in b:
            v = s(b["roster_term"], 120)
            if any(x not in terms.keys() for x in v.split(",") if x):
                return err("Choose terms from the list.")
            con.execute("INSERT INTO settings(key, value) VALUES ('roster_term', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (v,))
        if "term_start" in b:
            v = s(b["term_start"], 10)
            if v and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
                return err("Term start must be a date.")
            con.execute("INSERT INTO settings(key, value) VALUES ('term_start', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (v,))
        for k in ("teacher_ic_name", "teacher_ic_email"):
            if k in b:
                con.execute("UPDATE settings SET value = ? WHERE key = ?", (s(b[k], 200), k))
        if "phrases" in b:
            lines = [" ".join(l.split())[:120] for l in str(b["phrases"] or "").splitlines()]
            con.execute("INSERT INTO settings(key, value) VALUES ('phrases', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        ("\n".join(l for l in lines if l)[:6000],))
    return JSONResponse({"ok": True})


@require(*MANAGERS)
async def outbox(request: Request):
    with db.tx() as con:
        return JSONResponse({"emails": db.rows(con.execute("SELECT * FROM outbox ORDER BY created_at DESC LIMIT 200"))})


@require(*MANAGERS)
async def weekly_tally(request: Request):
    since = (date.today() - timedelta(days=7)).isoformat()
    with db.tx() as con:
        st = db.settings(con)
        by = db.rows(con.execute("SELECT offence, COUNT(*) n FROM warnings WHERE date >= ? AND voided = 0 GROUP BY offence ORDER BY n DESC", (since,)))
        nb = con.execute("SELECT COUNT(*) FROM bookings WHERE date >= ?", (since,)).fetchone()[0]
        pend = con.execute("SELECT COUNT(*) FROM bookings WHERE status IN ('Submitted','Under review')").fetchone()[0]
        body_txt = (f"Warnings logged in the last 7 days: {sum(r['n'] for r in by)}\n" + "".join(f"  {r['offence']}: {r['n']}\n" for r in by) +
                    f"\nBookings: {nb}\nStill to process: {pend}\n\nOpen RIPB Hub: {site_url(request)}")
        mailer.queue(con, st["teacher_ic_email"], f"RIPB weekly tally · week ending {date.today():%d %b %Y}", body_txt, "tally")
    return JSONResponse({"ok": True})


@require()
async def news_create(request: Request):
    """An announcement for the whole board or for one department, under the same rules as calendar events."""
    b = await body(request)
    u = request.state.user
    if not s(b.get("title")):
        return err("Add a title.")
    scope = s(b.get("scope"), 10) or "board"
    if scope not in ("dept", "wc", "board"):
        return err("Choose who should see it.")
    tg = auth.post_targets(u)
    dept = s(b.get("dept"), 60) or u.get("dept") or ""
    if scope == "board" and not tg["board"]:
        return err("Only exco and teachers can post to the whole board.", 403)
    if scope == "dept" and dept not in tg["depts"]:
        return err("You can't post to that standing comm.", 403)
    if scope == "wc" and dept not in tg["wcs"]:
        return err("You can't post to that working comm. Only its chair and secretary can: put \"WC Chair\" or \"WC Sec\" in their position.", 403)
    with db.tx() as con:
        con.execute("INSERT INTO news(id, date, title, body, owner_id, dept, scope) VALUES (?,?,?,?,?,?,?)",
                    (db.new_id(), date.today().isoformat(), s(b.get("title"), 200), s(b.get("body"), 3000), u["id"], dept if scope in ("dept", "wc") else None, scope))
    return JSONResponse({"ok": True})


@require()
async def news_list(request: Request):
    u = request.state.user
    with db.tx() as con:
        items = _news_visible(con, u, 30)
    for n in items:
        n["can_delete"] = auth.power(u) in MANAGERS or n.get("owner_id") == u["id"]
    return JSONResponse({"news": items})


@require()
async def events_create(request: Request):
    b = await body(request)
    u = request.state.user
    scope = s(b.get("scope"), 10) or "board"
    if scope not in ("me", "dept", "wc", "board"):
        return err("Choose who can see the event.")
    tg = auth.post_targets(u)
    dept = s(b.get("dept"), 60) or u.get("dept") or ""
    if scope == "board" and not tg["board"]:
        return err("Only exco and teachers can add events for the whole board.", 403)
    if scope == "dept" and dept not in tg["depts"]:
        return err("You can't post to that standing comm." if tg["depts"] else "Your account isn't in a standing comm yet. Ask an exco member to set it in Admin.", 403)
    if scope == "wc" and dept not in tg["wcs"]:
        return err("You can't post to that working comm. Only its chair and secretary can: put \"WC Chair\" or \"WC Sec\" in their position.", 403)
    d, e, t = s(b.get("date"), 10), s(b.get("end_date"), 10), s(b.get("time"), 20)
    if not s(b.get("title")) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
        return err("Add a title and a date.")
    if e and (not re.fullmatch(r"\d{4}-\d{2}-\d{2}", e) or e < d):
        return err("The end date must be on or after the start date.")
    meeting = 1 if (b.get("meeting") and scope == "board") else 0         # only a board-wide event can be a board meeting
    eid = db.new_id()
    with db.tx() as con:
        con.execute("INSERT INTO events(id, date, title, note, public, end_date, time, owner_id, dept, scope, meeting) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (eid, d, s(b.get("title"), 200), s(b.get("note"), 500), 1 if (b.get("public") and scope == "board" and not meeting) else 0,
                     e if e and e != d else None, t or None, u["id"], dept if scope in ("dept", "wc") else None, scope, meeting))
    return JSONResponse({"ok": True, "id": eid})


@require()
async def event_delete(request: Request):
    u = request.state.user
    with db.tx() as con:
        ev = db.one(con.execute("SELECT owner_id FROM events WHERE id = ?", (request.path_params["id"],)))
        if not ev:
            return err("Not found.", 404)
        if ev["owner_id"] != u["id"] and auth.power(u) not in MANAGERS:
            return err("You can only delete events you added.", 403)
        con.execute("DELETE FROM events WHERE id = ?", (request.path_params["id"],))
    return JSONResponse({"ok": True})


@require()
async def delete_item(request: Request):
    table = {"news": "news", "events": "events"}.get(request.path_params["kind"])
    if not table:
        return err("Not found.", 404)
    u = request.state.user
    with db.tx() as con:
        row = db.one(con.execute(f"SELECT owner_id FROM {table} WHERE id = ?", (request.path_params["id"],)))
        if not row:
            return err("Not found.", 404)
        if auth.power(u) not in MANAGERS and row["owner_id"] != u["id"]:
            return err("You can only delete what you posted.", 403)
        con.execute(f"DELETE FROM {table} WHERE id = ?", (request.path_params["id"],))
    return JSONResponse({"ok": True})


# ---------------- app ----------------

class ReadCache(BaseHTTPMiddleware):
    """Keeps the answers to the read-only pages in memory for a short while, so moving between pages doesn't wait on the
    database each time. Any write from anyone throws all of it away, so a page is never behind what was just saved;
    the time limit only covers changes made from outside this process (the command line)."""
    CACHEABLE = re.compile(r"^/api/(dashboard|calendar|students|classes|warnings$|rosters|admin/users$|admin/settings$|news$|bookings$|admin/outbox$)")
    TTL, MAX = 45.0, 600
    store: dict = {}
    version = 0

    async def dispatch(self, request, call_next):
        path = request.url.path
        if config.SERVERLESS and os.environ.get("PB_READ_CACHE") != "1":      # separate instances don't share memory, so a write on one couldn't clear the others
            return await call_next(request)
        if request.method not in ("GET", "HEAD"):
            resp = await call_next(request)
            if path.startswith("/api/"):
                ReadCache.version += 1
                ReadCache.store.clear()
            return resp
        uid = request.session.get("uid") if "session" in request.scope else None
        if not uid or not self.CACHEABLE.match(path):
            return await call_next(request)
        key = (uid, path, request.url.query)
        hit = ReadCache.store.get(key)
        if hit and hit[0] == ReadCache.version and time.time() - hit[1] < self.TTL:
            return Response(hit[2], status_code=200, media_type="application/json", headers={"X-Cache": "hit"})
        ver = ReadCache.version
        resp = await call_next(request)
        if resp.status_code != 200 or "set-cookie" in resp.headers:
            return resp
        body = b"".join([chunk async for chunk in resp.body_iterator])
        if ver == ReadCache.version:
            if len(ReadCache.store) >= self.MAX:
                ReadCache.store.clear()
            ReadCache.store[key] = (ver, time.time(), body)
        return Response(body, status_code=200, headers={k: v for k, v in resp.headers.items() if k.lower() != "content-length"}, media_type=resp.media_type)


class SameOrigin(BaseHTTPMiddleware):
    """Reject cross-site writes (CSRF): POST/PATCH/DELETE must come from this site."""
    async def dispatch(self, request, call_next):
        if request.method in ("POST", "PUT", "PATCH", "DELETE") and request.url.path.startswith("/api/"):
            origin = request.headers.get("origin")
            host = request.headers.get("host", "")
            if origin and origin.split("://", 1)[-1] != host and origin.split("://", 1)[-1].lower() not in config.ALLOWED_ORIGINS:
                return err("Cross-site request blocked.", 403)
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        return resp


async def health(request):
    """For the host's health check: is the server up, and can it reach its database?"""
    with db.tx() as con:
        con.execute("SELECT 1").fetchone()
    return JSONResponse({"ok": True})


async def index(request):
    return FileResponse(FRONTEND / "index.html")


# ---------------- teach the reader ----------------
def _line_stats(con) -> dict:
    c = {f"{r['status']}_{r['split']}": r["n"] for r in db.rows(con.execute(
        "SELECT status, split, COUNT(*) AS n FROM ocr_lines GROUP BY status, split"))}
    g = lambda st: c.get(f"{st}_train", 0) + c.get(f"{st}_test", 0)
    metrics = None
    mp = config.MODEL_DIR / "trocr-finetuned" / "metrics.json"
    if mp.exists():
        try:
            metrics = json.loads(mp.read_text())
        except Exception:
            pass
    return {"verified": g("verified"), "auto": g("auto"), "new": g("new"), "skipped": g("skip"),
            "train_ready": c.get("verified_train", 0) + c.get("auto_train", 0), "test_ready": c.get("verified_test", 0),
            "metrics": metrics}


@require("exco", "teacher")
async def lines_next(request: Request):
    """The next line to label: test lines first (they measure accuracy, so they must be checked by a person),
    then lines nobody has labelled, then lines the prefect's booking labelled (to check)."""
    import base64
    skip = [x for x in (request.query_params.get("skip") or "").split(",") if x][:200]
    q = ("SELECT * FROM ocr_lines WHERE status IN ('new','auto')" + (f" AND id NOT IN ({','.join('?' * len(skip))})" if skip else "") +
         " ORDER BY CASE WHEN split = 'test' THEN 0 WHEN status = 'new' THEN 1 ELSE 2 END, created_at LIMIT 1")
    with db.tx() as con:
        r = db.one(con.execute(q, skip))
        stats = _line_stats(con)
    if not r:
        return JSONResponse({"line": None, "stats": stats})
    from .ocr import dataset
    p = dataset.LINES_DIR / r["file"]
    img = "data:image/png;base64," + base64.b64encode(p.read_bytes()).decode() if p.exists() else ""
    return JSONResponse({"line": {"id": r["id"], "field": r["field"], "guess": r["guess"], "fixed": r.get("fixed") or "", "text": r["text"] or "",
                                  "status": r["status"], "split": r["split"], "image": img}, "stats": stats})


@require("exco", "teacher")
async def lines_label(request: Request):
    lid = request.path_params["lid"]
    b = await body(request)
    action = b.get("action")
    text = " ".join(s(b.get("text"), 300).split())
    with db.tx() as con:
        if not db.one(con.execute("SELECT id FROM ocr_lines WHERE id = ?", (lid,))):
            return err("That line no longer exists.", 404)
        if action == "save":
            if not text:
                return err("Type what the line says, or press Can't read.")
            con.execute("UPDATE ocr_lines SET text = ?, status = 'verified', labelled_by = ?, updated_at = ? WHERE id = ?",
                        (text, request.state.user["id"], db.now(), lid))
        elif action == "skip":
            con.execute("UPDATE ocr_lines SET status = 'skip', labelled_by = ?, updated_at = ? WHERE id = ?",
                        (request.state.user["id"], db.now(), lid))
        else:
            return err("Unknown action.")
        stats = _line_stats(con)
    return JSONResponse({"ok": True, "stats": stats})


class FreshStatic(StaticFiles):
    """The site's own scripts and styles: browsers must check for a newer copy on every load (a cheap
    'not modified' answer when nothing changed), so an update shows up without a hard refresh."""

    def file_response(self, *args, **kwargs):
        resp = super().file_response(*args, **kwargs)
        resp.headers["Cache-Control"] = "no-cache"
        return resp


routes = [
    Route("/api/public", public_home),
    Route("/api/login", login, methods=["POST"]),
    Route("/api/logout", logout, methods=["POST"]),
    Route("/api/me", me),
    Route("/api/password", change_password, methods=["POST"]),
    Route("/api/dashboard", dashboard),
    Route("/api/calendar", calendar),
    Route("/api/students", students_search),
    Route("/api/students/{sid}", student_detail),
    Route("/api/classes", classes_tree),
    Route("/api/warnings", warnings_list),
    Route("/api/warnings", warnings_create, methods=["POST"]),
    Route("/api/warnings/preview", warnings_preview),
    Route("/api/warnings/{wid}/void", warnings_void, methods=["POST"]),
    Route("/api/slips/read", slip_read, methods=["POST"]),
    Route("/api/bookings", bookings_list),
    Route("/api/bookings", bookings_create, methods=["POST"]),
    Route("/api/bookings.csv", bookings_csv),
    Route("/api/bookings/{bid}", booking_detail),
    Route("/api/bookings/{bid}", booking_update, methods=["PATCH"]),
    Route("/api/bookings/{bid}/photo/{side}", booking_photo),
    Route("/api/rosters", rosters),
    Route("/api/attendance", attendance_mark, methods=["POST"]),
    Route("/api/attendance", attendance_list, methods=["GET"]),
    Route("/api/attendance.csv", attendance_csv),
    Route("/api/admin/namelist", import_namelist, methods=["POST"]),
    Route("/api/admin/roster", import_roster, methods=["POST"]),
    Route("/api/admin/users", users_list),
    Route("/api/admin/users", users_create, methods=["POST"]),
    Route("/api/admin/users/import", users_import, methods=["POST"]),
    Route("/api/admin/wc", wc_import, methods=["POST"]),
    Route("/api/admin/users/{uid}", users_update, methods=["PATCH"]),
    Route("/api/admin/settings", settings_get),
    Route("/api/admin/settings", settings_put, methods=["PUT"]),
    Route("/api/admin/outbox", outbox),
    Route("/api/admin/tally", weekly_tally, methods=["POST"]),
    Route("/api/admin/news", news_create, methods=["POST"]),
    Route("/api/news", news_create, methods=["POST"]),
    Route("/api/news", news_list),
    Route("/api/events", events_create, methods=["POST"]),
    Route("/api/events/{id}", event_delete, methods=["DELETE"]),
    Route("/api/meetings", meetings_list),
    Route("/api/meetings/{id}", meeting_get),
    Route("/api/meetings/{id}/agenda", meeting_agenda, methods=["PUT"]),
    Route("/api/meetings/{id}/items", meeting_item_add, methods=["POST"]),
    Route("/api/meetings/{id}/items/{iid}", meeting_item_delete, methods=["DELETE"]),
    Route("/api/meetings/{id}/items/{iid}/file", meeting_item_file),
    Route("/api/meetings/{id}/attendance", meeting_mark, methods=["POST"]),
    Route("/api/meetings/{id}/attendance.csv", meeting_csv),
    Route("/api/admin/events", events_create, methods=["POST"]),
    Route("/api/admin/{kind}/{id}", delete_item, methods=["DELETE"]),
    Route("/api/lines/next", lines_next),
    Route("/api/lines/{lid}", lines_label, methods=["POST"]),
    Route("/", index),
    Route("/api/health", health),
    Mount("/static", FreshStatic(directory=FRONTEND), name="static"),
]

from . import persist
if config.SERVERLESS:
    # no background threads or restore here: the instance may be frozen between requests. Photos are saved to the bucket
    # as they arrive (see _publish) and fetched when needed (persist.fetch).
    if not db.IS_PG:
        raise RuntimeError("On Vercel, set PB_DATABASE_URL (the Supabase transaction-pooler address, port 6543).")
    if not persist.enabled():
        raise RuntimeError("On Vercel, set SUPABASE_URL and SUPABASE_SERVICE_KEY: slip photos are kept in the Supabase bucket.")
    if os.environ.get("PB_SKIP_INIT") != "1":      # the tables exist after the first start: set PB_SKIP_INIT=1 to save a second on cold starts
        db.init()
else:
    persist.restore(background=True)      # on a host that wipes its disk: bring the saved data back first (does nothing on a laptop)
    db.init()
    persist.start()


def _bootstrap_teacher():
    """A brand-new site has no logins and a free host has no terminal, so the first teacher comes from settings:
    PB_FIRST_TEACHER_EMAIL, PB_FIRST_TEACHER_NAME and PB_FIRST_TEACHER_PASSWORD (a temporary one, changed at first sign-in)."""
    email, name, pw = (os.environ.get(k, "").strip() for k in ("PB_FIRST_TEACHER_EMAIL", "PB_FIRST_TEACHER_NAME", "PB_FIRST_TEACHER_PASSWORD"))
    if not (email and pw):
        return
    with db.tx() as con:
        if con.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
            con.execute("INSERT INTO users(id, email, name, role, password_hash, must_change_password, created_at) VALUES (?,?,?,?,?,1,?)",
                        (db.new_id(), email.lower(), name or "Teacher", "teacher", auth.hash_password(pw), db.now()))
            log.info("created the first teacher login (%s)", email)


_bootstrap_teacher()
async def _warm_connections(n: int):
    """Each worker thread keeps its own database connection, and opening one over a distant link takes a second or two.
    Open them all up front, in the background, so no page load pays for it."""
    import threading
    gate = threading.Barrier(n)

    def one():
        gate.wait(timeout=30)
        with db.tx() as con:
            con.execute("SELECT 1")
    try:
        await asyncio.gather(*[run_in_threadpool(one) for _ in range(n)])
    except Exception as e:
        log.info("connection warm-up skipped: %s", e)


@contextlib.asynccontextmanager
async def lifespan(_app):
    # few worker threads = few database connections, and a small host isn't swamped by a burst of page loads
    import anyio.to_thread
    n = anyio.to_thread.current_default_thread_limiter().total_tokens = int(os.environ.get("PB_THREADS", "8"))
    warm = asyncio.create_task(_warm_connections(n)) if db.IS_PG and not config.SERVERLESS else None
    yield
    if warm:
        warm.cancel()


app = Starlette(routes=routes, lifespan=lifespan, middleware=[
    Middleware(GZipMiddleware, minimum_size=800),
    Middleware(SameOrigin),
    Middleware(SessionMiddleware, secret_key=config.SECRET_KEY, session_cookie="ripb_session",
               max_age=14 * 24 * 3600, same_site="lax", https_only=config.HTTPS),
    Middleware(ReadCache),                # inside the session, so it knows who is asking
])
