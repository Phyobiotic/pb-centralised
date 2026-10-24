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
