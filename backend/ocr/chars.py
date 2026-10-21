"""Character-level handwriting recogniser for short fields (reg no., class, date, time).

Pipeline: split the field into characters (connected components, wide blobs split at the
thinnest column) -> normalise each to a 32x32 skeleton of fixed stroke width -> HOG-style
features -> classifier (SVM). The model is trained by `python -m backend.ocr.train`.
"""
from __future__ import annotations

import threading
from pathlib import Path

import cv2
import numpy as np

try:
    from skimage.morphology import skeletonize
except Exception:  # pragma: no cover - scikit-image is in requirements, this is a soft fallback
    skeletonize = None

S = 32
CHARSET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ/:.-"


def norm_glyph(mask: np.ndarray) -> np.ndarray:
    mask = np.asarray(mask) > 0
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return np.zeros((S, S), np.uint8)
    m = mask[ys.min():ys.max() + 1, xs.min():xs.max() + 1].astype(np.uint8) * 255
    h, w = m.shape
    k = (S - 6) / max(h, w)
    m = cv2.resize(m, (max(1, int(round(w * k))), max(1, int(round(h * k)))), interpolation=cv2.INTER_AREA)
    out = np.zeros((S, S), np.uint8)
    y, x = (S - m.shape[0]) // 2, (S - m.shape[1]) // 2
    out[y:y + m.shape[0], x:x + m.shape[1]] = m
    if skeletonize is not None:  # same stroke width for thin biros and thick markers
        sk = skeletonize(out > 90).astype(np.uint8) * 255
        out = cv2.dilate(sk, np.ones((3, 3), np.uint8))
    return cv2.GaussianBlur(out, (3, 3), 0)


def features(g: np.ndarray, cell: int = 8, bins: int = 9) -> np.ndarray:
    f = g.astype(np.float32) / 255.0
    gx = cv2.Sobel(f, cv2.CV_32F, 1, 0, ksize=1)
    gy = cv2.Sobel(f, cv2.CV_32F, 0, 1, ksize=1)
    mag = np.hypot(gx, gy)
    ang = np.degrees(np.arctan2(gy, gx)) % 180
    b = np.minimum((ang / (180 / bins)).astype(int), bins - 1)
    n = S // cell
    hist = np.zeros((n, n, bins), np.float32)
    for i in range(n):
        for j in range(n):
            sl = (slice(i * cell, (i + 1) * cell), slice(j * cell, (j + 1) * cell))
            hist[i, j] = np.bincount(b[sl].ravel(), weights=mag[sl].ravel(), minlength=bins)
    blocks = []
    for i in range(n - 1):
        for j in range(n - 1):
            v = hist[i:i + 2, j:j + 2].ravel()
            blocks.append(v / np.sqrt((v ** 2).sum() + 1e-6))
    small = cv2.resize(f, (12, 12), interpolation=cv2.INTER_AREA).ravel()
    return np.concatenate(blocks + [small])


