"""SQLite database: schema and small helpers. One file at data/pb.db."""
from __future__ import annotations

import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime

from .config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY,
  email TEXT UNIQUE NOT NULL COLLATE NOCASE,
  name TEXT NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('prefect','standards','exco','teacher')),
  class TEXT, reg INTEGER,
  password_hash TEXT NOT NULL,
  must_change_password INTEGER NOT NULL DEFAULT 1,
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS students (
  id TEXT PRIMARY KEY,
  class TEXT NOT NULL, reg INTEGER NOT NULL, name TEXT NOT NULL,
  student_no TEXT,
  active INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS students_class ON students(class, reg);
CREATE TABLE IF NOT EXISTS warnings (
  id TEXT PRIMARY KEY,
  student_id TEXT NOT NULL REFERENCES students(id),
  offence TEXT NOT NULL,
  date TEXT NOT NULL,
  prefect_id TEXT REFERENCES users(id),
  prefect_name TEXT NOT NULL,
  location TEXT, note TEXT,
  booking_id TEXT REFERENCES bookings(id),   -- set once this warning has been counted in a booking
  voided INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS warnings_student ON warnings(student_id);
CREATE TABLE IF NOT EXISTS bookings (
  id TEXT PRIMARY KEY,
  source TEXT NOT NULL CHECK (source IN ('slip','vwts')),
  student_id TEXT NOT NULL REFERENCES students(id),
  offence TEXT, type TEXT, details TEXT, location TEXT, date TEXT, time TEXT,
  prefect_id TEXT REFERENCES users(id), prefect_name TEXT NOT NULL,
  witness TEXT,
  signature_present INTEGER, signature_ink REAL,
  front_path TEXT, back_path TEXT, ocr_json TEXT,
  status TEXT NOT NULL CHECK (status IN ('Awaiting slip','Submitted','Under review','Processed','Rejected')),
  go_date TEXT, notes TEXT,
  reviewed_by TEXT REFERENCES users(id), reviewed_at TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS bookings_student ON bookings(student_id);
CREATE INDEX IF NOT EXISTS bookings_status ON bookings(status);
CREATE TABLE IF NOT EXISTS ocr_lines (            -- line images from slips, for training the handwriting reader
  id TEXT PRIMARY KEY, read_id TEXT, booking_id TEXT,
  field TEXT NOT NULL, idx INTEGER NOT NULL, file TEXT NOT NULL,
  guess TEXT, fixed TEXT, text TEXT,                 -- what the reader read; after the word checks; the correct text
  status TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new','auto','verified','skip')),
  split TEXT NOT NULL DEFAULT 'train' CHECK (split IN ('train','test')),   -- test lines measure accuracy, never trained on
  labelled_by TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ocr_lines_status ON ocr_lines(status, split);
CREATE INDEX IF NOT EXISTS ocr_lines_read ON ocr_lines(read_id);
CREATE TABLE IF NOT EXISTS slip_reads (           -- photos analysed but not yet submitted
  id TEXT PRIMARY KEY, user_id TEXT NOT NULL, created_at TEXT NOT NULL,
  front_path TEXT, back_path TEXT, crops_path TEXT, reading_json TEXT
);
CREATE TABLE IF NOT EXISTS roster_posts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT NOT NULL, week INTEGER NOT NULL, location TEXT NOT NULL, prefect_name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS roster_break (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  day TEXT NOT NULL, slot TEXT NOT NULL, location TEXT NOT NULL, prefect_name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS roster_ic (week INTEGER PRIMARY KEY, prefect_name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events (
  id TEXT PRIMARY KEY, date TEXT NOT NULL, title TEXT NOT NULL, note TEXT, public INTEGER NOT NULL DEFAULT 1,
  end_date TEXT, time TEXT
);
CREATE TABLE IF NOT EXISTS news (
  id TEXT PRIMARY KEY, date TEXT NOT NULL, title TEXT NOT NULL, body TEXT
);
CREATE TABLE IF NOT EXISTS outbox (
  id TEXT PRIMARY KEY, created_at TEXT NOT NULL, to_addr TEXT NOT NULL,
  subject TEXT NOT NULL, body TEXT NOT NULL, kind TEXT, sent INTEGER NOT NULL DEFAULT 0, error TEXT
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
"""

DEFAULT_SETTINGS = {
    "vwts_rule": "same",          # 'same' = 3 warnings for the same offence; 'any' = 3 warnings in total
    "teacher_ic_name": "Teacher IC",
    "teacher_ic_email": "",
    "offences": "Attire|Hair|Device Misuse|Eating/Drinking|Facility Misuse",
    # Phrases prefects often write on slips: suggested in the Offence box and preferred by the slip reader.
    "term_start": "",             # Monday of week 1 of this term, so roster weeks become real dates
    "phrases": "Misuse of PLD\nUsing PLD in class\nEating in class\nEating in classroom\nEating outside designated spaces\n"
               "Drinking in class\nAttire\nImproper attire",
}


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def connect() -> sqlite3.Connection:
    con = sqlite3.connect(DB_PATH, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA journal_mode = WAL")
    return con


@contextmanager
def tx():
    con = connect()
    try:
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def _new_booking_statuses():
    """Databases from before the slip statuses were simplified: Verified and Certified both become
    Processed, and the CHECK rule is replaced (SQLite needs the table copied to do that)."""
    con = sqlite3.connect(DB_PATH, timeout=10)
    try:
        row = con.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'bookings'").fetchone()
        if not row or "'Under review'" in row[0]:
            return
        cols = [r[1] for r in con.execute("PRAGMA table_info(bookings)")]
        new_sql = (row[0].replace("'Verified','Certified'", "'Under review','Processed'")
                   .replace('CREATE TABLE "bookings"', "CREATE TABLE bookings_new").replace("CREATE TABLE bookings", "CREATE TABLE bookings_new", 1))
        sel = ", ".join("CASE WHEN status IN ('Verified','Certified') THEN 'Processed' ELSE status END" if c == "status" else c for c in cols)
        con.execute("PRAGMA foreign_keys = OFF")
        con.execute("PRAGMA legacy_alter_table = ON")
        con.executescript(f"BEGIN; {new_sql}; INSERT INTO bookings_new ({', '.join(cols)}) SELECT {sel} FROM bookings; "
                          "DROP TABLE bookings; ALTER TABLE bookings_new RENAME TO bookings; COMMIT;")
    finally:
        con.close()


def _allow_new_roles():
    """Databases made before the 'standards' role: SQLite can't change a CHECK rule in place, so the
    users table is copied into a new one with the new rule (same rows, same ids)."""
    con = sqlite3.connect(DB_PATH, timeout=10)
    try:
        row = con.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'users'").fetchone()
        if not row or "'standards'" in row[0]:
            return
        new = SCHEMA[SCHEMA.index("CREATE TABLE IF NOT EXISTS users"):SCHEMA.index(");", SCHEMA.index("CREATE TABLE IF NOT EXISTS users")) + 2]
        con.execute("PRAGMA foreign_keys = OFF")
        con.execute("PRAGMA legacy_alter_table = ON")
        con.executescript("BEGIN;" + new.replace("IF NOT EXISTS users", "users_new") +
                          "INSERT INTO users_new SELECT id, email, name, role, class, reg, password_hash, must_change_password, active, created_at FROM users;"
                          "DROP TABLE users; ALTER TABLE users_new RENAME TO users; COMMIT;")
    finally:
        con.close()


def init():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    _allow_new_roles()
    _new_booking_statuses()
    with tx() as con:
        con.executescript(SCHEMA)
        for table, col in (("ocr_lines", "fixed TEXT"), ("events", "end_date TEXT"), ("events", "time TEXT"), ("bookings", "reviewed_at TEXT")):
            try:   # databases made before these columns existed
                con.execute(f"ALTER TABLE {table} ADD COLUMN {col}")
            except Exception:
                pass
        for k, v in DEFAULT_SETTINGS.items():
            con.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (k, v))


def settings(con) -> dict:
    return {r["key"]: r["value"] for r in con.execute("SELECT key, value FROM settings")}


def rows(cur) -> list[dict]:
    return [dict(r) for r in cur.fetchall()]


def one(cur) -> dict | None:
    r = cur.fetchone()
    return dict(r) if r else None
