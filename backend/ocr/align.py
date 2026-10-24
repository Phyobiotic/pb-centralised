"""Find the slip in a phone photo and straighten it onto the template.

Primary method: SIFT keypoints on the printed text, matched to the blank template, with a
RANSAC homography. Slips are often folded down the middle, so each half also gets its own
transform when there is enough evidence for it. Fallback: the bright paper outline.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

import cv2
import numpy as np

from .layout import BACK_SIZE, FRONT_SIZE, TEMPLATE_DIR

DETECT_SIDE = 1300  # feature detection runs on a copy this big (memory); the warp uses the full photo
MAX_SIDE = 1800  # photos are downscaled to this before matching
FLAT_EXTRA = 1.35  # the continuous view is this much wider than the template, so text past the edge isn't lost
PAD = 60           # reading views get this much extra slip above and below, so writing that strays out isn't cut off
PAD_RIGHT = 90     # ...and this much on the right (writing often runs over the box's right edge)


@dataclass
class Aligned:
    image: np.ndarray        # BGR, template-sized
    method: str              # "sift", "sift+halves", "paper" or "none"
    inliers: int
    quality: float           # 0..1, rough confidence that the fields line up
    folded: bool = False     # the two halves needed different corrections (slip wasn't flat)
    flat: np.ndarray | None = None   # one continuous transform onto a wider canvas, for reading running text
    # For reading text: the slip warped onto a canvas PAD px taller at top and bottom (template y + PAD).
    # views: [(x_from, x_to, image)], one per half when the halves needed different transforms.
    views: list | None = None
    flat_pad: np.ndarray | None = None

    @property
    def ok(self) -> bool:
        return self.quality >= 0.35


@lru_cache(maxsize=2)
def _template(side: str):
    img = cv2.imread(str(TEMPLATE_DIR / f"{side}.png"))
    if img is None:
        raise FileNotFoundError(f"Missing template {side}.png in {TEMPLATE_DIR}")
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    sift = cv2.SIFT_create(6000)
    kp, des = sift.detectAndCompute(gray, None)
    return img, kp, des


def decode_image(data: bytes) -> np.ndarray:
    arr = np.frombuffer(data, np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("Could not read the photo. Use a JPEG or PNG (HEIC photos must be converted first).")
    h, w = img.shape[:2]
    k = MAX_SIDE / max(h, w)
    if k < 1:
        img = cv2.resize(img, (int(w * k), int(h * k)), interpolation=cv2.INTER_AREA)
    return img


def _sane(H: np.ndarray, W: int, Ht: int) -> bool:
    """The template's corners, mapped back into the photo, must form a plausible convex shape."""
    if H is None or not np.isfinite(H).all():
        return False
    try:
        Hi = np.linalg.inv(H)
    except np.linalg.LinAlgError:
        return False
    corners = np.float32([[0, 0], [W, 0], [W, Ht], [0, Ht]]).reshape(-1, 1, 2)
    p = cv2.perspectiveTransform(corners, Hi).reshape(-1, 2).astype(np.float32)
    area = cv2.contourArea(p)
    return bool(cv2.isContourConvex(p)) and 0.03 * W * Ht < area < 30 * W * Ht


def _order(q):
    q = np.array(q, dtype=np.float32)
    s, d = q.sum(1), np.diff(q, axis=1).ravel()
    return np.array([q[s.argmin()], q[d.argmin()], q[s.argmax()], q[d.argmax()]], dtype=np.float32)


def paper_quad(img: np.ndarray):
    """Outline of the white paper: bright, low-saturation region. Returns 4 corners or None."""
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    m = ((hsv[..., 2] > 150) & (hsv[..., 1] < 60)).astype(np.uint8) * 255
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((25, 25), np.uint8))
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((15, 15), np.uint8))
    cs, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cs:
        return None
    c = max(cs, key=cv2.contourArea)
    if cv2.contourArea(c) < 0.15 * img.shape[0] * img.shape[1]:
        return None
    hull = cv2.convexHull(c)
    for eps in np.linspace(0.01, 0.08, 15):
        ap = cv2.approxPolyDP(hull, eps * cv2.arcLength(hull, True), True)
        if len(ap) == 4:
            return _order(ap.reshape(4, 2))
    return _order(cv2.boxPoints(cv2.minAreaRect(c)))


