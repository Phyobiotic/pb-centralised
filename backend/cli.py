"""Admin commands.

  python -m backend.cli create-user teacher.ic@ri.edu.sg "Ms Teacher" teacher
  python -m backend.cli create-user prefect@students.ri.edu.sg "Jordan Ng Kai Wen" exco --class 4A --reg 12
  python -m backend.cli import-namelist "Verbal Warning Tracking System.xlsx" [--warnings]
  python -m backend.cli import-roster "RIPB Duty Roster 2026 Term 3.xlsx"
  python -m backend.cli import-users users.csv          # columns: email,name,role,class,reg
  python -m backend.cli reset-password someone@ri.edu.sg
  python -m backend.cli set-role someone@ri.edu.sg exco [--name "Full Name"] [--class 3C] [--reg 23]
"""
import argparse
import csv
import getpass
import secrets
import sys

from . import auth, db, importers


def create_user(email, name, role, cls=None, reg=None, password=None, quiet=False):
    if role not in auth.ROLES:
        raise SystemExit(f"role must be one of {auth.ROLES}")
    pw = password or secrets.token_urlsafe(9)
    with db.tx() as con:
        if con.execute("SELECT 1 FROM users WHERE email = ?", (email.lower(),)).fetchone():
            print(f"skip: {email} already exists")
            return None
        con.execute("INSERT INTO users(id, email, name, role, class, reg, password_hash, must_change_password, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                    (db.new_id(), email.lower(), name, role, (cls or "").upper() or None, reg, auth.hash_password(pw), 0 if password else 1, db.now()))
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
    p = sub.add_parser("set-role"); p.add_argument("email"); p.add_argument("role", choices=auth.ROLES)
    p.add_argument("--name"); p.add_argument("--class", dest="cls"); p.add_argument("--reg", type=int)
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
                                 int(r["reg"]) if (r.get("reg") or "").strip() else None, quiet=True)
                if pw:
                    out.append((r["email"].strip(), pw))
        with open("new-passwords.csv", "w", newline="") as f:
            csv.writer(f).writerows([("email", "temporary_password"), *out])
        print(f"created {len(out)} users; temporary passwords written to new-passwords.csv (hand them out, then delete the file)")
    elif a.cmd == "reset-password":
        pw = secrets.token_urlsafe(9)
        with db.tx() as con:
            n = con.execute("UPDATE users SET password_hash = ?, must_change_password = 1 WHERE email = ?", (auth.hash_password(pw), a.email.lower())).rowcount
        print(f"temporary password: {pw}" if n else "no such user")
    elif a.cmd == "set-role":
        with db.tx() as con:
            n = con.execute("UPDATE users SET role = ? WHERE email = ?", (a.role, a.email.lower())).rowcount
            if n and a.name:
                con.execute("UPDATE users SET name = ? WHERE email = ?", (a.name.strip(), a.email.lower()))
            if n and a.cls:
                con.execute("UPDATE users SET class = ? WHERE email = ?", (a.cls.strip().upper(), a.email.lower()))
            if n and a.reg is not None:
                con.execute("UPDATE users SET reg = ? WHERE email = ?", (a.reg, a.email.lower()))
            u = db.one(con.execute("SELECT name, role, class, reg FROM users WHERE email = ?", (a.email.lower(),)))
        print(f"{a.email}: {u['name']}, {u['role']}" + (f", {u['class']} ({u['reg']})" if u["class"] else "") if n else "no such user")


if __name__ == "__main__":
    main(sys.argv[1:])
