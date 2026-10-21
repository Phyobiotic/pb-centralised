"""Prepare the GNHK dataset (phone photos of real-world English handwriting) for training the reader.

Run  pb gnhk  : it downloads GNHK (about 1 GB, once) from its Hugging Face mirror
(huggingface.co/datasets/aryaman27/goodnotes-handwritten-dataset), the original page photos and labels.
If that fails, train_data.zip and test_data.zip downloaded by hand into data/datasets/gnhk/ work too.

Each handwritten line is cut out and drawn the same way the app draws slip lines (lighting evened
out, background white, gaps closed, straightened), so the reader trains on what it will actually see.
Long lines are also cut into word groups, like the app does before reading.

GNHK: Lee, Chung & Lee, "GNHK: A Dataset for English Handwriting in the Wild", ICDAR 2021. CC BY 4.0.
"""
from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path

import cv2
import numpy as np

from ..config import DATA_DIR
from . import fieldtext as FT

ROOT = DATA_DIR / "datasets" / "gnhk"
OUT = ROOT / "lines"
WORD_H = 50          # words are scaled to about this height, like words on a slip photo
MAX_ASPECT = 7.0     # same as the app's chunk_line


MIRROR = "aryaman27/goodnotes-handwritten-dataset"   # Hugging Face copy of the original GNHK page photos + labels


def _download(raw: Path) -> bool:
    """Fetch GNHK from its Hugging Face mirror (about 1 GB, once)."""
    try:
        from huggingface_hub import snapshot_download
    except Exception:
        return False
    print(f"Downloading GNHK from huggingface.co/datasets/{MIRROR} (about 1 GB, once)...")
    try:
        snapshot_download(repo_id=MIRROR, repo_type="dataset", local_dir=str(raw / "hf"),
                          allow_patterns=["train_data/train/*", "test_data/test/*"])
        return True
    except Exception as e:
        print(f"  download failed: {e}")
        return False


def _unzip():
    raw = ROOT / "raw"
    for z in sorted(ROOT.glob("*.zip")):   # zips downloaded by hand also work
        dest = raw / z.stem
        if not dest.exists():
            print(f"unzipping {z.name}...")
            with zipfile.ZipFile(z) as f:
                f.extractall(dest)
    if not (raw.exists() and any(_pages(raw))):
        if not _download(raw):
            raise SystemExit("Couldn't get GNHK. Check the internet connection, or download train_data.zip and test_data.zip "
                             f"by hand and put them in {ROOT}")
    return raw


def _pages(raw: Path):
    for js in raw.rglob("*.json"):
        if ".cache" in js.parts:
            continue
        img = next((js.with_suffix(e) for e in (".jpg", ".jpeg", ".png", ".JPG", ".PNG") if js.with_suffix(e).exists()), None)
        if img is None:
            continue
        split = "test" if "test" in str(js.relative_to(raw)).lower() else "train"
        yield js, img, split


def _poly(w) -> np.ndarray:
    p = w["polygon"]
    return np.array([[p[f"x{i}"], p[f"y{i}"]] for i in range(4)], dtype=np.float32)


