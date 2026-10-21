"""Start the server.  python -m backend.serve [--host 0.0.0.0] [--port 8000]"""
import argparse
import logging

import uvicorn

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1", help="0.0.0.0 to let phones on the same Wi-Fi connect")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--reload", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO)
    uvicorn.run("backend.app:app", host=a.host, port=a.port, reload=a.reload, proxy_headers=True)
