"""Calendar visibility and standards access, run against a throw-away database in a fresh process."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = r'''
from starlette.testclient import TestClient
from backend import auth, cli, db
from backend.app import app
db.init()
for em, nm, role, dept in (("a@x.sg", "Prefect A", "prefect", "Communications"), ("b@x.sg", "Prefect B", "prefect", "Communications"),
                           ("c@x.sg", "Prefect C", "prefect", "Raffles Rapport"), ("s@x.sg", "Standards S", "standards", "Student Standards"),
                           ("e@x.sg", "Exco E", "exco", "EXCO")):
    cli.create_user(em, nm, role, password="password-123456", quiet=True, dept=dept)
def login(em):
    c = TestClient(app, base_url="http://testserver"); r = c.post("/api/login", json={"email": em, "password": "password-123456"}, headers={"Origin": "http://testserver"}); assert r.status_code == 200, r.text; return c
H = {"Origin": "http://testserver"}
A, B, C, S, E = (login(x) for x in ("a@x.sg", "b@x.sg", "c@x.sg", "s@x.sg", "e@x.sg"))
mk = lambda c, t, sc: c.post("/api/events", json={"title": t, "date": "2026-11-05", "scope": sc}, headers=H)
assert mk(A, "mine", "me").status_code == 200
assert mk(A, "comms", "dept").status_code == 200
assert mk(A, "board by prefect", "board").status_code == 403          # only exco/teachers add board events
assert mk(E, "everyone", "board").status_code == 200
seen = lambda c: sorted(e["title"] for e in c.get("/api/calendar?from=2026-11-01&to=2026-11-30").json()["events"])
assert seen(A) == ["comms", "everyone", "mine"], seen(A)
assert seen(B) == ["comms", "everyone"], seen(B)                      # same department, can't see A's personal one
assert seen(C) == ["everyone"], seen(C)                               # other department sees only the board's
ev = {e["title"]: e["id"] for e in A.get("/api/calendar?from=2026-11-01&to=2026-11-30").json()["events"]}
assert B.delete("/api/events/" + ev["comms"], headers=H).status_code == 403   # only the owner (or exco) deletes
assert E.delete("/api/events/" + ev["comms"], headers=H).status_code == 200
# standards: VWTS side of admin only
assert S.get("/api/admin/settings").json()["settings"].keys() == {"vwts_rule", "phrases"}
assert S.put("/api/admin/settings", json={"vwts_rule": "any", "teacher_ic_email": "evil@x.sg"}, headers=H).status_code == 200
assert E.get("/api/admin/settings").json()["settings"]["teacher_ic_email"] != "evil@x.sg"
assert S.get("/api/admin/users").status_code == 403 and S.post("/api/admin/roster", headers=H).status_code == 403
assert C.get("/api/admin/settings").status_code == 403
print("ok")
'''


def test_event_scopes_and_standards_access():
    with tempfile.TemporaryDirectory() as d:
        env = {**os.environ, "PB_DATA_DIR": d, "PB_CLOUD_READER": "off"}
        r = subprocess.run([sys.executable, "-c", SCRIPT], cwd=Path(__file__).resolve().parents[1], env=env, capture_output=True, text=True)
        assert r.returncode == 0 and r.stdout.strip().endswith("ok"), r.stdout + r.stderr


IMPORT_SCRIPT = r'''
import io, os
from starlette.testclient import TestClient
os.environ.update(PB_FIRST_TEACHER_EMAIL="t@x.sg", PB_FIRST_TEACHER_NAME="Teacher T", PB_FIRST_TEACHER_PASSWORD="first-pass-123")
from backend.app import app
H = {"Origin": "http://testserver"}
c = TestClient(app, base_url="http://testserver")
assert c.post("/api/login", json={"email": "t@x.sg", "password": "first-pass-123"}, headers=H).status_code == 200   # first teacher from settings
csv = "email,name,role,class,reg,dept,position\np1@x.sg,Prefect One,prefect,3C,5,Communications,Chair\nt@x.sg,Teacher T,teacher,,,,\nbad,No Email,prefect,,,,\n"
r = c.post("/api/admin/users/import", files={"file": ("u.csv", csv.encode())}, headers=H).json()
assert [x["email"] for x in r["created"]] == ["p1@x.sg"] and len(r["skipped"]) == 2 and r["created"][0]["temporary_password"], r
us = {u["email"]: u for u in c.get("/api/admin/users").json()["users"]}
assert us["p1@x.sg"]["dept"] == "Communications" and us["p1@x.sg"]["position"] == "Chair" and us["p1@x.sg"]["class"] == "3C"
print("ok")
'''


def test_first_teacher_and_csv_login_import():
    with tempfile.TemporaryDirectory() as d:
        env = {**os.environ, "PB_DATA_DIR": d, "PB_CLOUD_READER": "off"}
        r = subprocess.run([sys.executable, "-c", IMPORT_SCRIPT], cwd=Path(__file__).resolve().parents[1], env=env, capture_output=True, text=True)
        assert r.returncode == 0 and r.stdout.strip().endswith("ok"), r.stdout + r.stderr


POSTING_SCRIPT = r'''
from starlette.testclient import TestClient
from backend import cli, db
from backend.app import app
db.init()
H = {"Origin": "http://testserver"}
people = (("t@x.sg", "Teacher T", "teacher", None, None), ("sg@x.sg", "Sec Gen", "exco", "EXCO", "Secretary General"),
          ("hp@x.sg", "Head Pre", "exco", "EXCO", "Head Prefect"), ("sp@x.sg", "Spirits H", "exco", "EXCO", "Spirits Head"),
          ("ou@x.sg", "Outreach H", "exco", "EXCO", "Outreach Head"), ("cu@x.sg", "Culture H", "exco", "EXCO", "Culture Head"),
          ("a@x.sg", "Prefect A", "prefect", "Communications", None), ("r@x.sg", "Prefect R", "prefect", "Raffles Rapport", None),
          ("n@x.sg", "No Dept", "prefect", None, None))
for em, nm, role, dept, pos in people:
    cli.create_user(em, nm, role, password="password-123456", quiet=True, dept=dept, position=pos)
def login(em):
    c = TestClient(app, base_url="http://testserver"); r = c.post("/api/login", json={"email": em, "password": "password-123456"}, headers=H); assert r.status_code == 200, r.text; return c
T, SG, HP, SP, OU, CU, A, R, N = (login(p[0]) for p in people)
tg = lambda c: c.get("/api/me").json()["user"]["post_targets"]
assert tg(T)["board"] and len(tg(T)["depts"]) == 7                                   # teacher: anywhere
assert tg(SG) == {"board": True, "depts": [], "wcs": []} and tg(HP) == {"board": True, "depts": [], "wcs": []}   # secgen, HP/DHP: whole board only
assert tg(SP)["depts"] == ["Raffles Rapport", "CCAs and Houses"] and tg(SP)["board"]
assert tg(OU)["depts"] == ["Communications", "Social and Relations"]
assert tg(CU)["depts"] == ["Community Development", "Student Standards"]
assert tg(A) == {"board": False, "depts": ["Communications"], "wcs": []} and tg(N) == {"board": False, "depts": [], "wcs": []}
ev = lambda c, t, sc, dept="": c.post("/api/events", json={"title": t, "date": "2026-11-05", "scope": sc, "dept": dept}, headers=H).status_code
assert ev(T, "t-comms", "dept", "Communications") == 200 and ev(T, "t-board", "board") == 200
assert ev(SG, "sg-dept", "dept", "Communications") == 403 and ev(SG, "sg-board", "board") == 200
assert ev(OU, "ou-comms", "dept", "Communications") == 200 and ev(OU, "ou-snr", "dept", "Social and Relations") == 200
assert ev(OU, "ou-rara", "dept", "Raffles Rapport") == 403 and ev(OU, "ou-board", "board") == 200
assert ev(A, "a-comms", "dept") == 200 and ev(A, "a-rara", "dept", "Raffles Rapport") == 403 and ev(N, "n-dept", "dept") == 403
seen = lambda c: sorted(e["title"] for e in c.get("/api/calendar?from=2026-11-01&to=2026-11-30").json()["events"])
assert "t-comms" in seen(A) and "ou-comms" in seen(A) and "ou-snr" not in seen(A) and "t-comms" not in seen(R)
assert {"t-comms", "ou-comms", "ou-snr", "a-comms"} <= set(seen(OU)) and "ou-snr" in seen(T)     # a head sees their whole branch, a teacher everything
assert "ou-comms" not in seen(SP) and "ou-snr" not in seen(SG)
post = lambda c, t, sc, dept="": c.post("/api/news", json={"title": t, "body": "x", "scope": sc, "dept": dept}, headers=H).status_code
assert post(T, "n-rara", "dept", "Raffles Rapport") == 200 and post(T, "n-board", "board") == 200
assert post(SP, "n-sp-ccah", "dept", "CCAs and Houses") == 200 and post(SP, "n-sp-comms", "dept", "Communications") == 403
assert post(A, "n-a", "dept") == 200 and post(A, "n-a-board", "board") == 403 and post(R, "n-r-comms", "dept", "Communications") == 403
titles = lambda c: sorted(n["title"] for n in c.get("/api/news").json()["news"])
assert titles(R) == ["n-board", "n-rara"] and titles(A) == ["n-a", "n-board"] and "n-rara" not in titles(OU) and "n-sp-ccah" in titles(SP)
assert len(titles(T)) == 4
assert [n["title"] for n in c_pub.get("/api/public").json()["news"]] == ["n-board"] if (c_pub := TestClient(app, base_url="http://testserver")) else 0
nid = {n["title"]: n["id"] for n in A.get("/api/news").json()["news"]}
assert R.delete("/api/admin/news/" + nid["n-a"], headers=H).status_code == 403          # only who posted it, or exco and teachers
assert A.delete("/api/admin/news/" + nid["n-a"], headers=H).status_code == 200
# a teacher is made without a class or reg no.
r = T.post("/api/admin/users", json={"email": "t2@x.sg", "name": "T Two", "role": "teacher", "class": "3C", "reg": "5"}, headers=H); assert r.status_code == 200, r.text
u = next(x for x in T.get("/api/admin/users").json()["users"] if x["email"] == "t2@x.sg"); assert not u["class"] and not u["reg"]
print("ok")
'''


def test_who_can_post_events_and_announcements():
    with tempfile.TemporaryDirectory() as d:
        env = {**os.environ, "PB_DATA_DIR": d, "PB_CLOUD_READER": "off"}
        r = subprocess.run([sys.executable, "-c", POSTING_SCRIPT], cwd=Path(__file__).resolve().parents[1], env=env, capture_output=True, text=True)
        assert r.returncode == 0 and r.stdout.strip().endswith("ok"), r.stdout + r.stderr


ADMIN_SCRIPT = r'''
from starlette.testclient import TestClient
from backend import auth, cli, db
from backend.app import app
db.init()
for em, nm, role, dept in (("p@x.sg", "Phyo P", "prefect", "Communications"), ("q@x.sg", "Prefect Q", "prefect", "Raffles Rapport"),
                           ("t@x.sg", "Teacher T", "teacher", None)):
    cli.create_user(em, nm, role, password="password-123456", quiet=True, dept=dept)
H = {"Origin": "http://testserver"}
def login(em):
    c = TestClient(app, base_url="http://testserver"); assert c.post("/api/login", json={"email": em, "password": "password-123456"}, headers=H).status_code == 200; return c
P, Q, T = login("p@x.sg"), login("q@x.sg"), login("t@x.sg")
assert P.get("/api/admin/users").status_code == 403                        # a plain prefect: no Admin
assert P.get("/api/bookings?all=1").json()["bookings"] == []
assert T.patch("/api/admin/users/" + [u for u in T.get("/api/admin/users").json()["users"] if u["email"] == "p@x.sg"][0]["id"], json={"admin": True}, headers=H).status_code == 200
import time; auth.forget_users()
me = P.get("/api/me").json()["user"]
assert me["role"] == "prefect" and me["admin"] is True                      # still a prefect, with admin on top
assert me["post_targets"]["board"] is True and len(me["post_targets"]["depts"]) == 7
assert P.get("/api/admin/users").status_code == 200
r = P.post("/api/admin/users", json={"email": "new@x.sg", "name": "New Teacher", "role": "teacher"}, headers=H); assert r.status_code == 200, r.text
assert Q.patch("/api/admin/users/" + me["id"], json={"admin": False}, headers=H).status_code == 403   # a prefect can't edit admins
assert P.patch("/api/admin/users/" + me["id"], json={"admin": False}, headers=H).status_code == 400   # nor remove their own
n = Q.post("/api/news", json={"title": "q post", "body": "x", "scope": "dept", "dept": "Raffles Rapport"}, headers=H); assert n.status_code == 200, n.text
nid = [x for x in P.get("/api/news").json()["news"] if x["title"] == "q post"][0]
assert nid["can_delete"] is True                                            # an admin can delete anyone's post
assert P.delete("/api/admin/news/" + nid["id"], headers=H).status_code == 200
print("ok")
'''


def test_an_admin_keeps_their_role_and_gains_teacher_powers():
    with tempfile.TemporaryDirectory() as d:
        env = {**os.environ, "PB_DATA_DIR": d, "PB_CLOUD_READER": "off"}
        r = subprocess.run([sys.executable, "-c", ADMIN_SCRIPT], cwd=Path(__file__).resolve().parents[1], env=env, capture_output=True, text=True)
        assert r.returncode == 0 and r.stdout.strip().endswith("ok"), r.stdout + r.stderr


WC_SCRIPT = r'''
import io, openpyxl
from starlette.testclient import TestClient
from backend import auth, cli, db
from backend.app import app
db.init()
people = [("a@x.sg", "Cheang Noel"), ("b@x.sg", "Kwong Yi Ern Daniel"), ("c@x.sg", "ARFAN MOHAMED HYDER BOUNAPARTE"), ("d@x.sg", "Ivfan Tan Wei"),
          ("e@x.sg", "Sim Zhe Xi Jarod"), ("f@x.sg", "Gabriel Teoh Hong Jie")]
for em, nm in people:
    cli.create_user(em, nm, "prefect", password="password-123456", quiet=True, dept="Communications")
cli.create_user("t@x.sg", "Teacher T", "teacher", password="password-123456", quiet=True)
H = {"Origin": "http://testserver"}
def login(em):
    c = TestClient(app, base_url="http://testserver"); assert c.post("/api/login", json={"email": em, "password": "password-123456"}, headers=H).status_code == 200; return c
wb = openpyxl.Workbook(); wb.active.title = "Summary & Overview"
ws = wb.create_sheet("2027 Orientation"); ws.append(["WC Allocation: 2027 Orientation (Ivfan)"]); ws.append([]); ws.append(["S/N", "Member Name", "Pref"])
for i, n in enumerate(["Cheang Noel", "Kwong Yi Ern Daniel", "Sim Zhe Xi, Jarod", "Nobody Atall"], 1): ws.append([i, n, "1st Choice"])
ws = wb.create_sheet("2027 Prefects' Camp"); ws.append(["WC Allocation: 2027 Prefects' Camp (Vedant)"]); ws.append([]); ws.append(["S/N", "Member Name", "Pref"])
ws.append([1, "Arfan Mohamed Hyder Bonaparte", "2nd Choice"])
buf = io.BytesIO(); wb.save(buf)
T, A, C, D, F = login("t@x.sg"), login("a@x.sg"), login("c@x.sg"), login("d@x.sg"), login("f@x.sg")
r = T.post("/api/admin/wc", files={"file": ("wc.xlsx", buf.getvalue())}, headers=H); assert r.status_code == 200, r.text
rep = r.json(); got = {c["name"]: c["members"] for c in rep["committees"]}
assert got == {"2027 Orientation": 3, "2027 Prefects' Camp": 1}, rep           # the misspelt and comma'd names matched
assert [x["name"] for x in rep["unmatched"]] == ["Nobody Atall"]
users = {u["email"]: u for u in T.get("/api/admin/users").json()["users"]}
assert users["a@x.sg"]["wc"] == "2027 Orientation" and users["e@x.sg"]["wc"] == "2027 Orientation" and users["c@x.sg"]["wc"] == "2027 Prefects' Camp"
assert users["d@x.sg"]["wc"] == "2027 Orientation" and users["d@x.sg"]["position"] == "WC Chair"      # the head, found by first name
assert any(x["head"] == "Vedant" for x in rep["heads_unclear"])
auth.forget_users()
assert A.post("/api/news", json={"title": "wc news", "scope": "wc", "dept": "2027 Orientation"}, headers=H).status_code == 403   # a plain member can't post
assert D.post("/api/news", json={"title": "orientation news", "scope": "wc", "dept": "2027 Orientation"}, headers=H).status_code == 200
assert D.post("/api/news", json={"title": "x", "scope": "wc", "dept": "2027 Prefects' Camp"}, headers=H).status_code == 403
assert D.post("/api/events", json={"title": "ori day", "date": "2026-11-05", "scope": "wc", "dept": "2027 Orientation"}, headers=H).status_code == 200
titles = lambda c: sorted(n["title"] for n in c.get("/api/news").json()["news"])
assert titles(A) == ["orientation news"] and titles(C) == [] and titles(F) == []          # only that committee sees it
seen = lambda c: sorted(e["title"] for e in c.get("/api/calendar?from=2026-11-01&to=2026-11-30").json()["events"])
assert seen(A) == ["ori day"] and seen(C) == []
assert "2027 Orientation" in T.get("/api/me").json()["user"]["post_targets"]["wcs"]
assert T.post("/api/events", json={"title": "t ev", "date": "2026-11-06", "scope": "wc", "dept": "2027 Orientation"}, headers=H).status_code == 200
assert titles(T) == ["orientation news"]
# set by hand
uid = users["f@x.sg"]["id"]
assert T.patch("/api/admin/users/" + uid, json={"wc": "2027 Prefects' Camp"}, headers=H).status_code == 200
assert T.patch("/api/admin/users/" + uid, json={"position": "SC Chair, WC Sec"}, headers=H).status_code == 200
auth.forget_users()
assert login("f@x.sg").get("/api/me").json()["user"]["post_targets"]["wcs"] == ["2027 Prefects' Camp"]
print("ok")
'''


def test_working_committees_import_visibility_and_posting():
    with tempfile.TemporaryDirectory() as d:
        env = {**os.environ, "PB_DATA_DIR": d, "PB_CLOUD_READER": "off"}
        r = subprocess.run([sys.executable, "-c", WC_SCRIPT], cwd=Path(__file__).resolve().parents[1], env=env, capture_output=True, text=True)
        assert r.returncode == 0 and r.stdout.strip().endswith("ok"), r.stdout + r.stderr


CACHE_SCRIPT = r'''
from starlette.testclient import TestClient
from backend import cli, db
from backend.app import app
db.init()
cli.create_user("a@x.sg", "Prefect A", "prefect", password="password-123456", quiet=True, dept="Communications")
cli.create_user("e@x.sg", "Exco E", "exco", password="password-123456", quiet=True, dept="EXCO")
H = {"Origin": "http://testserver"}
def login(em):
    c = TestClient(app, base_url="http://testserver"); assert c.post("/api/login", json={"email": em, "password": "password-123456"}, headers=H).status_code == 200; return c
A, E = login("a@x.sg"), login("e@x.sg")
url = "/api/calendar?from=2026-11-01&to=2026-11-30"
first = A.get(url); second = A.get(url)
assert first.headers.get("x-cache") is None and second.headers.get("x-cache") == "hit" and first.json() == second.json()
assert E.get(url).headers.get("x-cache") is None                      # one person's answer is never served to another
assert E.post("/api/events", json={"title": "board thing", "date": "2026-11-05", "scope": "board"}, headers=H).status_code == 200
after = A.get(url)
assert after.headers.get("x-cache") is None and [e["title"] for e in after.json()["events"]] == ["board thing"]   # a write clears it for everyone
assert A.get("/api/admin/users").status_code == 403                    # cached or not, permissions still apply
anon = TestClient(app, base_url="http://testserver"); assert anon.get(url).headers.get("x-cache") is None   # signed out: never from the cache
print("ok")
'''


def test_read_cache_is_per_person_and_cleared_by_writes():
    with tempfile.TemporaryDirectory() as d:
        env = {**os.environ, "PB_DATA_DIR": d, "PB_CLOUD_READER": "off"}
        r = subprocess.run([sys.executable, "-c", CACHE_SCRIPT], cwd=Path(__file__).resolve().parents[1], env=env, capture_output=True, text=True)
        assert r.returncode == 0 and r.stdout.strip().endswith("ok"), r.stdout + r.stderr


ATT_SCRIPT = r'''
from starlette.testclient import TestClient
from backend import cli, db
from backend.app import app
db.init()
for em, nm, role in (("a@x.sg", "Prefect A", "prefect"), ("e@x.sg", "Exco E", "exco")):
    cli.create_user(em, nm, role, password="password-123456", quiet=True)
H = {"Origin": "http://testserver"}
def login(em):
    c = TestClient(app, base_url="http://testserver"); assert c.post("/api/login", json={"email": em, "password": "password-123456"}, headers=H).status_code == 200; return c
A, E = login("a@x.sg"), login("e@x.sg")
with db.tx() as con:
    con.execute("INSERT INTO roster_posts(kind,week,location,prefect_name) VALUES ('rs',1,'Main Gate','Prefect A')")
mark = lambda c, st: c.post("/api/attendance", json={"date": "2026-11-02", "duty": "rs", "prefect_name": "Prefect A", "status": st}, headers=H)
assert mark(A, "present").status_code == 403                           # a prefect can't mark
assert "attendance" not in A.get("/api/rosters?date=2026-11-02").json()
assert mark(E, "late").status_code == 200
got = E.get("/api/rosters?date=2026-11-02").json()
assert got["can_mark"] and got["weekday"] == "Monday" and got["attendance"] == {"rs|Prefect A": "late"}, got
assert mark(E, "present").status_code == 200 and E.get("/api/rosters?date=2026-11-02").json()["attendance"] == {"rs|Prefect A": "present"}
assert mark(E, "nonsense").status_code == 400
assert mark(E, "").status_code == 200 and E.get("/api/rosters?date=2026-11-02").json()["attendance"] == {}   # cleared
assert E.get("/api/rosters?date=2026-11-03").json()["attendance"] == {}
print("ok")
'''


def test_exco_takes_duty_attendance():
    with tempfile.TemporaryDirectory() as d:
        env = {**os.environ, "PB_DATA_DIR": d, "PB_CLOUD_READER": "off"}
        r = subprocess.run([sys.executable, "-c", ATT_SCRIPT], cwd=Path(__file__).resolve().parents[1], env=env, capture_output=True, text=True)
        assert r.returncode == 0 and r.stdout.strip().endswith("ok"), r.stdout + r.stderr


def test_attendance_summary_and_csv():
    script = ATT_SCRIPT.replace('print("ok")', """
