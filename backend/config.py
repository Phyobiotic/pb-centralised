"""Settings, read from environment variables (or a .env file in the project folder)."""
import os
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv():
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv()

DATA_DIR = Path(os.environ.get("PB_DATA_DIR", ROOT / "data"))
DB_PATH = DATA_DIR / "pb.db"
UPLOAD_DIR = DATA_DIR / "uploads"
DATASET_DIR = DATA_DIR / "ocr_dataset"
MODEL_DIR = DATA_DIR / "models"
for d in (DATA_DIR, UPLOAD_DIR, DATASET_DIR, MODEL_DIR):
    d.mkdir(parents=True, exist_ok=True)


def _secret():
    if os.environ.get("PB_SECRET_KEY"):
        return os.environ["PB_SECRET_KEY"]
    f = DATA_DIR / "secret.key"  # generated once, so sessions survive restarts
    if not f.exists():
        f.write_text(secrets.token_hex(32))
    return f.read_text().strip()


SECRET_KEY = _secret()
HTTPS = os.environ.get("PB_HTTPS", "0") == "1"   # set to 1 behind HTTPS so cookies are Secure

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
TESSERACT_CMD = os.environ.get("TESSERACT_CMD", "")  # e.g. C:\Program Files\Tesseract-OCR\tesseract.exe
