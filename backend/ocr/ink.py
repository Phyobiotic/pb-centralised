"""Separate handwriting from the printed slip, and the checks built on it."""
from __future__ import annotations

from functools import lru_cache

import cv2
import numpy as np

from .layout import SIGNATURE_BOX, TEMPLATE_DIR, TYPE_OPTIONS


def ink_mask(gray: np.ndarray) -> np.ndarray:
    """1 where there is pen or print. Lighting is evened out first so shadows don't count as ink."""
    if gray.shape[1] > 500:      # the lighting is smooth, so estimate it on a third-size copy: same result, far cheaper
        small = cv2.resize(gray, (gray.shape[1] // 3, gray.shape[0] // 3), interpolation=cv2.INTER_AREA)
        bg = cv2.resize(cv2.medianBlur(small, 17), (gray.shape[1], gray.shape[0]), interpolation=cv2.INTER_LINEAR)
    else:
        bg = cv2.medianBlur(gray, 51)
    normed = cv2.divide(gray, bg, scale=255)
    return (normed < 170).astype(np.uint8)


@lru_cache(maxsize=2)
def printed_mask(side: str) -> np.ndarray:
    tpl = cv2.imread(str(TEMPLATE_DIR / f"{side}.png"), cv2.IMREAD_GRAYSCALE)
    # dilated so small alignment errors don't leave printed edges behind
    return cv2.dilate(ink_mask(tpl), np.ones((7, 7), np.uint8))


def remove_long_lines(mask: np.ndarray) -> np.ndarray:
    """Drop near-horizontal printed lines (underlines, box edges), including slightly tilted ones."""
    w = mask.shape[1]
    k = max(40, min(w // 5, 150))   # a pen rarely draws a straight level stroke this long; printed lines do
    vd = cv2.dilate(mask, np.ones((9, 1), np.uint8))           # tolerate +-4px of tilt
    lines = cv2.morphologyEx(vd, cv2.MORPH_OPEN, np.ones((1, k), np.uint8))
    lines = cv2.dilate(lines, np.ones((3, 1), np.uint8))
    out = mask & (1 - (lines > 0).astype(np.uint8))
    h = mask.shape[0]
    if h > 150:  # tall boxes (Details): also drop vertical box edges
        hd = cv2.dilate(out, np.ones((1, 7), np.uint8))
        vl = cv2.morphologyEx(hd, cv2.MORPH_OPEN, np.ones((int(h * 0.5), 1), np.uint8))
        out = out & (1 - (cv2.dilate(vl, np.ones((1, 5), np.uint8)) > 0).astype(np.uint8))
    return out


def handwriting(aligned_bgr: np.ndarray, side: str) -> np.ndarray:
    gray = cv2.cvtColor(aligned_bgr, cv2.COLOR_BGR2GRAY)
    return ink_mask(gray) & (1 - printed_mask(side))


def drop_leftovers(m: np.ndarray, single_line: bool | None = None) -> np.ndarray:
    """Remove what's left of printed lines and photo edges after subtraction:
    flat dashes in the bottom third (pieces of the underline), specks, and big blobs touching the
    right edge of the box (the edge of the paper, or a shadow)."""
    H, W = m.shape
    n, lab, st, _ = cv2.connectedComponentsWithStats(m.astype(np.uint8), 8)
    out = m.copy()
    single_line = (H < 150) if single_line is None else single_line   # some rules only for one-line fields; in the Details box they'd eat cursive words
    # How thick the pen is in this field (a photo taken from further away is enlarged, so every stroke is thicker).
    depth = {}
    if single_line:
        for i in range(1, n):
            x, y, w, h, a = st[i]
            if a > 150:
                comp = (lab[y:y + h, x:x + w] == i).astype(np.uint8)
                depth[i] = float(cv2.distanceTransform(comp, cv2.DIST_L2, 3).max())
    pen = float(np.median(list(depth.values()))) if depth else 3.0
    for i in range(1, n):
        x, y, w, h, a = st[i]
        flat_low = h <= (max(6, H * 0.08) if single_line else 6) and w >= 2.5 * h and (y + h / 2) > H * 0.66
        speck = a < 6   # (an i-dot can be under 12 px: later steps tell dots from dirt by where they sit)
        edge_blob = x + w >= W - 1 and a > 0.004 * H * W and h > H * 0.4
        # tilted piece of a printed line: long, flat AND thin (ink per column of a pen line). Handwriting that
        # touches the line makes one shape with it, but carries far more ink, and must not be thrown away.
        long_line = single_line and w > 0.3 * W and h < 0.35 * H and a < 7 * w
        thick = i in depth and depth[i] > max(6.0, 2.2 * pen)   # far thicker than the pen: paper edge / shadow
        if flat_low or speck or edge_blob or long_line or thick:
            out[lab == i] = 0
    return out


def crop(mask: np.ndarray, box) -> np.ndarray:
    x0, y0, x1, y1 = box
    return drop_leftovers(remove_long_lines(mask[y0:y1, x0:x1].copy()))


def signature_check(hand_front: np.ndarray, threshold: float = 0.006) -> dict:
    """Is *something* written in the signature space? Ratio of handwriting pixels in the box."""
    region = crop(hand_front, SIGNATURE_BOX)
    n, _, stats, _ = cv2.connectedComponentsWithStats(region, 8)
    # ignore specks: only strokes bigger than a few pixels count
    ink = sum(int(stats[i, cv2.CC_STAT_AREA]) for i in range(1, n) if stats[i, cv2.CC_STAT_AREA] >= 30)
    ratio = ink / region.size
    return {"present": ratio > threshold, "ink_ratio": round(ratio, 4)}


def circled_type(hand_back: np.ndarray) -> dict:
    """Which option under "Type (circle)" has a pen mark around it."""
    scores = {}
    for name, box in TYPE_OPTIONS.items():
        region = crop(hand_back, box)
        scores[name] = float(region.mean())
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    (best, s1), (_, s2) = ranked[0], ranked[1]
    chosen = best if s1 > 0.01 and s1 > 1.6 * max(s2, 1e-4) else None
    return {"type": chosen, "scores": {k: round(v, 4) for k, v in scores.items()}}


def photo_crop(aligned_bgr: np.ndarray, hand_crop: np.ndarray, box, pad: int = 12) -> np.ndarray | None:
    """The real photo of a field (grey, evened lighting) with everything that isn't handwriting painted
    white, trimmed to the writing. Transformer OCR reads this far better than black-and-white strokes."""
    if hand_crop is None or hand_crop.sum() < 20:
        return None
    x0, y0, x1, y1 = box
    gray = cv2.cvtColor(aligned_bgr[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
    bg = cv2.medianBlur(cv2.cvtColor(aligned_bgr, cv2.COLOR_BGR2GRAY), 51)[y0:y1, x0:x1]
    g = cv2.divide(gray, bg, scale=255)
    keep = cv2.dilate(hand_crop.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
    g = np.where(keep, g, 255).astype(np.uint8)
    ys, xs = np.nonzero(hand_crop)
    ya, yb = max(0, ys.min() - pad), min(g.shape[0], ys.max() + pad)
    xa, xb = max(0, xs.min() - pad), min(g.shape[1], xs.max() + pad)
    return cv2.copyMakeBorder(g[ya:yb, xa:xb], pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=255)