@lru_cache(maxsize=2)
def _print_ref(side: str) -> np.ndarray:
    """The template's printed ink (lines, labels), thin, as 0/1."""
    from .ink import ink_mask
    tpl, _, _ = _template(side)
    return ink_mask(cv2.cvtColor(tpl, cv2.COLOR_BGR2GRAY))


def _fit(warped: np.ndarray, ref: np.ndarray, x0: int, x1: int) -> float:
    """Share of the template's printed ink in columns x0..x1 that the warped photo also has ink on (0..1)."""
    from .ink import ink_mask
    m = ink_mask(cv2.cvtColor(warped[:, x0:x1], cv2.COLOR_BGR2GRAY))
    m = cv2.dilate(m, np.ones((5, 5), np.uint8))   # a couple of pixels of slack
    r = ref[:, x0:x1]
    return float((m & r).sum() / max(1, r.sum()))


def _refine_view(view: np.ndarray, side: str, x0: int, x1: int) -> np.ndarray:
    """Dense fine-tuning of one half (ECC on blurred ink), so box lines and underlines sit where the template
    expects them. `view` is a padded canvas (template y + PAD). The correction is applied to the whole view
    and kept only if it improves the fit of columns x0..x1."""
    from .ink import ink_mask
    tpl, _, _ = _template(side)
    Ht, W = tpl.shape[:2]
    ref = _print_ref(side)

    def prep(bgr):
        return cv2.GaussianBlur(ink_mask(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)).astype(np.float32), (0, 0), 3)
    xa, xb = max(0, x0 - 60), min(W, x1 + 60)
    try:
        _, warp = cv2.findTransformECC(prep(tpl[:, xa:xb]), prep(view[PAD:PAD + Ht, xa:xb]), np.eye(3, dtype=np.float32),
                                       cv2.MOTION_HOMOGRAPHY, (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 100, 1e-5), None, 5)
    except cv2.error:
        return view
    # Fine-tuning only: reject anything that isn't a small nudge (big scale, shear or shift = bad fit).
    if (abs(warp[0, 0] - 1) > 0.06 or abs(warp[1, 1] - 1) > 0.06 or abs(warp[0, 1]) > 0.06 or abs(warp[1, 0]) > 0.06
            or abs(warp[0, 2]) > 40 or abs(warp[1, 2]) > 40 or abs(warp[2, 0]) > 5e-5 or abs(warp[2, 1]) > 5e-5):
        return view
    off = np.array([[1, 0, xa], [0, 1, PAD], [0, 0, 1]], dtype=np.float64)
    M = off @ warp.astype(np.float64) @ np.linalg.inv(off)
    cand = cv2.warpPerspective(view, M, (view.shape[1], view.shape[0]), flags=cv2.INTER_LINEAR + cv2.WARP_INVERSE_MAP,
                               borderValue=(255, 255, 255))
    if _fit(cand[PAD:PAD + Ht], ref, x0, x1) > _fit(view[PAD:PAD + Ht], ref, x0, x1):
        return cand
    return view


