"""Accounts, passwords and roles.

Roles:
  prefect    - book students, log VWTS warnings, see own bookings and duties
  standards  - prefect + see the full VWTS list (every prefect's warnings)
  exco       - prefect + full VWTS list + manage users, name list, rosters, settings and the calendar
  teacher  - process bookings (the only role that can), plus everything exco can manage
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import time
from functools import wraps

from starlette.requests import Request
from starlette.responses import JSONResponse

from . import config, db

ROLES = ("prefect", "standards", "exco", "teacher")
MANAGERS = ("exco", "teacher")
VWTS_ALL = ("standards", "exco", "teacher")   # can see every prefect's warnings
DEPTS = ("EXCO", "Student Standards", "Raffles Rapport", "Community Development", "CCAs and Houses", "Communications", "Social and Relations")


def hash_password(pw: str) -> str:
    salt = os.urandom(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(h).decode()


def verify_password(pw: str, stored: str) -> bool:
    try:
        _, s, h = stored.split("$")
        calc = hashlib.scrypt(pw.encode(), salt=base64.b64decode(s), n=2 ** 14, r=8, p=1, dklen=32)
        return hmac.compare_digest(calc, base64.b64decode(h))
    except Exception:
        return False


def password_problem(pw: str) -> str | None:
    if len(pw) < 10:
        return "Use at least 10 characters."
    return None


# Basic brute-force protection: 8 failed logins per email per 15 minutes.
_fails: dict[str, list[float]] = {}


def too_many_attempts(email: str) -> bool:
    t = time.time()
    _fails[email] = [x for x in _fails.get(email, []) if t - x < 900]
    return len(_fails[email]) >= 8


def record_fail(email: str):
    _fails.setdefault(email, []).append(time.time())


# Each exco head looks after a branch of departments. The Secretary General and the Head Prefect / Deputy Head Prefect
# have no branch: they post to the whole board only.
BRANCHES = {"spirits": ("Raffles Rapport", "CCAs and Houses"),
            "outreach": ("Communications", "Social and Relations"),
            "culture": ("Community Development", "Student Standards")}


def branch_depts(u: dict) -> tuple:
    pos = (u.get("position") or "").lower()
    return next((d for key, d in BRANCHES.items() if key in pos), ())


_WCS: dict = {"t": 0.0, "names": []}


def wc_names() -> list:
    """Every working committee (kept for a short while, since it is asked for on every request by exco and teachers)."""
    if time.time() - _WCS["t"] > USER_TTL:
        with db.tx() as con:
            _WCS["names"] = [r["name"] for r in con.execute("SELECT name FROM working_committees ORDER BY name")]
        _WCS["t"] = time.time()
    return list(_WCS["names"])


def wc_lead(u: dict) -> bool:
    """Chair or secretary of a working committee: it is written in their position, like "WC Chair" or "SC Sec, WC Sec"."""
    return bool(re.search(r"\bwc\s*(chair|sec)", (u.get("position") or "").lower()))


def sc_lead(u: dict) -> bool:
    """Chair or secretary of a standing comm (the department in their profile): "SC Chair" or "SC Sec" in their position."""
    return bool(re.search(r"\bsc\s*(chair|sec)", (u.get("position") or "").lower()))


def post_targets(u: dict | None) -> dict:
    """Where this person may post an event or an announcement: the whole board, which departments, and which working committees.
    A working comm's chair or secretary (see wc_lead) posts to their own; exco and teachers to any."""
    if not u:
        return {"board": False, "depts": [], "wcs": []}
    if power(u) == "teacher":                        # teachers aren't in a department: any of them, or everyone
        return {"board": True, "depts": list(DEPTS), "wcs": wc_names()}
    if u["role"] == "exco":
        return {"board": True, "depts": list(branch_depts(u)), "wcs": wc_names()}
    return {"board": False, "depts": [u["dept"]] if u.get("dept") else [], "wcs": [u["wc"]] if u.get("wc") and wc_lead(u) else []}


def visible_wcs(u: dict | None) -> list:
    """Working committees whose posts this person can see: their own, or all of them for exco and teachers."""
    if not u:
        return []
    if power(u) == "teacher" or u["role"] == "exco":
        return wc_names()
    return [u["wc"]] if u.get("wc") else []


def visible_depts(u: dict | None) -> list:
    """Departments whose posts this person can see."""
    if not u:
        return []
    if power(u) == "teacher":
        return list(DEPTS)
    return sorted({*([u["dept"]] if u.get("dept") else []), *(branch_depts(u) if u["role"] == "exco" else ())})


_USERS: dict = {}       # id -> (fetched at, row): saves a database trip on every request; cleared whenever users change
USER_TTL = 10.0 if config.SERVERLESS else 30.0   # on serverless each instance has its own copy, so keep it short


def forget_users():
    _USERS.clear()
    _WCS["t"] = 0.0


def power(u: dict) -> str:
    """The role whose permissions apply: an admin (a flag any account can carry, e.g. a student prefect who runs the
    site) has a teacher's powers while keeping their own role for the dashboard and what they do as a prefect."""
    return "teacher" if u.get("admin") else u["role"]


def current_user(request: Request) -> dict | None:
    uid = request.session.get("uid")
    if not uid:
        return None
    hit = _USERS.get(uid)
    if hit and time.time() - hit[0] < USER_TTL:
        u = dict(hit[1])
    else:
        with db.tx() as con:
            u = db.one(con.execute("SELECT id, email, name, role, class, reg, dept, position, must_change_password, active, admin, wc FROM users WHERE id = ?", (uid,)))
        if u:
            _USERS[uid] = (time.time(), dict(u))
    if not u or not u["active"]:
        request.session.clear()
        return None
    u["admin"] = bool(u.get("admin"))
    u["post_targets"] = post_targets(u)
    return u


def require(*roles):
    """Decorator for route handlers: 401 if signed out, 403 if the role isn't allowed."""
    def deco(fn):
        @wraps(fn)
        async def wrapper(request: Request):
            u = current_user(request)
            if not u:
                return JSONResponse({"error": "Sign in first."}, status_code=401)
            if roles and u["role"] not in roles and not u.get("admin"):
                return JSONResponse({"error": "Your account can't do this."}, status_code=403)
            request.state.user = u
            return await fn(request)
        return wrapper
    return deco
