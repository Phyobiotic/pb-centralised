"""Copy the settings the hosted site needs from .env into the Vercel project, so you don't add them one by one.

Run from the project folder, after `vercel login` and `vercel link`:
    python deploy/push_env.py --dry-run     # shows which names would be sent (values hidden)
    python deploy/push_env.py               # sends them to the Production environment

Only the settings a hosted site uses are sent; laptop-only ones (slip-reader tuning, Tesseract path, data folder) are skipped.
PB_HTTPS is always sent as 1. PB_SECRET_KEY is made for you if .env has none, and saved to .env so it never changes
(changing it signs everyone out). Values go to Vercel on its standard input, so they never appear in a command line or history.
"""
from __future__ import annotations

import re
import secrets
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
ENV = ROOT / ".env"
SEND = ["PB_DATABASE_URL", "SUPABASE_URL", "SUPABASE_SERVICE_KEY", "PB_SECRET_KEY", "GEMINI_API_KEY", "GEMINI_MODEL", "PB_CLOUD_READER",
        "PB_CLOUD_TEXT", "PB_CLOUD_FULL", "PB_GEMINI_PAID", "SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM",
        "PB_FIRST_TEACHER_EMAIL", "PB_FIRST_TEACHER_NAME", "PB_FIRST_TEACHER_PASSWORD", "PB_ALLOWED_ORIGINS"]
SECRET = {"PB_DATABASE_URL", "SUPABASE_SERVICE_KEY", "PB_SECRET_KEY", "GEMINI_API_KEY", "SMTP_PASSWORD", "PB_FIRST_TEACHER_PASSWORD"}


def read_env(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip()
        if v[:1] in "\"'" and v[-1:] == v[:1] and len(v) > 1:
            v = v[1:-1]
        else:
            v = re.split(r"\s+#", v, maxsplit=1)[0].strip()      # a trailing comment
        out[k.strip()] = v
    return out


def main() -> int:
    dry = "--dry-run" in sys.argv
    if not ENV.exists():
        print("No .env in", ROOT)
        return 1
    env = read_env(ENV)
    if not env.get("PB_SECRET_KEY"):
        env["PB_SECRET_KEY"] = secrets.token_urlsafe(48)
        if not dry:
            with ENV.open("a", encoding="utf-8") as f:
                f.write(f"\n# made by deploy/push_env.py: keep it the same forever (changing it signs everyone out)\nPB_SECRET_KEY={env['PB_SECRET_KEY']}\n")
        print("Made a PB_SECRET_KEY" + ("" if dry else " and saved it in .env") + ".")
    env["PB_HTTPS"] = "1"
    items = [("PB_HTTPS", "1")] + [(k, env[k]) for k in SEND if env.get(k)]
    url = env.get("PB_DATABASE_URL", "")
    if not url:
        print("PB_DATABASE_URL is empty in .env (it may be commented out). Without it the site has no database. Uncomment it first.")
        return 1
    port = urlparse(url.replace("postgresql://", "http://", 1).replace("postgres://", "http://", 1)).port
    if port != 6543:
        print(f"WARNING: PB_DATABASE_URL uses port {port}. Vercel needs Supabase's Transaction pooler (port 6543), or it runs out of connections.")
        if not dry and input("Send it anyway? (y/N) ").strip().lower() != "y":
            return 1
    for k, v in items:
        print(f"  {k:26} {'(secret)' if k in SECRET else v[:60]}")
    if dry:
        print("\nDry run: nothing was sent.")
        return 0
    cmd = shutil.which("vercel")
    base = [cmd] if cmd else [shutil.which("npx") or "npx", "vercel"]
    bad = 0
    for k, v in items:
        r = subprocess.run([*base, "env", "add", k, "production", "--force"], input=v, text=True, cwd=ROOT, capture_output=True)
        ok = r.returncode == 0
        bad += not ok
        print(("sent   " if ok else "FAILED ") + k + ("" if ok else "\n" + (r.stderr or r.stdout).strip()[-300:]))
    print("\nDone." if not bad else f"\n{bad} failed. Run `vercel link` first if it says the project isn't linked.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
