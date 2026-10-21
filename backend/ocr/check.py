"""Read slip photos from the command line and print what the reader got.

    python -m backend.ocr.check front.jpg [back.jpg]      (or: pb check front.jpg back.jpg)

Uses the name list in your database for matching. Also saves the straightened slip and every
field crop to data/ocr_check/ so you can see exactly what the reader looked at.
"""
import sys

import cv2

from .. import db
from ..config import DATA_DIR
from . import pipeline


def main(argv):
    if not argv:
        raise SystemExit(__doc__)
    db.init()
    with db.tx() as con:
        students = db.rows(con.execute("SELECT id, name, class, reg FROM students WHERE active = 1"))
        from ..app import _speller_context
        context = _speller_context(con)
    front = open(argv[0], "rb").read()
    back = open(argv[1], "rb").read() if len(argv) > 1 else None
    seen = []
    eng = pipeline.engine()
    orig = eng.read
    eng.read = lambda img, multiline=False: (seen.append(img), orig(img, multiline))[1]
    r = pipeline.analyze(front, back, students, context)
    eng.read = orig
    print(f"engine: {r.engine}   name list: {len(students)} students")
    print(f"alignment: front {r.front_quality:.0%}" + (f", back {r.back_quality:.0%}" if back else ""))
    print(f"signature: {'found' if r.signature.get('present') else 'NOT found'}   type: {r.type.get('type') if back else '-'}")
    for w in r.warnings:
        print("note:", w)
    print()
    for k, v in r.fields.items():
        extra = f"  -> {v['parsed']}" if v.get("parsed") else ""
        fx = f"  ({v['fixed']} word(s) corrected)" if v.get("fixed") else ""
        print(f"  {k:15s} {v['text']!r}{extra}{fx}")
        for sg in v.get("suggestions", []):
            print(f"  {'':15s} did you mean: {sg['text']} ({sg['score']})")
    print("\noffender suggestions:")
    for c in r.candidates[:5]:
        print(f"  {c['score']:.2f}  {c['name']} ({c['reg']}) {c['class']}   {c['parts']}")
    for k, m in r.matches.items():
        print(f"{k}: {m['name']} ({m['reg']}) {m['class']}  {m['score']:.2f}")
    out = DATA_DIR / "ocr_check"
    out.mkdir(exist_ok=True)
    for i, img in enumerate(x for x in seen if x is not None):
        cv2.imwrite(str(out / f"read_{i:02d}.png"), img)
    print(f"\nsaved what the reader looked at to {out}")


if __name__ == "__main__":
    main(sys.argv[1:])
