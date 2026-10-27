"""Keeps the site's data alive on a host whose disk is wiped when it restarts (a free one).

It mirrors three things to a PRIVATE Supabase Storage bucket and brings them back on start-up:
  db/pb.db      a consistent snapshot of the database, saved a few seconds after anything changes
  uploads/...   slip photos
  ocr_dataset/  the training crops from confirmed slips
  models/       the trained character model (chars.joblib, chars.json)
Off unless SUPABASE_URL and SUPABASE_SERVICE_KEY are set, so on a laptop nothing changes.

The bucket is private and has no policies, so the anon key and any signed-in Gryphon's Lair account can't read it.
Only this server, holding the service key, can. A crash can lose the last few seconds of changes, no more.
"""
from __future__ import annotations

import atexit
import json
import logging
import os
import sqlite3
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import config, db

log = logging.getLogger("persist")
DB_KEY = "db/pb.db"
# (folder under the data directory, look in sub-folders too, file endings to keep or None for all)
SYNC = (("uploads", True, None), ("ocr_dataset", True, None), ("models", False, (".joblib", ".json")))
_state: dict[str, int] = {}          # remote path -> local mtime (ns) already uploaded
_db_sig: list = [None]
_lock = threading.Lock()
_started = [False]
_bucket_ready = [False]


def enabled() -> bool:
    return bool(config.SUPABASE_URL and config.SUPABASE_SERVICE_KEY)


def _request(method: str, path: str, data: bytes | None = None, headers: dict | None = None) -> bytes:   # tests replace this
    k = config.SUPABASE_SERVICE_KEY
    h = {"apikey": k, **({"Authorization": f"Bearer {k}"} if k.startswith("eyJ") else {}), **(headers or {})}   # the newer sb_secret_ keys aren't JWTs: apikey alone
    req = urllib.request.Request(config.SUPABASE_URL + "/storage/v1/" + path, data=data, headers=h, method=method)
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def _q(key: str) -> str:
    return urllib.parse.quote(key, safe="/")


def _bucket():
    try:
        _request("POST", "bucket", json.dumps({"id": config.SUPABASE_BUCKET, "name": config.SUPABASE_BUCKET, "public": False}).encode(),
                 {"Content-Type": "application/json"})
        log.info("created private bucket %s", config.SUPABASE_BUCKET)
    except urllib.error.HTTPError as e:
        if e.code not in (400, 409):          # 400/409 = it already exists
            raise


def _put(key: str, data: bytes):
    _request("POST", f"object/{config.SUPABASE_BUCKET}/{_q(key)}", data, {"x-upsert": "true", "Content-Type": "application/octet-stream"})


def _get(key: str) -> bytes:
    return _request("GET", f"object/{config.SUPABASE_BUCKET}/{_q(key)}")


def _delete(key: str):
    _request("DELETE", f"object/{config.SUPABASE_BUCKET}/{_q(key)}")


def _list(prefix: str) -> list[str]:
    """Every file under prefix (all sub-folders), as full keys."""
    out, offset = [], 0
    while True:
        rows = json.loads(_request("POST", f"object/list/{config.SUPABASE_BUCKET}",
                                   json.dumps({"prefix": prefix, "limit": 1000, "offset": offset}).encode(),
                                   {"Content-Type": "application/json"}))
        for r in rows:
            name = f"{prefix}/{r['name']}" if prefix else r["name"]
            if r.get("id") is None:           # a folder
                out += _list(name)
            else:
                out.append(name)
        if len(rows) < 1000:
            return out
        offset += 1000


def _wanted(rel: Path, recursive: bool, ends) -> bool:
    return (recursive or len(rel.parts) == 2) and (not ends or rel.suffix in ends)


def restore(background: bool = False):
    """Bring the saved copy back before the site starts. A local database that already exists is left alone.
    background=True: only the database and the trained models are fetched now (the site needs them to answer);
    slip photos and the training pictures come back in a background thread, so a host that checks the site is up
    isn't kept waiting while hundreds of files download."""
    if not enabled():
        return
    try:
        _bucket()
        if not db.IS_PG and not config.DB_PATH.exists():
            try:
                config.DB_PATH.write_bytes(_get(DB_KEY))
                log.info("restored the database")
            except urllib.error.HTTPError as e:
                if e.code not in (400, 404):
                    raise
                log.info("no saved database yet: starting empty")
        _restore_folders([x for x in SYNC if x[0] == "models"])
        rest = [x for x in SYNC if x[0] != "models"]
        if background:
            threading.Thread(target=_restore_folders, args=(rest,), daemon=True, name="persist-restore").start()
        else:
            _restore_folders(rest)
    except Exception as e:
        log.error("restore failed (%s): starting with what is on disk", type(e).__name__)


