"""The database: schema and small helpers.

On a laptop it is SQLite, one file at data/pb.db. When PB_DATABASE_URL is set it is Postgres instead (Supabase), in
its own schema "hub" so the tables sit apart from Gryphon's Lair's and are not reachable through Supabase's public
API. The rest of the code writes SQL once, with ? placeholders; this module adapts it for Postgres.
"""
from __future__ import annotations

import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime

from .config import DATABASE_URL, DB_PATH

IS_PG = bool(DATABASE_URL)
PG_SCHEMA = "hub"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY,
  email TEXT UNIQUE NOT NULL COLLATE NOCASE,
  name TEXT NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('prefect','standards','exco','teacher')),
  class TEXT, reg INTEGER,
  dept TEXT, position TEXT,
  password_hash TEXT NOT NULL,
  must_change_password INTEGER NOT NULL DEFAULT 1,
  active INTEGER NOT NULL DEFAULT 1,
  admin INTEGER NOT NULL DEFAULT 0,
  wc TEXT, wc_head INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS students (
  id TEXT PRIMARY KEY,
  class TEXT NOT NULL, reg INTEGER NOT NULL, name TEXT NOT NULL,
  student_no TEXT,
  active INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS students_class ON students(class, reg);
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
CREATE TABLE IF NOT EXISTS duty_attendance (       -- exco marks who turned up for a duty on a date
  date TEXT NOT NULL, duty TEXT NOT NULL, prefect_name TEXT NOT NULL, status TEXT NOT NULL,
  marked_by TEXT, marked_at TEXT, PRIMARY KEY (date, duty, prefect_name)
);
CREATE TABLE IF NOT EXISTS events (
  id TEXT PRIMARY KEY, date TEXT NOT NULL, title TEXT NOT NULL, note TEXT, public INTEGER NOT NULL DEFAULT 1,
  end_date TEXT, time TEXT,
  owner_id TEXT, dept TEXT, scope TEXT NOT NULL DEFAULT 'board',
  meeting INTEGER NOT NULL DEFAULT 0, agenda TEXT                 -- a board meeting has its own page: agenda and attendance
);
CREATE TABLE IF NOT EXISTS meeting_attendance (                   -- who came to a board meeting; each standing comm's chair or sec marks their own
  event_id TEXT NOT NULL, user_id TEXT NOT NULL, status TEXT NOT NULL, marked_by TEXT, marked_at TEXT,
  PRIMARY KEY (event_id, user_id)
);
CREATE TABLE IF NOT EXISTS meeting_items (                        -- what a board meeting needs on the day: a file, a link, or a note on where to find something
  id TEXT PRIMARY KEY, event_id TEXT NOT NULL, title TEXT NOT NULL, url TEXT, note TEXT,
  file_path TEXT, file_name TEXT, created_by TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS news (
  id TEXT PRIMARY KEY, date TEXT NOT NULL, title TEXT NOT NULL, body TEXT,
  owner_id TEXT, dept TEXT, scope TEXT NOT NULL DEFAULT 'board'
);
CREATE TABLE IF NOT EXISTS outbox (
  id TEXT PRIMARY KEY, created_at TEXT NOT NULL, to_addr TEXT NOT NULL,
  subject TEXT NOT NULL, body TEXT NOT NULL, kind TEXT, sent INTEGER NOT NULL DEFAULT 0, error TEXT
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
-- working committees (events like Orientation or Elections) that prefects join on top of their standing department
CREATE TABLE IF NOT EXISTS working_committees (name TEXT PRIMARY KEY, head TEXT);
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


# ---------------------------------------------------------------- Postgres adapter
def _row_class(cols):
    idx = {}
    for i, c in enumerate(cols):
        idx.setdefault(c, i)

    class Row(tuple):                      # like sqlite3.Row: r["name"], r[0] and dict(r) all work
        __slots__ = ()

        def __getitem__(self, k):
            return tuple.__getitem__(self, idx[k] if isinstance(k, str) else k)

        def keys(self):
            return list(cols)
    return Row


class _Cursor:
    def __init__(self, cols, rows, rowcount):
        R = _row_class(cols)
        self._rows = [R(r) for r in rows]
        self.rowcount = rowcount
        self._i = 0

    def fetchone(self):
        if self._i < len(self._rows):
            self._i += 1
            return self._rows[self._i - 1]
        return None

    def fetchall(self):
        out, self._i = self._rows[self._i:], len(self._rows)
        return out

    def __iter__(self):
        return iter(self.fetchall())


def to_pg(sql: str, has_params: bool) -> str:
    """SQLite-style SQL to Postgres: ? becomes %s (and a literal % is doubled); INSERT OR IGNORE becomes ON CONFLICT DO NOTHING."""
    if re.search(r"\bINSERT\s+OR\s+REPLACE\b", sql, re.I):
        raise ValueError("write the upsert as INSERT ... ON CONFLICT (...) DO UPDATE, which both databases understand")
    if re.match(r"\s*INSERT\s+OR\s+IGNORE\b", sql, re.I):
        sql = re.sub(r"INSERT\s+OR\s+IGNORE", "INSERT", sql, count=1, flags=re.I).rstrip().rstrip(";") + " ON CONFLICT DO NOTHING"
    return sql.replace("%", "%%").replace("?", "%s") if has_params else sql


def _plain(v):
    """Python values Postgres drivers don't take as they are: booleans (our flags are 0/1 integers) and numpy numbers."""
    if isinstance(v, bool):
        return int(v)
    if type(v).__module__ == "numpy" and hasattr(v, "item"):
        return v.item()
    return v


def is_write(sql: str) -> bool:
    """True for statements that need a transaction around them (anything but a plain read)."""
    t = sql.lstrip().split(None, 1)[0].upper() if sql.strip() else ""
    if t in ("SELECT", "SHOW"):
        return False
    if t == "WITH":
        return bool(re.search(r"\b(INSERT|UPDATE|DELETE)\b", sql, re.I))
    return True


# Transaction pooler (port 6543) may hand every statement a different backend, so session settings don't stick there.
POOLED_TX = ":6543/" in (DATABASE_URL or "")


class _PsycopgDriver:
    """One connection per thread, kept between requests, in autocommit. Reads go out as single statements (one round
    trip each); BEGIN is sent only when a request first writes, and COMMIT only if it did. The search path is set once
    per connection (per transaction, with SET LOCAL, behind a transaction pooler)."""
    def __init__(self):
        self.conn, self.intx = None, False

    def _connect(self):
        import psycopg
        self.conn = psycopg.connect(DATABASE_URL, autocommit=True, prepare_threshold=None, connect_timeout=15)
        self.intx = False
        if not POOLED_TX:
            self.conn.execute(f"SET search_path TO {PG_SCHEMA}")

    def _run(self, fn, write):
        import psycopg
        for attempt in (0, 1):
            fresh = not self.intx
            try:
                if self.conn is None or self.conn.closed:
                    self._connect()
                cur = self.conn.cursor()
                if (write or POOLED_TX) and not self.intx:
                    cur.execute("BEGIN")
                    self.intx = True
                    if POOLED_TX:
                        cur.execute(f"SET LOCAL search_path TO {PG_SCHEMA}")
                return fn(cur)
            except (psycopg.OperationalError, psycopg.InterfaceError):
                self.close()
                if attempt or not fresh:      # a pooler may have dropped an idle connection: retry once, only before the request has written
                    raise

    def run(self, sql, params):
        def go(cur):
            cur.execute(sql, params or None)
            cols = [d.name for d in cur.description] if cur.description else []
            return cols, (cur.fetchall() if cur.description else []), cur.rowcount
        return self._run(go, is_write(sql))

    def runmany(self, sql, seq):
        def go(cur):
            cur.executemany(sql, seq)
            return [], [], cur.rowcount
        return self._run(go, True)

    def _end(self, word):
        if self.intx and self.conn is not None and not self.conn.closed:
            try:
                self.conn.execute(word)
            finally:
                self.intx = False
        self.intx = False

    def commit(self):
        self._end("COMMIT")

    def rollback(self):
        self._end("ROLLBACK")

    def close(self):
        try:
            if self.conn is not None:
                self.conn.close()
        except Exception:
            pass
        self.conn, self.intx = None, False


class PgConn:
    """The part of the sqlite3 connection API this app uses, over any driver with run / runmany / commit / rollback."""
    def __init__(self, driver):
        self.d = driver

    def execute(self, sql, params=()):
        params = [_plain(p) for p in (params or ())]
        return _Cursor(*self.d.run(to_pg(sql, bool(params)), params))

    def executemany(self, sql, seq):
        seq = [tuple(_plain(p) for p in row) for row in seq]
        if not seq:
            return _Cursor([], [], 0)
        return _Cursor(*self.d.runmany(to_pg(sql, True), seq))

    def executescript(self, script):
        for stmt in [x.strip() for x in script.split(";") if x.strip()]:
            self.d.run(stmt, None)

    def commit(self):
        self.d.commit()

    def rollback(self):
        self.d.rollback()

    def close(self):       # the connection itself stays open for the next request
        pass


_local = threading.local()
_driver_factory = _PsycopgDriver            # tests swap this


def _pg() -> PgConn:
    d = getattr(_local, "driver", None)
    if d is None:
        d = _local.driver = _driver_factory()
    return PgConn(d)


# ---------------------------------------------------------------- connections
def connect():
    if IS_PG:
        return _pg()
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
                          "INSERT INTO users_new(id, email, name, role, class, reg, password_hash, must_change_password, active, created_at) SELECT id, email, name, role, class, reg, password_hash, must_change_password, active, created_at FROM users;"
                          "DROP TABLE users; ALTER TABLE users_new RENAME TO users; COMMIT;")
    finally:
        con.close()


def pg_schema() -> str:
    """The same tables, written for Postgres."""
    t = SCHEMA.replace(" COLLATE NOCASE", "").replace("INTEGER PRIMARY KEY AUTOINCREMENT", "BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY")
    t = re.sub(r"\bREAL\b", "DOUBLE PRECISION", t)
    t = re.sub(r"--[^\n]*", "", t)          # comments hold semicolons now and then; the statements are split on them
    return t + "\nCREATE UNIQUE INDEX IF NOT EXISTS users_email_lower ON users (lower(email));"


_NAME_SEP = re.compile(r"\s*(?:[\n\r;,]|\s&\s|\s+/\s+|\s+and\s+)\s*", re.I)


def split_names(text) -> list[str]:
    """One spreadsheet cell can hold several names ("Ayden Lim, Arfan Mohamed, Xie Xinrui" or one per line): one entry per person."""
    return [n for n in (x.strip() for x in _NAME_SEP.split(str(text or ""))) if len(n) >= 2 and n not in ("/", "-")]


def _split_roster_names(con):
    """Rosters loaded before names were split: give each person in a joined cell their own row, so each can be marked."""
    for table, cols in (("roster_posts", ("kind", "week", "location")), ("roster_break", ("day", "slot", "location"))):
        todo = [(r, split_names(r["prefect_name"])) for r in rows(con.execute(f"SELECT id, {', '.join(cols)}, prefect_name FROM {table}"))]
        todo = [(r, parts) for r, parts in todo if len(parts) > 1]
        if not todo:
            continue
        nxt = (con.execute(f"SELECT COALESCE(MAX(id), 0) AS m FROM {table}").fetchone()["m"]) + 1
        for r, parts in todo:
            for n in parts:      # explicit ids: on Postgres the identity sequence can lag behind rows that were imported with ids
                con.execute(f"INSERT INTO {table}(id, {', '.join(cols)}, prefect_name) VALUES ({', '.join('?' * (len(cols) + 2))})", (nxt, *[r[c] for c in cols], n))
                nxt += 1
            con.execute(f"DELETE FROM {table} WHERE id = ?", (r["id"],))


_PG_NEW_COLUMNS = (("news", "owner_id TEXT"), ("news", "dept TEXT"), ("news", "scope TEXT NOT NULL DEFAULT 'board'"),   # a database made before these existed
                   ("users", "admin INTEGER NOT NULL DEFAULT 0"), ("events", "meeting INTEGER NOT NULL DEFAULT 0"), ("events", "agenda TEXT"),
                   ("users", "wc TEXT"), ("users", "wc_head INTEGER NOT NULL DEFAULT 0"))


def init():
    if IS_PG:
        with tx() as con:
            # Every cold-started serverless instance runs this at once. Serialise them (a transaction-level lock, which the
            # pooler allows), and only take ALTER TABLE's heavy lock when a column is really missing.
            con.execute("SELECT pg_advisory_xact_lock(727274)")
            con.d.run(f"CREATE SCHEMA IF NOT EXISTS {PG_SCHEMA}", None)
            con.executescript(pg_schema())
            have = {(r["table_name"], r["column_name"]) for r in rows(con.execute(
                "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = ?", (PG_SCHEMA,)))}
            for table, col in _PG_NEW_COLUMNS:
                if (table, col.split()[0]) not in have:
                    con.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {col}")
            for k, v in DEFAULT_SETTINGS.items():
                con.execute("INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT DO NOTHING", (k, v))
            _split_roster_names(con)
            for table in ("roster_posts", "roster_break"):      # keep the identity counters ahead of the existing ids
                con.execute(f"SELECT setval(pg_get_serial_sequence('{PG_SCHEMA}.{table}', 'id'), (SELECT COALESCE(MAX(id), 0) + 1 FROM {table}), false)")
        return
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    _allow_new_roles()
    _new_booking_statuses()
    with tx() as con:
        con.executescript(SCHEMA)
        for table, col in (("ocr_lines", "fixed TEXT"), ("events", "end_date TEXT"), ("events", "time TEXT"), ("bookings", "reviewed_at TEXT"),
                           ("users", "dept TEXT"), ("users", "admin INTEGER NOT NULL DEFAULT 0"), ("users", "wc TEXT"), ("users", "wc_head INTEGER NOT NULL DEFAULT 0"), ("users", "position TEXT"), ("events", "owner_id TEXT"), ("events", "dept TEXT"),
                           ("events", "scope TEXT NOT NULL DEFAULT 'board'"), ("events", "meeting INTEGER NOT NULL DEFAULT 0"), ("events", "agenda TEXT"), ("news", "owner_id TEXT"), ("news", "dept TEXT"),
                           ("news", "scope TEXT NOT NULL DEFAULT 'board'")):
            try:   # databases made before these columns existed
                con.execute(f"ALTER TABLE {table} ADD COLUMN {col}")
            except Exception:
                pass
        for k, v in DEFAULT_SETTINGS.items():
            con.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (k, v))
        _split_roster_names(con)


def settings(con) -> dict:
    return {r["key"]: r["value"] for r in con.execute("SELECT key, value FROM settings")}


def rows(cur) -> list[dict]:
    return [dict(r) for r in cur.fetchall()]


def one(cur) -> dict | None:
    r = cur.fetchone()
    return dict(r) if r else None
