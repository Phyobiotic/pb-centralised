"""Admin commands.

  python -m backend.cli create-user teacher.ic@ri.edu.sg "Ms Teacher" teacher
  python -m backend.cli create-user prefect@students.ri.edu.sg "Jordan Ng Kai Wen" exco --class 4A --reg 12
  python -m backend.cli import-namelist "Verbal Warning Tracking System.xlsx" [--warnings]
  python -m backend.cli import-roster "RIPB Duty Roster 2026 Term 3.xlsx"
  python -m backend.cli import-users users.csv          # columns: email,name,role,class,reg[,dept,position]
  python -m backend.cli reset-password someone@ri.edu.sg
  python -m backend.cli push-models                     # send the trained character model to the hosted site (needs SUPABASE_* in .env)
  python -m backend.cli backup [folder]                 # a safe copy of the database (default data/backups)
  python -m backend.cli set-admin someone@ri.edu.sg [--off]     (full teacher powers on top of their own role)
  python -m backend.cli set-role someone@ri.edu.sg exco [--name "Full Name"] [--class 3C] [--reg 23] [--dept EXCO] [--position "Spirits Head"]
"""
import argparse
import csv
import getpass
import secrets
import sys

from . import auth, db, importers


def create_user(email, name, role, cls=None, reg=None, password=None, quiet=False, dept=None, position=None):
    if role not in auth.ROLES:
        raise SystemExit(f"role must be one of {auth.ROLES}")
    pw = password or secrets.token_urlsafe(9)
    with db.tx() as con:
        if con.execute("SELECT 1 FROM users WHERE email = ?", (email.lower(),)).fetchone():
            if dept or position:      # already has an account: just fill in the department and position
                con.execute("UPDATE users SET dept = COALESCE(NULLIF(?, ''), dept), position = COALESCE(NULLIF(?, ''), position) WHERE email = ?",
                            ((dept or "").strip(), (position or "").strip(), email.lower()))
            print(f"skip: {email} already exists" + (" (department updated)" if dept or position else ""))
            return None
        con.execute("INSERT INTO users(id, email, name, role, class, reg, dept, position, password_hash, must_change_password, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (db.new_id(), email.lower(), name, role, (cls or "").upper() or None, reg, (dept or "").strip() or None, (position or "").strip() or None,
                     auth.hash_password(pw), 0 if password else 1, db.now()))
    if not quiet:
        print(f"created {role} {email}" + ("" if password else f"  temporary password: {pw}"))
    return pw