assert mark(E, "absent").status_code == 200
r = E.get("/api/attendance?from=2026-11-01&to=2026-11-30").json()
assert r["people"] == [{"prefect_name": "Prefect A", "present": 0, "late": 0, "absent": 1, "valid": 0}] and r["log"][0]["duty_label"] == "RS morning duty", r
assert A.get("/api/attendance").status_code == 403 and A.get("/api/attendance.csv").status_code == 403
csv = E.get("/api/attendance.csv?from=2026-11-01&to=2026-11-30").text
assert "Prefect A" in csv and "absent" in csv and "RS morning duty" in csv
assert E.get("/api/attendance?from=bad&to=2026-11-30").status_code == 400
assert mark(E, "absent_valid").status_code == 200 and E.post("/api/attendance", json={"date": "2026-11-02", "duty": "flag", "prefect_name": "Prefect A", "status": "late"}, headers=H).status_code == 200
r = E.get("/api/attendance?from=2026-11-01&to=2026-11-30").json()
assert r["people"][0]["valid"] == 1 and r["people"][0]["absent"] == 0 and r["people"][0]["late"] == 1 and {x["duty_label"] for x in r["log"]} == {"RS morning duty", "Flag raising"}, r
assert "absent, valid reason" in E.get("/api/attendance.csv?from=2026-11-01&to=2026-11-30").text
print("ok")""")
    with tempfile.TemporaryDirectory() as d:
        env = {**os.environ, "PB_DATA_DIR": d, "PB_CLOUD_READER": "off"}
        r = subprocess.run([sys.executable, "-c", script], cwd=Path(__file__).resolve().parents[1], env=env, capture_output=True, text=True)
        assert r.returncode == 0 and r.stdout.strip().endswith("ok"), r.stdout + r.stderr


WEEK_SCRIPT = r'''
from starlette.testclient import TestClient
from backend import cli, db
from backend.app import app
db.init()
for em, nm, role in (("a@x.sg", "Prefect A", "prefect"), ("e@x.sg", "Exco E", "exco")):
    cli.create_user(em, nm, role, password="password-123456", quiet=True)
H = {"Origin": "http://testserver"}
def login(em):
    c = TestClient(app, base_url="http://testserver"); assert c.post("/api/login", json={"email": em, "password": "password-123456"}, headers=H).status_code == 200; return c
A, E = login("a@x.sg"), login("e@x.sg")
with db.tx() as con:
    con.execute("INSERT INTO roster_posts(kind,week,location,prefect_name) VALUES ('rs',6,'Main Gate','Prefect A')")
assert E.put("/api/admin/settings", json={"roster_term": "2026 Term 3,2026 Term 4"}, headers=H).status_code == 200
assert E.put("/api/admin/settings", json={"roster_term": "2099 Term 9"}, headers=H).status_code == 400
r = lambda c, d: c.get("/api/rosters?date=" + d).json()
assert r(A, "2026-08-03")["week"] == 6 and r(A, "2026-08-03")["term"] == "Term 3"      # every signed-in user gets the week of the date
assert r(A, "2026-09-09")["week"] is None and r(A, "2026-09-09")["holiday"] is True      # September holidays: no week
assert r(A, "2026-10-27")["week"] == 7 and r(A, "2026-10-27")["term"] == "Term 4"       # the same roster is used in term 4, whose weeks restart
assert r(A, "2026-11-02")["week"] is None and r(A, "2026-11-02")["term"] is None        # after the board's term 4 ends
assert E.put("/api/admin/settings", json={"roster_term": "2026 Term 3"}, headers=H).status_code == 200
assert r(A, "2026-10-27")["week"] is None and r(A, "2026-10-27")["term"] == "Term 4"    # a term this roster isn't for
assert E.put("/api/admin/settings", json={"roster_term": "2026 Term 3,2026 Term 4"}, headers=H).status_code == 200
assert "can_mark" not in r(A, "2026-08-03") and r(E, "2026-08-03")["can_mark"]
cal = A.get("/api/calendar?from=2026-07-27&to=2026-08-02").json()["duties"]
assert sorted({d["date"] for d in cal}) == [], cal                                         # wrong week (Jul 27 is week 5)
cal = A.get("/api/calendar?from=2026-08-03&to=2026-08-09").json()["duties"]
assert sorted({d["date"] for d in cal if d["duty"] == "RS morning duty"}) == ["2026-08-03", "2026-08-04", "2026-08-05", "2026-08-06", "2026-08-07"], cal
assert A.get("/api/calendar?from=2026-11-02&to=2026-11-08").json()["duties"] == []         # nothing after term 4 ends
assert A.get("/api/dashboard").status_code == 200
print("ok")
'''


def test_roster_weeks_follow_the_term_calendar():
    with tempfile.TemporaryDirectory() as d:
        env = {**os.environ, "PB_DATA_DIR": d, "PB_CLOUD_READER": "off"}
        r = subprocess.run([sys.executable, "-c", WEEK_SCRIPT], cwd=Path(__file__).resolve().parents[1], env=env, capture_output=True, text=True)
        assert r.returncode == 0 and r.stdout.strip().endswith("ok"), r.stdout + r.stderr


SPLIT_SCRIPT = r'''
import io, openpyxl
from backend import db, importers
db.init()
# a joined cell, in a roster loaded before names were split, becomes one row per person when the site starts
with db.tx() as con:
    con.execute("INSERT INTO roster_posts(kind, week, location, prefect_name) VALUES ('rs', 1, 'Flagraisers', 'Ayden Lim Deng Yang, Arfan Mohamed Hyder Bounaparte, Xie Xinrui')")
    con.execute("INSERT INTO roster_break(day, slot, location, prefect_name) VALUES ('Monday', '1020-1040', 'Canteen', 'Ann Tan and Bo Lim')")
db.init()
with db.tx() as con:
    fl = [r["prefect_name"] for r in db.rows(con.execute("SELECT prefect_name FROM roster_posts WHERE location = 'Flagraisers' ORDER BY prefect_name"))]
    br = sorted(r["prefect_name"] for r in db.rows(con.execute("SELECT prefect_name FROM roster_break")))
assert fl == ["Arfan Mohamed Hyder Bounaparte", "Ayden Lim Deng Yang", "Xie Xinrui"], fl
assert br == ["Ann Tan", "Bo Lim"], br
# and a new spreadsheet is split on the way in
wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Morning duty"
ws.append(["Week", "Flagraisers"]); ws.append(["Week 1", "Ayden Lim Deng Yang\nArfan Mohamed Hyder Bounaparte; Xie Xinrui"])
buf = io.BytesIO(); wb.save(buf)
got = importers.parse_roster(buf.getvalue())["posts"]
assert [p["prefect_name"] for p in got] == ["Ayden Lim Deng Yang", "Arfan Mohamed Hyder Bounaparte", "Xie Xinrui"], got
print("ok")
'''


def test_a_cell_with_several_names_gives_each_person_their_own_row():
    with tempfile.TemporaryDirectory() as d:
        env = {**os.environ, "PB_DATA_DIR": d, "PB_CLOUD_READER": "off"}
        r = subprocess.run([sys.executable, "-c", SPLIT_SCRIPT], cwd=Path(__file__).resolve().parents[1], env=env, capture_output=True, text=True)
        assert r.returncode == 0 and r.stdout.strip().endswith("ok"), r.stdout + r.stderr


MEET_SCRIPT = r'''
from starlette.testclient import TestClient
from backend import cli, db
from backend.app import app
db.init()
people = (("e@x.sg", "Exco E", "exco", "EXCO", ""), ("c@x.sg", "Chair C", "prefect", "Communications", "SC Chair"), ("m@x.sg", "Member M", "prefect", "Communications", ""),
          ("r@x.sg", "Rapport R", "prefect", "Raffles Rapport", ""), ("w@x.sg", "Wc Chair W", "prefect", "Raffles Rapport", "WC Chair"))
for em, nm, role, dept, pos in people:
    cli.create_user(em, nm, role, password="password-123456", quiet=True, dept=dept, position=pos or None)
H = {"Origin": "http://testserver"}
def login(em):
    c = TestClient(app, base_url="http://testserver"); assert c.post("/api/login", json={"email": em, "password": "password-123456"}, headers=H).status_code == 200; return c
E, C, M, R = login("e@x.sg"), login("c@x.sg"), login("m@x.sg"), login("r@x.sg")
with db.tx() as con:
    ids = {r["email"]: r["id"] for r in db.rows(con.execute("SELECT id, email FROM users"))}
# only a board-wide event becomes a meeting, and only exco/teachers can post those
assert C.post("/api/events", json={"title": "x", "date": "2026-11-03", "scope": "board", "meeting": True}, headers=H).status_code == 403
mine = E.post("/api/events", json={"title": "personal", "date": "2026-11-03", "scope": "me", "meeting": True}, headers=H).json()["id"]
assert E.get("/api/meetings/" + mine).status_code == 200 and C.get("/api/meetings/" + mine).status_code == 404   # every event has a page, for whoever it is for
mid = E.post("/api/events", json={"title": "Board meeting 4", "date": "2026-11-03", "scope": "board", "meeting": True, "public": True}, headers=H).json()["id"]
cal = {e["id"]: e for e in E.get("/api/calendar?from=2026-11-01&to=2026-11-30").json()["events"]}
assert cal[mid]["meeting"] == 1 and cal[mid]["public"] == 0                       # meetings aren't listed publicly
# agenda: exco writes it, everyone signed in reads it
assert E.put(f"/api/meetings/{mid}/agenda", json={"agenda": "1. Opening\n2. Duty roster"}, headers=H).status_code == 200
assert C.put(f"/api/meetings/{mid}/agenda", json={"agenda": "hacked"}, headers=H).status_code == 403
g = M.get(f"/api/meetings/{mid}").json()
assert g["agenda"].startswith("1. Opening") and g["groups"] == [] and not g["can_edit"]    # a plain member sees the agenda only
# the chair sees and marks only their own standing comm
cg = C.get(f"/api/meetings/{mid}").json()["groups"]
assert [x["dept"] for x in cg] == ["Communications"] and {m["name"] for m in cg[0]["members"]} == {"Chair C", "Member M"}
mark = lambda c, who, st: c.post(f"/api/meetings/{mid}/attendance", json={"user_id": ids[who], "status": st}, headers=H)
assert mark(C, "m@x.sg", "late_valid").status_code == 200 and mark(C, "c@x.sg", "present").status_code == 200
assert mark(C, "r@x.sg", "present").status_code == 403                             # another comm
assert mark(M, "m@x.sg", "present").status_code == 403                             # members can't mark
assert mark(R, "r@x.sg", "present").status_code == 403                             # a WC chair isn't an SC chair
assert mark(C, "m@x.sg", "nonsense").status_code == 400
eg = E.get(f"/api/meetings/{mid}").json()
assert {x["dept"] for x in eg["groups"]} >= {"EXCO", "Communications", "Raffles Rapport"} and eg["can_edit"]
st = {m["name"]: m["status"] for x in eg["groups"] for m in x["members"]}
assert st["Member M"] == "late_valid" and st["Chair C"] == "present" and st["Rapport R"] == ""
assert mark(E, "r@x.sg", "absent").status_code == 200 and mark(C, "m@x.sg", "").status_code == 200   # exco marks anyone; clearing works
csv = E.get(f"/api/meetings/{mid}/attendance.csv").text
assert "absent, no valid reason" in csv and "Rapport R" in csv and C.get(f"/api/meetings/{mid}/attendance.csv").status_code == 403
# a standing comm's event: its chair added it, so the chair runs the page; its members see it; other comms don't
cev = C.post("/api/events", json={"title": "Comms catch-up", "date": "2026-11-05", "scope": "dept", "dept": "Communications"}, headers=H).json()["id"]
assert M.get(f"/api/meetings/{cev}").status_code == 200 and R.get(f"/api/meetings/{cev}").status_code == 404
pg = C.get(f"/api/meetings/{cev}").json()
assert pg["can_edit"] and [x["dept"] for x in pg["groups"]] == ["Communications"] and not M.get(f"/api/meetings/{cev}").json()["can_edit"]
assert C.put(f"/api/meetings/{cev}/agenda", json={"agenda": "Plan the newsletter"}, headers=H).status_code == 200
assert M.put(f"/api/meetings/{cev}/agenda", json={"agenda": "x"}, headers=H).status_code == 403
assert C.post(f"/api/meetings/{cev}/items", data={"title": "Notes", "note": "in Drive"}, headers=H).status_code == 200
assert M.post(f"/api/meetings/{cev}/items", data={"title": "Nope", "note": "x"}, headers=H).status_code == 403
assert [i["title"] for i in M.get(f"/api/meetings/{cev}").json()["items"]] == ["Notes"]
assert C.get(f"/api/meetings/{cev}/attendance.csv").status_code == 200 and "Rapport R" not in C.get(f"/api/meetings/{cev}/attendance.csv").text
print("ok")
'''


def test_board_meetings_agenda_and_attendance_by_standing_comm():
    with tempfile.TemporaryDirectory() as d:
        env = {**os.environ, "PB_DATA_DIR": d, "PB_CLOUD_READER": "off"}
        r = subprocess.run([sys.executable, "-c", MEET_SCRIPT], cwd=Path(__file__).resolve().parents[1], env=env, capture_output=True, text=True)
        assert r.returncode == 0 and r.stdout.strip().endswith("ok"), r.stdout + r.stderr
