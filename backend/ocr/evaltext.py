"""Measure which reading settings work best on your own slips.

    pb evaltext

Uses every slip line that a person has checked on the "Teach the reader" page (and lines the bookings
labelled, if there aren't enough checked ones). Each line is read with several combinations of settings,
and the share of characters wrong is printed for each, so you can pick by numbers instead of by eye.
Set the winner in .env (PB_LM_FUSION, PB_LM_WEIGHT) and restart run.bat.
"""
from __future__ import annotations

import re
import sqlite3
import sys

import cv2

from ..config import DB_PATH
from . import dataset, lm, spell
from .match import lev
from .textocr import engine


def _norm(t: str) -> str:
    return " ".join(re.sub(r"[^\w\s']", " ", (t or "").lower()).split())


def cer(pred: str, truth: str) -> float:
    a, b = _norm(pred), _norm(truth)
    return lev(a, b) / max(1, len(b))


def labelled_lines():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    rows = [dict(r) for r in con.execute(
        "SELECT file, text, field, status FROM ocr_lines WHERE text IS NOT NULL AND text != '' "
        "AND status IN ('verified','auto') AND field NOT LIKE '%_name' ORDER BY status DESC")]
    names = [r[0] for r in con.execute("SELECT name FROM students WHERE active = 1")]
    con.close()
    verified = [r for r in rows if r["status"] == "verified"]
    return (verified if len(verified) >= 10 else rows), names


def main(argv):
    eng = engine()
    if eng.name != "trocr":
        raise SystemExit("TrOCR isn't installed, so there's nothing to compare.")
    rows, names = labelled_lines()
    if len(rows) < 5:
        raise SystemExit(f"Only {len(rows)} labelled slip lines. Read a few slips, then type what their lines say on "
                         "the Teach the reader page (10+ lines makes this meaningful).")
    kind = "checked" if all(r["status"] == "verified" for r in rows) else "checked + booking-labelled"
    print(f"Comparing settings on {len(rows)} {kind} slip lines (lower is better).\n")
    speller = spell.Speller((), names)
    model = lm.model()
    settings = [("reader only", 0.0, False, False), ("+ word checker", 0.0, True, False),
                ("+ word checker + sentence check", 0.0, True, True)]
    if model.ok:
        settings += [(f"+ context while reading {w}", w, True, True) for w in (0.15, 0.3, 0.5)]
    results = []
    examples = {}
    for label, fusion, use_spell, use_lm in settings:
        if use_lm and not model.ok:
            continue
        total, worst = 0.0, []
        for r in rows:
            img = cv2.imread(str(dataset.LINES_DIR / r["file"]), cv2.IMREAD_GRAYSCALE)
            if img is None:
                continue
            _, _, pieces = eng.read_nbest(img, fusion=fusion)
            raw, cur, sups = [], [], []
            for guesses in pieces:
                best = guesses[0][0]
                alts = spell.align_alts(best, guesses[1:]) if len(guesses) > 1 else [{} for _ in best.split()]
                words = speller.fix_words(best.split(), alts)[0] if use_spell else best.split()
                raw += best.split()
                cur += words
                sups += alts
            if use_lm:
                cur = lm.refine(raw, cur, sups, speller)[0]
            text = " ".join(cur)
            c = cer(text, r["text"])
            total += c
            worst.append((c, text, r["text"]))
        avg = total / len(rows)
        results.append((avg, label, fusion))
        examples[label] = sorted(worst, reverse=True)[:3]
        print(f"  {avg:6.1%}  {label}")
    best = min(results)
    print(f"\nBest: {best[1]} ({best[0]:.1%} of characters wrong).")
    print("Worst lines with that setting:")
    for c, got, want in examples[best[1]]:
        print(f"  {c:5.0%}  read: {got!r}\n         is:   {want!r}")
    print(f"\nTo use it: put PB_LM_FUSION={best[2]} in .env"
          + ("" if "sentence" in best[1] or "context" in best[1] else " and PB_LM_MODEL=off") + ", then restart run.bat.")


if __name__ == "__main__":
    main(sys.argv[1:])
