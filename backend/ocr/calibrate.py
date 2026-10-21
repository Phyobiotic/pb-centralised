"""Rebuild the slip templates from photos of a BLANK slip.

    python -m backend.ocr.calibrate front.jpg back.jpg

Lay a blank slip flat in good light, photograph each side with the whole slip in frame, then
run this. It finds the paper, straightens it to the template size and saves
backend/ocr/templates/front.png and back.png, plus *_check.png files with the field boxes
drawn on, so you can confirm the boxes in layout.py still sit on the right spaces.
"""
import sys

import cv2
import numpy as np

from . import align as A
from .layout import BACK_FIELDS, BACK_SIZE, FRONT_FIELDS, FRONT_SIZE, SIGNATURE_BOX, TEMPLATE_DIR, TYPE_OPTIONS


def rebuild(path: str, side: str):
    img = A.decode_image(open(path, "rb").read())
    q = A.paper_quad(img)
    if q is None:
        raise SystemExit(f"Couldn't find the paper in {path}. Use a darker background.")
    W, H = FRONT_SIZE if side == "front" else BACK_SIZE
    M = cv2.getPerspectiveTransform(q, np.float32([[0, 0], [W, 0], [W, H], [0, H]]))
    out = cv2.warpPerspective(img, M, (W, H))
    cv2.imwrite(str(TEMPLATE_DIR / f"{side}.png"), out)
    vis = out.copy()
    boxes = list(FRONT_FIELDS.values()) + [SIGNATURE_BOX] if side == "front" else list(BACK_FIELDS.values()) + list(TYPE_OPTIONS.values())
    for x0, y0, x1, y1 in boxes:
        cv2.rectangle(vis, (x0, y0), (x1, y1), (0, 0, 255), 2)
    cv2.imwrite(str(TEMPLATE_DIR / f"{side}_check.png"), vis)
    print(f"Saved {side}.png and {side}_check.png in {TEMPLATE_DIR}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    rebuild(sys.argv[1], "front")
    rebuild(sys.argv[2], "back")
