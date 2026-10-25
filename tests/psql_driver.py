"""A stand-in Postgres driver for tests, so the database layer can be exercised against a real Postgres server on a
machine that has the server programs but not the psycopg package. It talks to one long-lived psql process.

Set PB_TEST_PG to the psql command prefix, e.g. "runuser -u postgres -- psql -h /tmp/pgsock -p 54329 -d postgres".
It is only ever used by tests; the site uses psycopg.
"""
import json
import os
import re
import shlex
import subprocess

END = "__END__"


def available() -> bool:
    return bool(os.environ.get("PB_TEST_PG"))


def _lit(v) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, (int, float)):
        return repr(v)
    if "\x00" in str(v):
        raise ValueError("Postgres text can't hold a NUL character")
    return "'" + str(v).replace("'", "''") + "'"


class PsqlDriver:
    def __init__(self):
        cmd = shlex.split(os.environ["PB_TEST_PG"]) + ["-X", "-q", "-A", "-t"]
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.intx = False
        self.started = False

    def _talk(self, text: str) -> str:
        self.p.stdin.write(text.rstrip().rstrip(";") + ";\n\\echo " + END + "\n")
        self.p.stdin.flush()
        out = []
        while True:
            line = self.p.stdout.readline()
            if not line:
                raise RuntimeError("psql stopped: " + "".join(out))
            if line.strip() == END:
                break
            out.append(line)
        lines = [l for l in out if not re.match(r"(NOTICE|WARNING|DETAIL|HINT|LINE \d+|CONTEXT|QUERY):", l)]
        if any(l.startswith("ERROR:") for l in lines):
            raise RuntimeError("".join(lines).strip())
        return "".join(lines)

    def _begin(self, write):
        """Same rules as the real driver: session search_path once, BEGIN only when a request first writes."""
        if not self.started:
            self._talk("SET search_path TO hub")
            self.started = True
        if write and not self.intx:
            self._talk("BEGIN")
            self.intx = True

    def _fill(self, sql, params):
        it = iter(params or [])
        return re.sub(r"%%|%s", lambda m: "%" if m.group(0) == "%%" else _lit(next(it)), sql) if params else sql

    def run(self, sql, params):
        from backend.db import is_write
        self._begin(is_write(sql))
        text = self._fill(sql, params).strip().rstrip(";")
        head = text.split(None, 1)[0].upper()
        try:
            if head in ("SELECT", "WITH") and not re.search(r"\b(INSERT|UPDATE|DELETE)\b", text.split("SELECT", 1)[0], re.I):
                raw = self._talk(f"SELECT coalesce(json_agg(t), '[]'::json) FROM ({text}) t")
                rows = json.loads(raw or "[]", object_pairs_hook=lambda p: p)
                cols = [k for k, _ in rows[0]] if rows else []
                return cols, [tuple(v for _, v in r) for r in rows], len(rows)
            if head in ("INSERT", "UPDATE", "DELETE"):
                raw = self._talk(f"WITH r AS ({text} RETURNING 1) SELECT count(*) FROM r")
                return [], [], int(raw.strip() or 0)
            self._talk(text)
            return [], [], -1
        except RuntimeError:
            raise

    def runmany(self, sql, seq):
        self._begin(True)
        total = 0
        for row in seq:
            total += self.run(sql, list(row))[2]
        return [], [], total

    def commit(self):
        if self.intx:
            self._talk("COMMIT")
        self.intx = False

    def rollback(self):
        if self.intx:
            self._talk("ROLLBACK")
        self.intx = False

    def close(self):
        try:
            self.p.stdin.close()
            self.p.wait(timeout=5)
        except Exception:
            self.p.kill()