def segment(mask: np.ndarray, split_at: float = 1.15, force_two: bool = False) -> list[np.ndarray]:
    """Split a field's handwriting mask into character images, left to right.
    force_two: also cut a lone blob in two (digits like "20" are often written in one stroke)."""
    m = cv2.morphologyEx(mask.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    n, lab, st, _ = cv2.connectedComponentsWithStats(m, 8)
    H = m.shape[0]
    comps = []
    for i in range(1, n):
        x, y, w, h, a = st[i]
        if a < 25 or (h < H * 0.12 and w < H * 0.12):
            continue  # speck
        comps.append([x, y, w, h, [i]])
    if not comps:
        return []
    comps.sort(key=lambda c: c[0])
    # Merge pieces that sit on top of each other (a broken stroke, the dot of an i, the bar of a 7).
    merged = [comps[0]]
    for c in comps[1:]:
        p = merged[-1]
        overlap = min(p[0] + p[2], c[0] + c[2]) - max(p[0], c[0])
        if overlap > 0.5 * min(p[2], c[2]):
            x0, y0 = min(p[0], c[0]), min(p[1], c[1])
            x1, y1 = max(p[0] + p[2], c[0] + c[2]), max(p[1] + p[3], c[1] + c[3])
            merged[-1] = [x0, y0, x1 - x0, y1 - y0, p[4] + c[4]]
        else:
            merged.append(c)
    heights = sorted(c[3] for c in merged)
    typical_h = heights[len(heights) // 2]
    out = []
    for x, y, w, h, ids in merged:
        g = np.isin(lab[y:y + h, x:x + w], ids)
        # Touching characters: blob much wider than a normal character -> split at the thinnest columns.
        k = int(round(w / (0.8 * max(h, typical_h)))) if w > split_at * max(h, typical_h) else 1
        if force_two and len(merged) == 1 and w > 0.7 * h:
            k = max(k, 2)
        if k > 1:
            cuts = [0]
            for j in range(1, k):
                c = int(w * j / k)
                lo, hi = max(1, c - w // (3 * k)), min(w - 1, c + w // (3 * k))
                col = g[:, lo:hi].sum(0)
                cuts.append(lo + int(col.argmin()) if len(col) else c)
            cuts.append(w)
            for a, b in zip(cuts, cuts[1:]):
                if b - a > 2:
                    out.append(norm_glyph(g[:, a:b]))
        else:
            out.append(norm_glyph(g))
    return out


class CharModel:
    """Loads models/chars.joblib lazily. `predict` returns per-character probability dicts."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._clf = None
        self._mtime = None
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        return self.path.exists()

    def _load(self):
        import joblib
        mtime = self.path.stat().st_mtime
        if self._clf is None or mtime != self._mtime:
            with self._lock:
                self._clf = joblib.load(self.path)
                self._mtime = mtime
        return self._clf

    def predict(self, glyphs: list[np.ndarray]) -> list[dict[str, float]]:
        if not glyphs or not self.available:
            return []
        clf = self._load()
        P = clf.predict_proba(np.stack([features(g) for g in glyphs]))
        return [dict(zip(clf.classes_, p.astype(float))) for p in P]


def best_string(probs: list[dict[str, float]], allowed: str | None = None) -> tuple[str, float]:
    """Most likely string (optionally restricted to some characters) and its mean confidence."""
    s, conf = "", []
    for p in probs:
        items = [(c, v) for c, v in p.items() if allowed is None or c in allowed]
        if not items:
            continue
        c, v = max(items, key=lambda kv: kv[1])
        s += c
        conf.append(v)
    return s, float(np.mean(conf)) if conf else 0.0


# Handwritten characters that are easily read as each other. When the target needs one of these and the
# model saw its look-alike, it still counts (at 80%), e.g. a class written "2D" read as "20".
LOOKALIKE = {"0": "DO", "D": "0O", "O": "0D", "1": "I/L", "I": "1/L", "L": "1I", "2": "Z", "Z": "2", "5": "S", "S": "5",
             "6": "G", "G": "6", "8": "B", "B": "8", "4": "A", "A": "4", "7": "J/", "J": "7", "9": "G", "3": "E", "E": "3"}


def _p(p: dict[str, float], ch: str) -> float:
    return max([p.get(ch, 0.0)] + [0.8 * p.get(c, 0.0) for c in LOOKALIKE.get(ch, "")])


def string_prob(probs: list[dict[str, float]], target: str) -> float:
    """Geometric-mean probability that the glyphs spell `target` (0 if lengths differ)."""
    target = target.upper()
    if not probs or not target:
        return 0.0

    def exact(ps, t):
        v = [max(_p(p, ch), 1e-4) for p, ch in zip(ps, t)]
        return float(np.exp(np.mean(np.log(v))))
    if len(probs) == len(target):
        return exact(probs, target)
    # Segmentation is sometimes off by one (a letter split in two, or two digits joined).
    if len(probs) == len(target) + 1:
        return 0.7 * max(exact(probs[:i] + probs[i + 1:], target) for i in range(len(probs)))
    if len(probs) + 1 == len(target) and len(target) > 1:
        return 0.6 * max(exact(probs, target[:i] + target[i + 1:]) for i in range(len(target)))
    return 0.0
