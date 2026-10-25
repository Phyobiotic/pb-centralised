"""Vercel entry point: the whole site is one ASGI app. Vercel looks for the name `app` in this file."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.app import app  # noqa: E402,F401