def _restore_folders(folders):
    n = 0
    try:
        for folder, recursive, ends in folders:
            for key in _list(folder):
                rel = Path(key)
                if not _wanted(rel, recursive, ends):
                    continue
                dest = config.DATA_DIR / rel
                if not dest.exists():
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(_get(key))
                    n += 1
                _state[key] = dest.stat().st_mtime_ns
        log.info("restored %d files", n)
    except Exception as e:
        log.error("restore failed (%s): continuing with what is on disk", type(e).__name__)


def _sig():
    out = []
    for suffix in ("", "-wal"):
        p = Path(str(config.DB_PATH) + suffix)
        out.append((p.stat().st_mtime_ns, p.stat().st_size) if p.exists() else None)
    return out


def sync_once():
    """Upload what changed since last time. Safe to call at any moment."""
    if not enabled():
        return
    with _lock:
        try:
            if not _bucket_ready[0]:
                _bucket()                      # the private bucket must exist before anything is put in it
                _bucket_ready[0] = True
            sig = _sig()
            if not db.IS_PG and config.DB_PATH.exists() and sig != _db_sig[0]:
                with tempfile.TemporaryDirectory() as d:
                    snap = Path(d) / "pb.db"
                    src, dst = sqlite3.connect(config.DB_PATH), sqlite3.connect(snap)
                    with dst:
                        src.backup(dst)
                    src.close(); dst.close()
                    _put(DB_KEY, snap.read_bytes())
                _db_sig[0] = sig
            seen = set()
            for folder, recursive, ends in SYNC:
                base = config.DATA_DIR / folder
                for p in (base.rglob("*") if base.exists() else []):
                    rel = p.relative_to(config.DATA_DIR)
                    if not p.is_file() or not _wanted(rel, recursive, ends):
                        continue
                    key = rel.as_posix()
                    seen.add(key)
                    m = p.stat().st_mtime_ns
                    if _state.get(key) != m:
                        _put(key, p.read_bytes())
                        _state[key] = m
            for key in [k for k in _state if k not in seen]:      # deleted here, so delete there
                try:
                    _delete(key)
                except urllib.error.HTTPError:
                    pass
                _state.pop(key, None)
        except Exception as e:
            try:
                body = e.read(300).decode("utf8", "replace") if isinstance(e, urllib.error.HTTPError) else ""
            except Exception:
                body = ""
            code = f" HTTP {e.code} {e.reason} {body}" if isinstance(e, urllib.error.HTTPError) else (f" {e.reason}" if isinstance(e, urllib.error.URLError) else "")
            log.error("sync failed (%s%s); will try again", type(e).__name__, code)   # never the key


def fetch(rel: str) -> bool:
    """Bring one saved file back under the data folder if it isn't here (serverless: another instance saved it). True if it is there now."""
    dest = config.DATA_DIR / rel
    if dest.exists():
        return True
    if not enabled():
        return False
    try:
        data = _get(Path(rel).as_posix())
    except Exception:
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    _state[Path(rel).as_posix()] = dest.stat().st_mtime_ns        # so deleting it here deletes the saved copy too
    return True


def _loop():
    while True:
        time.sleep(max(3, config.SYNC_SECONDS))
        sync_once()


def start():
    if enabled() and not _started[0]:
        _started[0] = True
        threading.Thread(target=_loop, daemon=True, name="persist").start()
        atexit.register(sync_once)           # one last save when the server is told to stop
        log.info("saving data to Supabase Storage bucket %s every %ss", config.SUPABASE_BUCKET, config.SYNC_SECONDS)


def push_models():
    """From a laptop: send the trained character model to the bucket so the hosted site can use it."""
    if not enabled():
        raise SystemExit("Set SUPABASE_URL and SUPABASE_SERVICE_KEY in .env first.")
    _bucket()
    for name in ("chars.joblib", "chars.json"):
        p = config.MODEL_DIR / name
        if p.exists():
            _put(f"models/{name}", p.read_bytes())
            print("sent", name)
        else:
            print("missing", p)