def align(img: np.ndarray, side: str) -> Aligned:
    tpl, kt, dt = _template(side)
    W, Ht = FRONT_SIZE if side == "front" else BACK_SIZE
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    # Feature detection is what needs the memory (SIFT builds an image pyramid), so it looks at a smaller copy;
    # the points are scaled back, and the slip itself is still warped from the full-size photo.
    k_det = min(1.0, DETECT_SIDE / max(gray.shape))
    if k_det < 1.0:
        gray = cv2.resize(gray, None, fx=k_det, fy=k_det, interpolation=cv2.INTER_AREA)
    sift = cv2.SIFT_create(6000)
    kp, des = sift.detectAndCompute(gray, None)
    del gray
    if des is not None and len(kp) > 20:
        # Exact matching and a fixed random seed, so the same photo always lines up the same way.
        cv2.setRNGSeed(12345)
        # In chunks: one big knnMatch builds a table of (photo features x template features) that needs ~300 MB,
        # more than a small free host has. Same answers, a fraction of the memory.
        bf, matches = cv2.BFMatcher(cv2.NORM_L2), []
        for i in range(0, len(des), 300):
            for m in bf.knnMatch(des[i:i + 300], dt, k=2):
                for x in m:
                    x.queryIdx += i
                matches.append(m)
        pairs = [m for m in matches if len(m) == 2]

        def pts(ratio):
            good = [a for a, b in pairs if a.distance < ratio * b.distance]
            return (np.float32([kp[a.queryIdx].pt for a in good]) / k_det, np.float32([kt[a.trainIdx].pt for a in good]))

        src, dst = pts(0.78)
        if len(src) >= 12:
            H, mask = cv2.findHomography(src, dst, cv2.RANSAC, 6.0)
            n = int(mask.sum()) if mask is not None else 0
            if n >= 25 and _sane(H, W, Ht):
                out = cv2.warpPerspective(img, H, (W, Ht), borderValue=(255, 255, 255))
                flat = cv2.warpPerspective(img, H, (int(W * FLAT_EXTRA), Ht), borderValue=(255, 255, 255))
                method = "sift"
                # Folded slips: each half may need its own transform. Try several fits per half and keep the
                # one that lines the printed slip up best, but only if it clearly beats the single transform
                # (otherwise the halves tear apart at the fold). Everything is done on a canvas PAD px taller
                # at top and bottom, so writing that strays past the slip's edge is kept for reading.
                ref = _print_ref(side)
                T = np.array([[1, 0, 0], [0, 1, PAD], [0, 0, 1]], dtype=np.float64)
                size = (W + PAD_RIGHT, Ht + 2 * PAD)

                def warp_pad(h):
                    return cv2.warpPerspective(img, T @ h, size, borderValue=(255, 255, 255))

                def fit(v, x0, x1):
                    # top and bottom scored separately, so a fit that only lines up the printed labels at the
                    # top (and is off lower down, where there's little print to go by) doesn't win
                    cut = int(Ht * 0.4)
                    return 0.5 * (_fit(v[PAD:PAD + cut], ref[:cut], x0, x1) + _fit(v[PAD + cut:PAD + Ht], ref[cut:], x0, x1))
                base = warp_pad(H)
                views, own = [], []
                for lo, hi, x0, x1 in ((0, 0.55, 0, W // 2), (0.45, 1, W // 2, W)):
                    base_sc = fit(base, x0, x1)
                    best, best_sc = base, base_sc
                    for ratio in (0.75, 0.8, 0.85, 0.9):
                        s_, d_ = pts(ratio)
                        sel = (d_[:, 0] >= lo * W) & (d_[:, 0] <= hi * W)
                        if sel.sum() < 12:
                            continue
                        for thr in (4.0, 6.0):
                            Hh, mh = cv2.findHomography(s_[sel], d_[sel], cv2.RANSAC, thr)
                            if Hh is None or mh is None or mh.sum() < 25 or not _sane(Hh, W, Ht):
                                continue
                            cand = warp_pad(Hh)
                            sc = fit(cand, x0, x1)
                            if sc > best_sc:
                                best, best_sc = cand, sc
                    if best_sc < base_sc + 0.03:
                        best = base
                    own.append(best is not base)
                    views.append((x0, x1 if x1 < W else W + PAD_RIGHT, _refine_view(best, side, x0, x1)))
                out = np.empty((Ht, W, 3), np.uint8)
                for x0, x1, v in views:
                    out[:, x0:min(x1, W)] = v[PAD:PAD + Ht, x0:min(x1, W)]
                folded = any(own)
                method = "sift+halves" if folded else "sift"
                quality = min(1.0, n / 250)
                flat_pad = cv2.warpPerspective(img, T @ H, (int(W * FLAT_EXTRA), Ht + 2 * PAD), borderValue=(255, 255, 255))
                return Aligned(out, method, n, quality, folded=folded, flat=flat, views=views, flat_pad=flat_pad)
    q = paper_quad(img)
    if q is not None:
        M = cv2.getPerspectiveTransform(q, np.float32([[0, 0], [W, 0], [W, Ht], [0, Ht]]))
        a = Aligned(cv2.warpPerspective(img, M, (W, Ht), borderValue=(255, 255, 255)), "paper", 0, 0.3)
    else:
        a = Aligned(cv2.resize(img, (W, Ht)), "none", 0, 0.0)
    padded = cv2.copyMakeBorder(a.image, PAD, PAD, 0, PAD_RIGHT, cv2.BORDER_CONSTANT, value=(255, 255, 255))
    a.views, a.flat_pad = [(0, W + PAD_RIGHT, padded)], padded
    return a