def prepare_page(img_path: Path, words: list[dict]) -> list[tuple[np.ndarray, str]]:
    """Line images (and word groups) with their text, from one GNHK page."""
    hand = [w for w in words if w.get("type", "H") == "H" and w.get("text")]
    if not hand:
        return []
    bgr = cv2.imread(str(img_path))
    if bgr is None:
        return []
    hs = [cv2.boundingRect(_poly(w))[3] for w in hand]
    k = WORD_H / max(8.0, float(np.median(hs)))
    if abs(k - 1) > 0.05:
        bgr = cv2.resize(bgr, None, fx=k, fy=k, interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_CUBIC)
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    g = cv2.divide(gray, cv2.medianBlur(gray, 51), scale=255)
    ink = (g < 170).astype(np.uint8)
    lines = {}
    for w in hand:
        lines.setdefault(w.get("line_idx", 0), []).append(w)
    out = []
    for _, ws in sorted(lines.items()):
        if any(str(w["text"]).startswith("%") for w in ws):
            continue   # maths, scribbles, unreadable: no clean label for the whole line
        polys = [_poly(w) * k for w in ws]
        x0, y0, bw, bh = cv2.boundingRect(np.concatenate(polys).astype(np.int32))
        pad = 12
        X0, Y0 = max(0, x0 - pad), max(0, y0 - pad)
        X1, Y1 = min(g.shape[1], x0 + bw + pad), min(g.shape[0], y0 + bh + pad)
        if X1 - X0 < 10 or Y1 - Y0 < 10:
            continue
        shape = (Y1 - Y0, X1 - X0)
        blobs = []
        for w, p in zip(ws, polys):
            m = np.zeros(shape, np.uint8)
            cv2.fillPoly(m, [(p - [X0, Y0]).astype(np.int32)], 1)
            m = cv2.dilate(m, np.ones((5, 5), np.uint8)) & ink[Y0:Y1, X0:X1]
            ys, xs = np.nonzero(m)
            if len(xs) < 15:
                continue
            b = FT._Blob(0, int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1,
                         float(xs.mean()), float(ys.mean()), m > 0)
            b.text = str(w["text"])
            blobs.append(b)
        if not blobs:
            continue
        blobs.sort(key=lambda b: b.x0)
        gr = [g[Y0:Y1, X0:X1]]
        im = FT._render(blobs, gr, shape)
        if im is not None:
            out.append((im, " ".join(b.text for b in blobs)))
        # word groups no wider than the app's reading pieces
        if im is not None and im.shape[1] > MAX_ASPECT * im.shape[0] and len(blobs) > 1:
            limit = 0.8 * MAX_ASPECT * im.shape[0]
            cur = []
            for b in blobs:
                cand = cur + [b]
                if cur and cand[-1].x1 - cand[0].x0 > limit:
                    piece = FT._render(cur, gr, shape)
                    if piece is not None:
                        out.append((piece, " ".join(c.text for c in cur)))
                    cur = [b]
                else:
                    cur = cand
            if cur and len(cur) < len(blobs):
                piece = FT._render(cur, gr, shape)
                if piece is not None:
                    out.append((piece, " ".join(c.text for c in cur)))
    return out


def load(split: str, limit: int | None = None) -> list[dict]:
    f = OUT / "labels.jsonl"
    if not f.exists():
        return []
    rows = [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines() if x.strip()]
    rows = [r for r in rows if r["split"] == split]
    for r in rows:
        r["path"] = str(OUT / r["file"])
    return rows[:limit] if limit else rows


def main(argv):
    raw = _unzip()
    OUT.mkdir(parents=True, exist_ok=True)
    n = {"train": 0, "test": 0}
    with open(OUT / "labels.jsonl", "w", encoding="utf-8") as lab:
        pages = list(_pages(raw))
        if not pages:
            raise SystemExit(f"No GNHK pages found under {raw}. Check the zips.")
        for i, (js, img, split) in enumerate(pages):
            try:
                words = json.loads(js.read_text(encoding="utf-8"))
            except Exception:
                continue
            for j, (im, text) in enumerate(prepare_page(img, words)):
                name = f"{split}_{js.stem}_{j}.png"
                cv2.imwrite(str(OUT / name), im)
                lab.write(json.dumps({"file": name, "text": text, "split": split}) + "\n")
                n[split] += 1
            if (i + 1) % 50 == 0:
                print(f"  {i + 1}/{len(pages)} pages, {n['train']} train / {n['test']} test lines")
    print(f"Done: {n['train']} training and {n['test']} test lines in {OUT}. Next: pb finetune --gnhk")


if __name__ == "__main__":
    main(sys.argv[1:])
