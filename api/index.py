"""Vercel entry point: the whole site is one ASGI app. Vercel looks for the name `app` in this file."""
import sys
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlencode

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.app import app as _site  # noqa: E402


async def app(scope, receive, send):
    """vercel.json rewrites every URL to /api/index?p=<the real path>. If the function is handed the rewritten address,
    put the real one back before the site routes it (when it is handed the real one, nothing changes)."""
    if scope["type"] == "http" and scope["path"].rstrip("/") == "/api/index":
        q = parse_qsl(scope.get("query_string", b"").decode("latin-1"), keep_blank_values=True)
        real = next((v for k, v in q if k == "p"), None)
        if real is not None:
            path = "/" + real.lstrip("/")
            rest = urlencode([(k, v) for k, v in q if k != "p"])
            scope = {**scope, "path": path, "raw_path": quote(path).encode(), "query_string": rest.encode()}
    await _site(scope, receive, send)