def main(argv=None):
    db.init()
    ap = argparse.ArgumentParser(prog="python -m backend.cli")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("create-user"); p.add_argument("email"); p.add_argument("name"); p.add_argument("role", choices=auth.ROLES)
    p.add_argument("--class", dest="cls"); p.add_argument("--reg", type=int); p.add_argument("--set-password", action="store_true")
    p = sub.add_parser("import-namelist"); p.add_argument("xlsx"); p.add_argument("--warnings", action="store_true"); p.add_argument("--replace", action="store_true")
    p = sub.add_parser("import-roster"); p.add_argument("xlsx")
    p = sub.add_parser("import-users"); p.add_argument("csv")
    p = sub.add_parser("reset-password"); p.add_argument("email")
    p = sub.add_parser("backup"); p.add_argument("folder", nargs="?")
    sub.add_parser("push-models")
    p = sub.add_parser("migrate"); p.add_argument("sqlite_file", nargs="?")
    p = sub.add_parser("import-wc"); p.add_argument("file")
    p = sub.add_parser("set-admin"); p.add_argument("email"); p.add_argument("--off", action="store_true")
    p = sub.add_parser("set-role"); p.add_argument("email"); p.add_argument("role", choices=auth.ROLES)
    p.add_argument("--name"); p.add_argument("--class", dest="cls"); p.add_argument("--reg", type=int); p.add_argument("--dept"); p.add_argument("--position")
    a = ap.parse_args(argv)

    if a.cmd == "create-user":
        pw = None
        if a.set_password:
            pw = getpass.getpass("Password: ")
            if prob := auth.password_problem(pw):
                raise SystemExit(prob)
        create_user(a.email, a.name, a.role, a.cls, a.reg, pw)
    elif a.cmd == "import-namelist":
        parsed = importers.parse_vwts(open(a.xlsx, "rb").read())
        print(f"found {len(parsed['students'])} students, {len(parsed['warnings'])} warnings in {parsed['sheets']}")
        print(importers.save_vwts(parsed, a.warnings, a.replace))
    elif a.cmd == "import-roster":
        print(importers.save_roster(importers.parse_roster(open(a.xlsx, "rb").read())))
    elif a.cmd == "import-users":
        with open(a.csv, newline="", encoding="utf-8-sig") as f:
            out = []
            for r in csv.DictReader(f):
                pw = create_user(r["email"].strip(), r["name"].strip(), r["role"].strip().lower(), r.get("class"),
                                 int(r["reg"]) if (r.get("reg") or "").strip() else None, quiet=True,
                                 dept=r.get("dept"), position=r.get("position"))
                if pw:
                    out.append((r["email"].strip(), pw))
        with open("new-passwords.csv", "w", newline="") as f:
            csv.writer(f).writerows([("email", "temporary_password"), *out])
        print(f"created {len(out)} users; temporary passwords written to new-passwords.csv (hand them out, then delete the file)")
    elif a.cmd == "migrate":
        from pathlib import Path
        from . import config, migrate, persist
        src = Path(a.sqlite_file) if a.sqlite_file else config.DB_PATH
        print(f"Copying {src} into Postgres ...")
        migrate.copy(src)
        if persist.enabled():
            print("Sending slip photos and models to the Supabase bucket ...")
            persist.sync_once()
        print("Done. Run it again any time: rows already copied are skipped.")
    elif a.cmd == "push-models":
        from . import persist
        persist.push_models()
    elif a.cmd == "backup" and db.IS_PG:
        import csv
        import shutil
        from datetime import datetime
        from pathlib import Path
        from . import config
        base = Path(a.folder) if a.folder else config.DATA_DIR / "backups"
        out = base / f"pb-{datetime.now():%Y%m%d-%H%M}"
        out.mkdir(parents=True, exist_ok=True)
        with db.tx() as con:
            names = [r[0] for r in con.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = 'hub' ORDER BY 1")]
            for t in names:
                cur = con.execute(f"SELECT * FROM {t}")
                rows = cur.fetchall()
                with open(out / f"{t}.csv", "w", newline="", encoding="utf-8") as f:
                    w = csv.writer(f)
                    w.writerow(rows[0].keys() if rows else [d[0] for d in (cur.description or [])])
                    w.writerows([tuple(r) for r in rows])
        for old in sorted(p for p in base.glob("pb-*") if p.is_dir())[:-14]:
            shutil.rmtree(old, ignore_errors=True)
        print(f"saved {len(names)} tables as CSV files in", out)
    elif a.cmd == "backup":
        import sqlite3
        from datetime import datetime
        from pathlib import Path
        from . import config
        out = Path(a.folder) if a.folder else config.DATA_DIR / "backups"
        out.mkdir(parents=True, exist_ok=True)
        dest = out / f"pb-{datetime.now():%Y%m%d-%H%M}.db"
        src, dst = sqlite3.connect(config.DB_PATH), sqlite3.connect(dest)
        with dst:
            src.backup(dst)          # consistent even while the site is running
        for old in sorted(out.glob("pb-*.db"))[:-14]:    # keep the newest 14
            old.unlink()
        print("saved", dest)
    elif a.cmd == "reset-password":
        pw = secrets.token_urlsafe(9)
        with db.tx() as con:
            n = con.execute("UPDATE users SET password_hash = ?, must_change_password = 1 WHERE email = ?", (auth.hash_password(pw), a.email.lower())).rowcount
        print(f"temporary password: {pw}" if n else "no such user")
    elif a.cmd == "import-wc":
        from . import wc
        with open(a.file, "rb") as fh:
            committees = wc.parse(fh.read(), a.file)
        with db.tx() as con:
            rep = wc.apply(con, committees)
        for c in rep["committees"]:
            print(f"{c['name']} (head: {c['head'] or '?'}): {c['members']} of {c['of']} matched")
        for x in rep["unmatched"]:
            print(f"  no login found for {x['name']} ({x['committee']})")
        for x in rep["heads_unclear"]:
            print(f"  couldn't tell who {x['head']} is ({x['committee']}): set the head in Admin")
    elif a.cmd == "set-admin":
        with db.tx() as con:
            n = con.execute("UPDATE users SET admin = ? WHERE email = ?", (0 if a.off else 1, a.email.lower())).rowcount
        print((f"{a.email}: admin " + ("off" if a.off else "on")) if n else "no such user")
    elif a.cmd == "set-role":
        with db.tx() as con:
            n = con.execute("UPDATE users SET role = ? WHERE email = ?", (a.role, a.email.lower())).rowcount
            if n and a.name:
                con.execute("UPDATE users SET name = ? WHERE email = ?", (a.name.strip(), a.email.lower()))
            if n and a.cls:
                con.execute("UPDATE users SET class = ? WHERE email = ?", (a.cls.strip().upper(), a.email.lower()))
            if n and a.dept:
                con.execute("UPDATE users SET dept = ? WHERE email = ?", (a.dept.strip(), a.email.lower()))
            if n and a.position:
                con.execute("UPDATE users SET position = ? WHERE email = ?", (a.position.strip(), a.email.lower()))
            if n and a.reg is not None:
                con.execute("UPDATE users SET reg = ? WHERE email = ?", (a.reg, a.email.lower()))
            u = db.one(con.execute("SELECT name, role, class, reg FROM users WHERE email = ?", (a.email.lower(),)))
        print(f"{a.email}: {u['name']}, {u['role']}" + (f", {u['class']} ({u['reg']})" if u["class"] else "") if n else "no such user")


if __name__ == "__main__":
    main(sys.argv[1:])
