"""One-time copy of a local SQLite database (data/pb.db) into the Postgres one (PB_DATABASE_URL).

    pb cli migrate [path\\to\\pb.db]

Safe to run twice: rows that already exist are skipped, nothing is deleted or overwritten. A login whose email is already
in Postgres (for example the first teacher made from PB_FIRST_TEACHER_*) keeps its Postgres account, and the copied
bookings, warnings and events that pointed at the old one are pointed at it instead.
"""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from . import config, db

USER_LINKS = {"bookings": ("prefect_id", "reviewed_by"), "warnings": ("prefect_id",), "events": ("owner_id",)}


def tables() -> list[str]:
    return re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", db.SCHEMA)       # in the order that satisfies the foreign keys


def copy(src_path: Path, say=print) -> dict[str, tuple[int, int]]:
    if not db.IS_PG:
        raise SystemExit("PB_DATABASE_URL is empty, so there is nowhere to copy to. Put the Supabase address in .env first.")
    if not src_path.exists():
        raise SystemExit(f"No database at {src_path}")
    src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True)
    src.row_factory = sqlite3.Row
    have = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    db.init()
    result, idmap = {}, {}
    for t in tables():
        if t not in have:
            continue
        rows = [dict(r) for r in src.execute(f"SELECT * FROM {t}")]
        if not rows:
            result[t] = (0, 0)
            continue
        with db.tx() as con:
            pg_cols = [r[0] for r in con.execute("SELECT column_name FROM information_schema.columns WHERE table_schema = 'hub' AND table_name = ?", (t,))]
            cols = [c for c in rows[0] if c in pg_cols]
            if t == "users":                                   # same email already there: keep that account, remember the id change
                mine = {r["email"]: r["id"] for r in con.execute("SELECT id, email FROM users")}
                for r in rows:
                    if r["email"] in mine and mine[r["email"]] != r["id"]:
                        idmap[r["id"]] = mine[r["email"]]
                rows = [r for r in rows if r["id"] not in idmap]
            for r in rows:
                for c in USER_LINKS.get(t, ()):
                    if r.get(c) in idmap:
                        r[c] = idmap[r[c]]
            before = con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            con.executemany(f"INSERT INTO {t}({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))}) ON CONFLICT DO NOTHING",
                            [tuple(r[c] for c in cols) for r in rows])
            after = con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        result[t] = (len(rows), after - before)
        say(f"  {t:14} {len(rows):6} read, {after - before:6} added")
    return result
