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
import time
from functools import wraps

from starlette.requests import Request
from starlette.responses import JSONResponse

from . import db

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


def current_user(request: Request) -> dict | None:
    uid = request.session.get("uid")
    if not uid:
        return None
    with db.tx() as con:
        u = db.one(con.execute("SELECT id, email, name, role, class, reg, dept, position, must_change_password, active FROM users WHERE id = ?", (uid,)))
    if not u or not u["active"]:
        request.session.clear()
        return None
    return u


def require(*roles):
    """Decorator for route handlers: 401 if signed out, 403 if the role isn't allowed."""
    def deco(fn):
        @wraps(fn)
        async def wrapper(request: Request):
            u = current_user(request)
            if not u:
                return JSONResponse({"error": "Sign in first."}, status_code=401)
            if roles and u["role"] not in roles:
                return JSONResponse({"error": "Your account can't do this."}, status_code=403)
            request.state.user = u
            return await fn(request)
        return wrapper
    return deco
