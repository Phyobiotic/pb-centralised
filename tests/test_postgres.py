"""The whole site on Postgres, through a real Postgres server (skipped unless PB_TEST_PG is set, see psql_driver.py)."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from psql_driver import available

PRE = r'''
import os, subprocess, shlex, sys, faulthandler
faulthandler.dump_traceback_later(int(os.environ.get("PB_TEST_PG_TIMEOUT", "240")), exit=True)
sys.path.insert(0, os.path.join(os.getcwd(), "tests"))
subprocess.run(shlex.split(os.environ["PB_TEST_PG"]) + ["-X", "-q", "-c", "DROP SCHEMA IF EXISTS hub CASCADE"], check=True)
from backend import db
from psql_driver import PsqlDriver
db._driver_factory = PsqlDriver
assert db.IS_PG
'''

SCENARIO = r'''
import json
from starlette.testclient import TestClient
from backend import cli, db, importers
from backend.app import app
H = {"Origin": "http://testserver"}
def login(em, pw="password-123456"):
    c = TestClient(app, base_url="http://testserver"); r = c.post("/api/login", json={"email": em, "password": pw}, headers=H); assert r.status_code == 200, r.text; return c
cli.create_user("p@x.sg", "Prefect P", "prefect", "3C", 7, password="password-123456", quiet=True, dept="Communications")
cli.create_user("t@x.sg", "Teacher T", "teacher", password="password-123456", quiet=True)
cli.create_user("S@X.SG", "Standards S", "standards", password="password-123456", quiet=True, dept="Student Standards")
P, T, S = login("p@x.sg"), login("t@x.sg"), login("s@x.sg")                 # login lower-cases the email
with db.tx() as con:
    con.executemany("INSERT INTO students(id, class, reg, name, student_no, active) VALUES (?,?,?,?,?,1)",
                    [("s1", "2A", 1, "LIM KOPI", "30YLIMK001A"), ("s2", "2A", 2, "TAN TEH", "30YTANT002B"), ("s3", "3C", 5, "ONG KOSONG", None)])
# warnings: the third one makes a booking
for i in range(3):
    r = P.post("/api/warnings", json={"student_id": "s1", "offence": "Attire", "date": "2026-10-2%d" % i, "location": "Canteen"}, headers=H); assert r.status_code == 200, r.text
bk = r.json()["booking"]["id"]
assert r.json()["level"]["level"] >= 3
d = P.get("/api/dashboard").json(); assert d["my_awaiting_slip"][0]["id"] == bk, d
assert S.get("/api/dashboard").status_code == 200 and T.get("/api/dashboard").status_code == 200
assert [x["name"] for x in P.get("/api/students?q=kop").json()["students"]] == ["LIM KOPI"]       # case-insensitive search
assert P.get("/api/students?q=2A1").json()["students"][0]["id"] == "s1"
assert S.get("/api/classes").status_code == 200 and P.get("/api/classes").status_code == 403
r = P.get("/api/students/s1"); assert r.status_code == 200, r.text
assert len(S.get("/api/warnings").json()["warnings"]) == 3
# a teacher processes it
b = T.get("/api/bookings/" + bk); assert b.status_code == 200 and b.json()["booking"]["status"] == "Under review" or b.json()["booking"]["status"] == "Awaiting slip", b.text
r = P.post("/api/bookings", json={"student_id": "s1", "type": "Attire", "attach_to": bk, "offence": "Attire", "details": "x", "location": "Canteen", "date": "2026-10-22", "time": "10:00", "signature_override": True}, headers=H)
assert r.status_code == 200, r.text
assert T.patch("/api/bookings/" + bk, json={"status": "Processed", "notes": "ok"}, headers=H).status_code == 200
assert T.patch("/api/bookings/" + bk, json={"status": "Rejected"}, headers=H).status_code == 400
bl = P.get("/api/bookings").json()["bookings"]; assert bl[0]["status"] == "Processed", bl
assert T.get("/api/bookings.csv").status_code == 200
# events, news, calendar, settings, outbox, tally
assert P.post("/api/events", json={"title": "Mine", "date": "2026-11-05", "scope": "me"}, headers=H).status_code == 200
assert T.post("/api/admin/news", json={"title": "Hi", "body": "b"}, headers=H).status_code == 200
assert len(P.get("/api/public").json()["news"]) == 1
assert [e["title"] for e in P.get("/api/calendar?from=2026-11-01&to=2026-11-30").json()["events"]] == ["Mine"]
assert T.put("/api/admin/settings", json={"term_start": "2026-10-05", "phrases": "A\nB", "vwts_rule": "any"}, headers=H).status_code == 200
st = T.get("/api/admin/settings").json()["settings"]; assert st["term_start"] == "2026-10-05" and st["vwts_rule"] == "any" and st["phrases"] == "A\nB"
assert T.put("/api/admin/settings", json={"term_start": "2026-10-12"}, headers=H).status_code == 200
assert T.get("/api/admin/settings").json()["settings"]["term_start"] == "2026-10-12"                 # the upsert replaces
assert T.get("/api/admin/outbox").status_code == 200 and T.post("/api/admin/tally", headers=H).status_code == 200
# roster import in bulk, then my duties
importers.save_roster({"posts": [{"kind": "rs", "week": 1, "location": "Gate", "prefect_name": "Prefect P"}], "break": [{"day": "Monday", "slot": "1000-1020", "location": "Canteen", "prefect_name": "Prefect P"}], "ic": {1: "Prefect P"}})
assert P.get("/api/rosters").status_code == 200 and P.get("/api/dashboard").json()["on_roster"]
# name list import in bulk, twice (the second must update, not duplicate)
parsed = {"students": [{"id": "s9", "class": "4A", "reg": 3, "name": "NEW KID", "student_no": "30YNEWK009Z"}], "warnings": [{"student_id": "s9", "date": "2026-09-01", "offence": "Hair", "prefect_name": "X"}], "sheets": ["Year4 Namelist"]}
assert importers.save_vwts(parsed, True, False) == {"students": 1, "warnings": 1}
assert importers.save_vwts(parsed, True, True) == {"students": 1, "warnings": 0}
# admin: users, csv import, role and dept changes, a void
r = T.post("/api/admin/users/import", files={"file": ("u.csv", b"email,name,role,class,reg,dept,position\nn@x.sg,New N,prefect,3C,9,Communications,Chair\np@x.sg,Dup,prefect,,,,\n")}, headers=H).json()
assert [x["email"] for x in r["created"]] == ["n@x.sg"] and r["skipped"][0]["why"] == "already has a login", r
us = {u["email"]: u for u in T.get("/api/admin/users").json()["users"]}; assert us["n@x.sg"]["position"] == "Chair" and us["n@x.sg"]["reg"] == 9
assert T.patch("/api/admin/users/" + us["n@x.sg"]["id"], json={"role": "exco", "dept": "EXCO", "active": False}, headers=H).status_code == 200
with db.tx() as con:
    wid = con.execute("SELECT id FROM warnings WHERE student_id = 's9'").fetchone()[0]
assert S.post(f"/api/warnings/{wid}/void", headers=H).status_code == 403          # only teachers and exco void
assert T.post(f"/api/warnings/{wid}/void", headers=H).status_code == 200
with db.tx() as con:
    assert con.execute("SELECT voided FROM warnings WHERE id = ?", (wid,)).fetchone()["voided"] == 1
assert S.get("/api/lines/next").status_code in (200, 403)
print("ok")
'''


def test_the_site_runs_on_postgres():
    if not available():
        return
    with tempfile.TemporaryDirectory() as d:
        env = {**os.environ, "PB_DATA_DIR": d, "PB_CLOUD_READER": "off", "PB_DATABASE_URL": "postgresql://test/placeholder"}
        r = subprocess.run([sys.executable, "-c", PRE + SCENARIO], cwd=Path(__file__).resolve().parents[1], env=env, capture_output=True, text=True)
        assert r.returncode == 0 and r.stdout.strip().endswith("ok"), r.stdout[-2000:] + r.stderr[-4000:]


SERVERLESS_SCENARIO = r'''
import json, urllib.error
from starlette.testclient import TestClient
from backend import cli, config, db, persist
store = {}
def fake(method, path, data=None, headers=None):
    if path == "bucket": return b"{}"
    key = path.split("/", 2)[2]
    if method == "POST": store[key] = data; return b"{}"
    if method == "DELETE": store.pop(key, None); return b"{}"
    if key not in store: raise urllib.error.HTTPError("u", 404, "nf", {}, None)
    return store[key]
persist._request = fake
assert config.SERVERLESS and persist.enabled()
from backend.app import app
H = {"Origin": "http://testserver"}
cli.create_user("t@x.sg", "Teacher T", "teacher", password="password-123456", quiet=True)
T = TestClient(app, base_url="http://testserver"); assert T.post("/api/login", json={"email": "t@x.sg", "password": "password-123456"}, headers=H).status_code == 200
with db.tx() as con:
    con.execute("INSERT INTO students(id, class, reg, name, active) VALUES ('s1', '2A', 1, 'LIM KOPI', 1)")
    con.execute("INSERT INTO bookings(id, source, student_id, prefect_name, status, front_path, created_at, updated_at) VALUES ('b1','slip','s1','Prefect P','Submitted','r1_front.jpg','2026-10-24','2026-10-24')")
# a photo saved by some other instance: only in the bucket
store["uploads/r1_front.jpg"] = b"JPEGDATA"
r = T.get("/api/bookings/b1/photo/front"); assert r.status_code == 200 and r.content == b"JPEGDATA", r.status_code
# a photo this instance just wrote reaches the bucket when published
(config.UPLOAD_DIR / "r2_front.jpg").write_bytes(b"NEW")
persist.sync_once(); assert store["uploads/r2_front.jpg"] == b"NEW"
# no shared memory between instances, so reads are never cached on the server
a = T.get("/api/news"); b = T.get("/api/news"); assert "x-cache" not in a.headers and "x-cache" not in b.headers
print("ok")
'''


def test_the_site_on_vercel_style_serverless():
    if not available():
        return
    with tempfile.TemporaryDirectory() as d:
        env = {**os.environ, "PB_DATA_DIR": d, "PB_CLOUD_READER": "off", "PB_DATABASE_URL": "postgresql://test/placeholder", "VERCEL": "1",
               "PB_SECRET_KEY": "test-secret", "SUPABASE_URL": "https://x.supabase.co", "SUPABASE_SERVICE_KEY": "k"}
        r = subprocess.run([sys.executable, "-c", PRE + SERVERLESS_SCENARIO], cwd=Path(__file__).resolve().parents[1], env=env, capture_output=True, text=True)
        assert r.returncode == 0 and r.stdout.strip().endswith("ok"), r.stdout[-2000:] + r.stderr[-4000:]


RESTART_SCENARIO = r'''
import threading
db.init()
with db.tx() as con:    # a roster loaded with explicit ids (the identity counter stays at 1) and a cell holding several names
    con.execute("INSERT INTO roster_break(id, day, slot, location, prefect_name) VALUES (8, 'Mon', 'R', 'Canteen', 'Ayden Lim, Arfan Mohamed')")
    con.execute("INSERT INTO roster_posts(id, kind, week, location, prefect_name) VALUES (5, 'flag', 1, 'Parade Square', 'A One; B Two')")
errs = []
def boot():
    try: db.init()
    except Exception as e: errs.append(repr(e))
ts = [threading.Thread(target=boot) for _ in range(6)]
[t.start() for t in ts]; [t.join() for t in ts]
assert not errs, errs
with db.tx() as con:
    b = [r["prefect_name"] for r in db.rows(con.execute("SELECT prefect_name FROM roster_break ORDER BY prefect_name"))]
assert b == ["Arfan Mohamed", "Ayden Lim"], b
with db.tx() as con:   # the counter is ahead of every id, so a normal insert works
    con.execute("INSERT INTO roster_break(day, slot, location, prefect_name) VALUES ('Tue', 'R', 'Canteen', 'New Person')")
    con.execute("INSERT INTO roster_posts(kind, week, location, prefect_name) VALUES ('flag', 2, 'PS', 'C Three')")
print("ok")
'''


def test_a_restart_on_an_existing_database_neither_deadlocks_nor_trips_the_id_counter():
    if not available():
        return
    with tempfile.TemporaryDirectory() as d:
        env = {**os.environ, "PB_DATA_DIR": d, "PB_CLOUD_READER": "off", "PB_DATABASE_URL": "postgresql://test/placeholder"}
        r = subprocess.run([sys.executable, "-c", PRE + RESTART_SCENARIO], cwd=Path(__file__).resolve().parents[1], env=env, capture_output=True, text=True)
        assert r.returncode == 0 and r.stdout.strip().endswith("ok"), r.stdout[-2000:] + r.stderr[-4000:]
