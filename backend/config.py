"""Settings, read from environment variables (or a .env file in the project folder)."""
import os
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _parse_env_line(line: str):
    """KEY=value -> (key, value), or None. A comment may follow a value after a space and a # (KEY=1  # note)."""
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        return None
    k, v = line.split("=", 1)
    v = v.strip()
    if v[:1] in ("'", '"') and v.count(v[0]) >= 2:
        v = v[1:v.index(v[0], 1)]                 # quoted: everything inside the quotes, # included
    else:
        if v.startswith("#"):
            v = ""
        v = v.split(" #", 1)[0].split("\t#", 1)[0].strip()
    return k.strip(), v


def _load_dotenv():
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            kv = _parse_env_line(line)
            if kv:
                os.environ.setdefault(*kv)


_load_dotenv()

# On Vercel (serverless) the project's files are read-only and nothing on disk outlives a request, so the working folder
# is /tmp and everything that must last lives in Postgres and the Supabase bucket.
SERVERLESS = bool(os.environ.get("VERCEL"))
DATA_DIR = Path(os.environ.get("PB_DATA_DIR", "/tmp/pb" if SERVERLESS else ROOT / "data"))
DB_PATH = DATA_DIR / "pb.db"
# Postgres (Supabase) instead of the SQLite file. A secret: it holds the database password. See DEPLOY.md.
def _fix_db_url(u: str) -> str:
    """A password with @ / ? # : in it breaks the address unless it is %-encoded. Encode it here so pasting it as it is works."""
    from urllib.parse import quote, unquote
    if "://" not in u or "@" not in u:
        return u
    scheme, rest = u.split("://", 1)
    userinfo, host = rest.rsplit("@", 1)          # the host starts after the LAST @
    if ":" not in userinfo:
        return u
    user, pw = userinfo.split(":", 1)
    if unquote(pw) != pw:                         # already %-encoded: leave it alone
        return u
    return f"{scheme}://{user}:{quote(pw, safe='')}@{host}"


DATABASE_URL = _fix_db_url(os.environ.get("PB_DATABASE_URL", "").strip())
UPLOAD_DIR = DATA_DIR / "uploads"
DATASET_DIR = DATA_DIR / "ocr_dataset"
MODEL_DIR = DATA_DIR / "models"
for d in (DATA_DIR, UPLOAD_DIR, DATASET_DIR, MODEL_DIR):
    d.mkdir(parents=True, exist_ok=True)


def _secret():
    if os.environ.get("PB_SECRET_KEY"):
        return os.environ["PB_SECRET_KEY"]
    if SERVERLESS:      # every instance would invent its own and sign everyone out on each request
        raise RuntimeError("Set PB_SECRET_KEY in Vercel's environment variables (any long random text).")
    f = DATA_DIR / "secret.key"  # generated once, so sessions survive restarts
    if not f.exists():
        f.write_text(secrets.token_hex(32))
    return f.read_text().strip()


SECRET_KEY = _secret()
HTTPS = os.environ.get("PB_HTTPS", "0") == "1"   # set to 1 behind HTTPS so cookies are Secure
# Other host names that may send requests to this server, e.g. a Vercel address that forwards to it (comma-separated).
ALLOWED_ORIGINS = {h.strip().lower() for h in os.environ.get("PB_ALLOWED_ORIGINS", "").split(",") if h.strip()}

# Email. Leave SMTP_HOST empty and emails are only kept in the site's Emails page.
SMTP_HOST = os.environ.get("SMTP_HOST", "")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
SMTP_USER = os.environ.get("SMTP_USER", "")
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
SMTP_FROM = os.environ.get("SMTP_FROM", SMTP_USER or "ripb-hub@localhost")

# Handwriting engine: "auto" uses TrOCR when torch+transformers are installed, else the classic engine.
OCR_ENGINE = os.environ.get("PB_OCR_ENGINE", "auto")
TROCR_MODEL = os.environ.get("PB_TROCR_MODEL", "microsoft/trocr-base-handwritten")
# Sentence check: a small local language model that picks the reader's guesses that make sense ("off" to disable)
LM_MODEL = os.environ.get("PB_LM_MODEL", "distilgpt2")
LM_WEIGHT = float(os.environ.get("PB_LM_WEIGHT", "1.0") or 1.0)
LM_FUSION = float(os.environ.get("PB_LM_FUSION", "0") or 0)   # context while reading each line (0 = off; try pb evaltext)
# Cloud reader (off by default): set PB_CLOUD_READER=gemini and GEMINI_API_KEY to turn it on.
CLOUD_READER = os.environ.get("PB_CLOUD_READER", "off").strip().lower()
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()
# PB_CLOUD_TEXT: also let Gemini read the offence and details boxes (it ignores crossed-out words). On by default; set off to keep them local.
CLOUD_TEXT = os.environ.get("PB_CLOUD_TEXT", "").strip().lower()
# PB_CLOUD_FULL: send Gemini the whole front and back photos instead of small crops (keeps letter tails and nothing is cut off).
# On by default; set off to send only small crops.
CLOUD_FULL = os.environ.get("PB_CLOUD_FULL", "").strip().lower()
# Keeping data on a host whose disk is wiped on restart (a free one): mirror it to a private Supabase Storage bucket.
# Use the project's service_role key; it must only ever live in the host's secret settings, never in git or a browser.
SUPABASE_URL = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
SUPABASE_SERVICE_KEY = os.environ.get("SUPABASE_SERVICE_KEY", "").strip()
SUPABASE_BUCKET = os.environ.get("PB_BUCKET", "hub-data").strip()
SYNC_SECONDS = int(os.environ.get("PB_SYNC_SECONDS", "15") or 15)
TESSERACT_CMD = os.environ.get("TESSERACT_CMD", "")  # e.g. C:\Program Files\Tesseract-OCR\tesseract.exe
