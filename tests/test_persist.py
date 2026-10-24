"""The data folder survives a wiped disk: save to a fake Supabase Storage, wipe, restore."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = r'''
import json, os, shutil, sqlite3, urllib.error
from pathlib import Path
from backend import config, db, persist
store = {}
def fake(method, path, data=None, headers=None):
    if path == "bucket":
        return b"{}"
    if path.startswith("object/list/"):
        pre = json.loads(data)["prefix"]; rows = {}
        for k in store:
            if k.startswith(pre + "/"):
                first = k[len(pre) + 1:].split("/")[0]
                rows[first] = {"name": first, "id": "x" if "/" not in k[len(pre) + 1:] else None}
        return json.dumps(list(rows.values())).encode()
    key = path.split("/", 2)[2]
    if method == "POST": store[key] = data; return b"{}"
    if method == "DELETE": store.pop(key, None); return b"{}"
    if key not in store: raise urllib.error.HTTPError("u", 404, "nf", {}, None)
    return store[key]
persist._request = fake
config.SUPABASE_URL, config.SUPABASE_SERVICE_KEY = "https://x.supabase.co", "k"
db.init()
with db.tx() as con: con.execute("INSERT INTO news(id, date, title, body) VALUES ('n1','2026-10-24','Hello','b')")
(config.UPLOAD_DIR / "a.jpg").write_bytes(b"photo"); (config.MODEL_DIR / "chars.json").write_text("{}")
(config.MODEL_DIR / "big.bin").write_bytes(b"x")                      # not a synced type
persist.sync_once()
assert "db/pb.db" in store and "uploads/a.jpg" in store and "models/chars.json" in store and "models/big.bin" not in store, sorted(store)
(config.UPLOAD_DIR / "a.jpg").unlink(); persist.sync_once(); assert "uploads/a.jpg" not in store        # deletes follow
(config.UPLOAD_DIR / "b.jpg").write_bytes(b"photo2"); persist.sync_once()
# wipe the disk, as a restart on a free host does
for p in (config.DB_PATH, *config.DATA_DIR.glob("pb.db-*")): p.unlink(missing_ok=True)
shutil.rmtree(config.UPLOAD_DIR); shutil.rmtree(config.MODEL_DIR); config.UPLOAD_DIR.mkdir(); config.MODEL_DIR.mkdir()
persist._state.clear(); persist._db_sig[0] = None
persist.restore()
assert sqlite3.connect(config.DB_PATH).execute("SELECT title FROM news").fetchone()[0] == "Hello"
assert (config.UPLOAD_DIR / "b.jpg").read_bytes() == b"photo2" and not (config.UPLOAD_DIR / "a.jpg").exists()
assert (config.MODEL_DIR / "chars.json").exists()
print("ok")
'''


def test_data_survives_a_wiped_disk():
    with tempfile.TemporaryDirectory() as d:
        env = {**os.environ, "PB_DATA_DIR": d, "PB_CLOUD_READER": "off", "SUPABASE_URL": "", "SUPABASE_SERVICE_KEY": ""}
        r = subprocess.run([sys.executable, "-c", SCRIPT], cwd=Path(__file__).resolve().parents[1], env=env, capture_output=True, text=True)
        assert r.returncode == 0 and r.stdout.strip().endswith("ok"), r.stdout + r.stderr
