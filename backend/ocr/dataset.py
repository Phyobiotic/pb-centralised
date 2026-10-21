"""Every confirmed booking becomes training data.

When a prefect corrects and submits the fields, each field crop is saved with the text they
confirmed. Short fields whose character count matches the confirmed text are also split into
labelled single characters, which the character model trains on.

Layout:
  data/ocr_dataset/fields/<booking>_<field>.png   + fields.jsonl  {"file","field","text"}
  data/ocr_dataset/chars/<char>/<booking>_<field>_<i>.png
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import cv2
import numpy as np

from ..config import DATASET_DIR
from . import chars as C

FIELDS_DIR = DATASET_DIR / "fields"
LINES_DIR = DATASET_DIR / "lines"         # line images from slips (labels live in the ocr_lines table)
CHARS_DIR = DATASET_DIR / "chars"


def _clean(field: str, text: str) -> str:
    text = (text or "").strip()
    if field.endswith("_reg"):
        return re.sub(r"\D", "", text)
    if field.endswith("_class"):
        return re.sub(r"\s", "", text).upper()
    return text


def save_example(booking_id: str, field: str, crop_mask: np.ndarray, text: str) -> int:
    """Save one field. Returns how many single characters were also saved."""
    text = _clean(field, text)
    if not text or crop_mask is None or crop_mask.sum() < 20:
        return 0
    FIELDS_DIR.mkdir(parents=True, exist_ok=True)
    name = f"{booking_id}_{field}.png"
    cv2.imwrite(str(FIELDS_DIR / name), (255 - crop_mask * 255).astype(np.uint8))
    with open(FIELDS_DIR / "fields.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"file": name, "field": field, "text": text}) + "\n")
    saved = 0
    target = re.sub(r"\s", "", text).upper()
    if field.endswith(("_reg", "_class")) or field in ("date", "time"):
        glyphs = C.segment(crop_mask)
        if len(glyphs) == len(target):  # only when segmentation agrees with the label
            for i, (g, ch) in enumerate(zip(glyphs, target)):
                if ch not in C.CHARSET:
                    continue
                d = CHARS_DIR / ("slash" if ch == "/" else "colon" if ch == ":" else "dot" if ch == "." else ch)
                d.mkdir(parents=True, exist_ok=True)
                cv2.imwrite(str(d / f"{booking_id}_{field}_{i}.png"), g)
                saved += 1
    return saved


def load_chars():
    """Labelled characters collected from real slips."""
    X, y = [], []
    if not CHARS_DIR.exists():
        return X, y
    names = {"slash": "/", "colon": ":", "dot": "."}
    for d in CHARS_DIR.iterdir():
        if not d.is_dir():
            continue
        ch = names.get(d.name, d.name)
        for p in d.glob("*.png"):
            g = cv2.imread(str(p), cv2.IMREAD_GRAYSCALE)
            if g is not None:
                X.append(g)
                y.append(ch)
    return X, y


def load_fields():
    f = FIELDS_DIR / "fields.jsonl"
    if not f.exists():
        return []
    rows = [json.loads(l) for l in f.read_text(encoding="utf-8").splitlines() if l.strip()]
    latest = {}
    for r in rows:  # a re-saved booking replaces its earlier label
        latest[r["file"]] = r
    return [r for r in latest.values() if (FIELDS_DIR / r["file"]).exists()]


def stats() -> dict:
    X, y = load_chars()
    return {"fields": len(load_fields()), "chars": len(y)}


def save_line(name: str, img: np.ndarray) -> None:
    LINES_DIR.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(LINES_DIR / name), img)


def split_for(line_id: str) -> str:
    """About 1 line in 7 is kept aside as a test line (fixed per line, so it never moves to training)."""
    import hashlib
    return "test" if int(hashlib.md5(line_id.encode()).hexdigest()[:2], 16) < 37 else "train"


def match_lines(guesses: list[str], confirmed: list[str]) -> list[str | None]:
    """Find, for each line as read, the words of the confirmed text it shows. The confirmed text may be split
    into lines differently (or typed as one paragraph), so lines are matched to runs of words, in order.
    Returns the text for each read line, or None when no run of words is close enough to be sure."""
    from .match import lev

    def sim(a, b):
        a, b = a.lower().strip(), b.lower().strip()
        return 1 - lev(a, b) / max(1, len(a), len(b))
    words = " ".join(confirmed).split()
    out, pos = [], 0
    for g in guesses:
        n = max(1, len(g.split()))
        best, best_s, best_end = None, 0.45, pos
        for start in range(pos, min(len(words), pos + 6)):
            for L in range(max(1, n - 2), n + 4):
                if start + L > len(words):
                    break
                cand = " ".join(words[start:start + L])
                sc = sim(g, cand)
                if sc > best_s:
                    best, best_s, best_end = cand, sc, start + L
        out.append(best)
        if best is not None:
            pos = best_end
    return out
