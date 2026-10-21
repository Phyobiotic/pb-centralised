"""Cut a text field into clean, straight line images for the handwriting reader.

The reader is good at clean handwriting and bad at damaged handwriting, so this step tries not
to damage it:
  * Strokes that cross a printed line or label are repaired (removing the print cuts them).
  * The crop grows to take in whole words that stray above or below the box.
  * Words are grouped into lines along the slant of the writing, instead of cutting the box with
    straight horizontal lines (which slices slanted writing in half).
  * Each line is straightened before it is read.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

import cv2
import numpy as np

from . import ink
from .align import PAD, PAD_RIGHT
from .layout import TEMPLATE_DIR


@dataclass
class _Blob:
    view: int
    x0: int
    y0: int
    x1: int
    y1: int
    cx: float
    cy: float
    mask: np.ndarray          # bool, region-sized
    home: float = 1.0         # share of its width inside its view's own half

    @property
    def h(self):
        return self.y1 - self.y0


@lru_cache(maxsize=2)
def _template_print(side: str):
    """The template's printed labels (erased directly), and a band around its lines and box borders.
    Lines aren't erased at the template's position: on a folded or curled slip a border can sit 30 px away
    from where the template puts it, and erasing there would cut through the handwriting. Instead, straight
    lines found in the photo are erased when they lie in this band (or are long anywhere)."""
    tpl = cv2.imread(str(TEMPLATE_DIR / f"{side}.png"), cv2.IMREAD_GRAYSCALE)
    m = ink.ink_mask(tpl)
    text = ink.remove_long_lines(m)
    lines = m & (1 - text)
    level = cv2.morphologyEx(lines, cv2.MORPH_OPEN, np.ones((1, 41), np.uint8))     # underlines, box top/bottom
    upright = cv2.morphologyEx(lines, cv2.MORPH_OPEN, np.ones((41, 1), np.uint8))   # box sides
    band = lambda x: cv2.dilate(x, np.ones((45, 45), np.uint8))
    return cv2.dilate(text, np.ones((7, 7), np.uint8)), (band(level), band(upright))


def _pad_to(m: np.ndarray, shape) -> np.ndarray:
    return np.pad(m, ((PAD, max(0, shape[0] - m.shape[0] - PAD)), (0, max(0, shape[1] - m.shape[1]))))[:shape[0], :shape[1]]


def _prep(bgr: np.ndarray, side: str):
    """Evened-out grey image, ink, printed labels and the band around printed lines (padded canvas)."""
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    g = cv2.divide(gray, cv2.medianBlur(gray, 51), scale=255)
    raw = (g < 170).astype(np.uint8)   # clearly dark: decides what is writing and how it groups into lines
    text, band = _template_print(side)
    # The margins around the slip are only useful where there is still paper (not a hand, a shirt, the desk):
    # keep ink there only on bright, colourless areas joined to the slip itself.
    th, tw = text.shape
    inside = np.zeros_like(raw)
    inside[PAD:PAD + th, :tw] = 1
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    paper = ((hsv[..., 2] > 140) & (hsv[..., 1] < 70)).astype(np.uint8)
    paper = cv2.morphologyEx(paper, cv2.MORPH_CLOSE, np.ones((41, 41), np.uint8))   # fill in the writing
    n, lab = cv2.connectedComponents(paper, 8)
    core = lab[PAD + th // 3:PAD + 2 * th // 3, tw // 3:2 * tw // 3]
    ids = [i for i in np.unique(core) if i > 0]
    on_slip = np.isin(lab, ids).astype(np.uint8) if ids else np.zeros_like(raw)
    raw = raw & (inside | cv2.erode(on_slip, np.ones((9, 9), np.uint8)))
    return g, raw, (_pad_to(text, g.shape), _pad_to(band[0], g.shape), _pad_to(band[1], g.shape))


def _clean(raw: np.ndarray, pm, single_line: bool) -> np.ndarray:
    text, hband, vband = pm
    hand = raw & (1 - text)
    # straight pieces in the photo near where the template has a line: that's the printed line, wherever it sits
    hseg = cv2.morphologyEx(cv2.dilate(hand, np.ones((3, 1), np.uint8)), cv2.MORPH_OPEN, np.ones((1, 61), np.uint8))
    vseg = cv2.morphologyEx(cv2.dilate(hand, np.ones((1, 3), np.uint8)), cv2.MORPH_OPEN, np.ones((61, 1), np.uint8))
    printed_line = cv2.dilate((hseg & hband) | (vseg & vband), np.ones((3, 3), np.uint8)) & hand
    hand = hand & (1 - printed_line)
    no_lines = ink.remove_long_lines(hand)
    cut = (hand & (1 - no_lines)) | text | printed_line   # where printing was taken out
    hand = ink.drop_leftovers(no_lines, single_line=single_line)
    # Repair strokes the print removal cut through: fill short vertical gaps, but only inside the
    # removed print and only on pixels that are actually dark in the photo.
    # (A box border can be thick, so the gap to bridge can be 20+ px tall.)
    zone = cv2.dilate(cut, np.ones((5, 3), np.uint8))
    closed = cv2.morphologyEx(hand, cv2.MORPH_CLOSE, np.ones((27, 1), np.uint8))
    closed = closed | cv2.morphologyEx(hand, cv2.MORPH_CLOSE, np.ones((1, 9), np.uint8))
    hand = hand | (closed & zone & raw & (1 - printed_line))
    # A stroke that rests ON a printed line (the foot of an L, the base of a 2) loses its bottom with the line.
    # Where writing touches removed line, put back a short stretch of it either side.
    # A pen stroke drawn along the line makes it locally thicker than the printed line, so put the line back
    # only where it is clearly thicker than usual (a letter that merely touches the line gets no stub).
    removed = (cut & raw & (1 - text)).astype(np.uint8)
    if removed.sum() > 50:
        band = cv2.dilate(removed, np.ones((9, 1), np.uint8))
        colsum = (raw & band).sum(0).astype(float)
        has = removed.sum(0) > 0
        if has.sum() > 10:
            # the line's usual thickness HERE (it varies along a photographed line), from nearby columns
            k = np.ones(121, np.float32)
            num = np.convolve(np.where(has, colsum, 0).astype(np.float32), k, mode="same")
            den = np.convolve(has.astype(np.float32), k, mode="same")
            local = num / np.maximum(den, 1)                       # average thickness of the line nearby
            thick = has & (colsum > 1.6 * local + 2)
            # a pen foot is short; a long thicker stretch is just a thicker bit of the printed line
            keep = np.zeros_like(thick)
            i = 0
            while i < len(thick):
                if thick[i]:
                    j = i
                    while j < len(thick) and thick[j]:
                        j += 1
                    if j - i <= 30:
                        keep[max(0, i - 2):j + 2] = True
                    i = j
                else:
                    i += 1
            hand = hand | (removed * keep[None, :].astype(np.uint8))
    return hand


def _own_row(hand: np.ndarray, top: float, bot: float, tol_down: float, row_above: bool = True) -> np.ndarray:
    """One-line fields: drop single pen marks that belong to the rows above or below (the tail of a 'y'
    hanging down from the line above, the top of a tall letter from the line below). A small mark centred
    above the box, or any mark centred below it, isn't part of this field; big words that rise above the
    box are kept."""
    n, lab, st, cent = cv2.connectedComponentsWithStats(hand.astype(np.uint8), 8)
    if n <= 2:
        return hand
    areas = st[1:, cv2.CC_STAT_AREA]
    typical = float(np.median(areas[areas >= 25])) if (areas >= 25).any() else 0.0
    out = hand.copy()
    for i in range(1, n):
        cy, a = cent[i][1], st[i, cv2.CC_STAT_AREA]
        if row_above and cy < top and a < 0.6 * typical:
            # ...unless it's the dot of an i just above a letter of this row
            x, y, w, h = st[i, 0], st[i, 1], st[i, 2], st[i, 3]
            cx = x + w / 2
            if max(w, h) <= 14 and a <= 0.25 * typical and any(st[j, cv2.CC_STAT_AREA] > a and st[j, 0] - 6 <= cx <= st[j, 0] + st[j, 2] + 6
                   and 0 <= st[j, 1] - (y + h) <= 30 and cent[j][1] >= top for j in range(1, n) if j != i):
                continue
            out[lab == i] = 0
        elif cy > bot + tol_down:
            out[lab == i] = 0
        elif row_above and st[i, 1] + st[i, 3] < top + 0.3 * (bot - top) and a < typical:
            out[lab == i] = 0   # hangs only in the top of the box: the tail of a letter from the line above
    return out


def _blobs(hand: np.ndarray, view: int, keep_x=(0, 10 ** 9), x_off: int = 0) -> list[_Blob]:
    """Words: handwriting merged with its close neighbours."""
    words = cv2.dilate(hand, np.ones((7, 15), np.uint8))
    n, lab, st, _ = cv2.connectedComponentsWithStats(words, 8)
    out = []
    for i in range(1, n):
        x, y, w, h, _ = st[i]
        m = (lab == i) & (hand > 0)
        if m.sum() < 25:
            continue
        ys, xs = np.nonzero(m)
        cx = float(xs.mean())
        if not (keep_x[0] <= cx + x_off < keep_x[1]):
            continue
        out.append(_Blob(view, int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1, cx, float(ys.mean()), m))
    return out


def _is_dot(b: _Blob, others: list[_Blob], mh: float) -> bool:
    """The dot of an i or j, or a small accent: small, and sitting just above a bigger mark."""
    if b.h > 0.35 * mh or (b.x1 - b.x0) > 0.35 * mh:
        return False
    cx = (b.x0 + b.x1) / 2
    return any(o is not b and o.h > b.h and o.x0 - 0.3 * mh <= cx <= o.x1 + 0.3 * mh
               and 0 <= o.y0 - b.y1 + 0.3 * mh <= 1.1 * mh for o in others)


def _denoise(blobs: list[_Blob], single_line: bool, width: int = 10 ** 6) -> list[_Blob]:
    """Drop leftovers that aren't words: dashes and bits of printed lines, stray bars, specks."""
    if not blobs:
        return blobs
    mh = float(np.median([b.h for b in blobs]))
    mass = float(np.median([b.mask.sum() for b in blobs]))
    depths = {}
    for b in blobs:
        sub = b.mask[b.y0:b.y1, b.x0:b.x1].astype(np.uint8)
        if sub.sum() > 150:
            dt = cv2.distanceTransform(sub, cv2.DIST_L2, 3)
            depths[id(b)] = (float(dt.max()), float((dt > 3.5).sum()) / sub.sum())
    pen = float(np.median([d[0] for d in depths.values()])) if depths else 3.0
    out = []
    for b in blobs:
        w, h = b.x1 - b.x0, b.h
        dash = h <= 10 and w >= 4 * h
        # a lone thin upright stroke well away from the writing: the edge of a printed bracket or box
        near = min([max(o.x0 - b.x1, b.x0 - o.x1) for o in blobs if o is not b] or [10 ** 6])
        bar = single_line and w <= max(8, 0.35 * mh) and h >= 2.5 * w and near > 1.5 * mh
        # a lone small mark well clear of the writing at the end of a one-line field: a bracket or a tick
        lone = single_line and near > 2.5 * mh and (b.mask.sum() < 0.6 * mass or w < 0.5 * mh)
        speck = b.mask.sum() < 0.12 * mass and h < 0.5 * mh
        # far thicker than this writer's pen: a shadow, a fold or the paper's edge (mostly thick, not just
        # where a word crosses a border; and relative to the pen, as a far-away photo is enlarged)
        d = depths.get(id(b))
        thick = d is not None and d[0] > max(7.0, 2.2 * pen) and d[1] > 0.35
        edge = (h > 2.5 * mh or h > 110) and w < 0.2 * h   # a long upright stroke on its own: the edge of the slip or box
        # an upright mark hugging the left or right side of the box: the box's side or the slip's edge
        side = (b.x0 < 60 or b.x1 > width - 60) and h > 60 and h > 2.5 * w
        # a long thin line, straight or wavy (a piece of a box border, the circle around "Others"): ink covers
        # little of its box, unlike a word
        dens = b.mask.sum() / max(1, w * h)
        stroke = (w > 5 * h and dens < 0.18 and h < 1.2 * mh) or (w > 2.5 * h and dens < 0.09)
        if _is_dot(b, blobs, mh):
            out.append(b)
            continue
        if not (dash or speck or bar or thick or edge or side or stroke or lone):
            out.append(b)
    return out


def _group(blobs: list[_Blob], single_line: bool) -> list[list[_Blob]]:
    """Assign words to lines from left to right, following each line's slant."""
    if not blobs:
        return []
    if single_line:   # a one-line field is one line, however uneven the writing
        return [sorted(blobs, key=lambda b: b.cx)]
    mh = float(np.median([b.h for b in blobs]))
    # The halves are each lined up with the printed slip, so lines run roughly level: split the words
    # where there is a clear gap between their heights...
    order = sorted(blobs, key=lambda b: b.cy)
    lines, cur = [], [order[0]]
    for b in order[1:]:
        if b.cy - cur[-1].cy > 0.5 * mh:
            lines.append(cur)
            cur = [b]
        else:
            cur.append(b)
    lines.append(cur)

    # ...then split any "line" that has two words stacked on top of each other (two lines merged).
    def split(L):
        L = sorted(L, key=lambda b: b.cy)
        stacked = any(min(a.x1, c.x1) - max(a.x0, c.x0) > 0.5 * min(a.x1 - a.x0, c.x1 - c.x0)
                      for i, a in enumerate(L) for c in L[i + 1:])
        if not stacked or len(L) < 2:
            return [L]
        gaps = [L[i + 1].cy - L[i].cy for i in range(len(L) - 1)]
        i = int(np.argmax(gaps))
        return split(L[:i + 1]) + split(L[i + 1:])
    lines = [x for L in lines for x in split(L)]

    # A word broken in two ("pr" + "efect") can leave a small piece on a "line" of its own: join a small
    # line to the line it continues sideways (no overlap, close in height and in distance).
    mass = float(np.median([b.mask.sum() for b in blobs]))

    def overlap(a, c):   # (tiny marks like a dot or tick don't count: they sit above and below words)
        if a.mask.sum() < 0.2 * mass or c.mask.sum() < 0.2 * mass:
            return False
        return min(a.x1, c.x1) - max(a.x0, c.x0) > 0.3 * min(a.x1 - a.x0, c.x1 - c.x0)
    changed = True
    while changed:
        changed = False
        for L in sorted(lines, key=len):
            if len(L) > 2 or len(lines) < 2:
                continue
            best, best_d = None, None
            for M in lines:
                if M is L or any(overlap(a, c) for a in L for c in M):
                    continue
                for a in L:
                    big = [c for c in M if c.mask.sum() >= 0.2 * mass] or M   # measure against words, not ticks
                    near = min(big, key=lambda c: abs(c.cx - a.cx))
                    gap = max(near.x0 - a.x1, a.x0 - near.x1, 0)
                    d = abs(near.cy - a.cy)
                    if d < 0.8 * mh and gap < 3 * mh and (best_d is None or d < best_d):
                        best, best_d = M, d
            if best is not None:
                best.extend(L)
                lines.remove(L)
                changed = True
                break
    # a "line" that is one small flat mark (a scrap of border or shadow along the bottom) isn't writing
    lines = [L for L in lines if not (len(L) == 1 and L[0].h < 0.45 * mh)]
    lines = [sorted(L, key=lambda b: b.cx) for L in lines]
    lines.sort(key=lambda L: np.mean([b.cy for b in L]))
    return lines


def _tidy(line: list[_Blob]) -> tuple[list[_Blob], list[int]]:
    """Drop a lone small mark at the start of a line (a bullet or asterisk, which the reader turns into
    letters), and work out how far to slide each word left so no gap is wider than about one word space
    (a big empty gap makes the reader invent words in it)."""
    line = sorted(line, key=lambda b: b.x0)
    mh = float(np.median([b.h for b in line]))
    if len(line) >= 3:   # specks and bits of neighbouring lines, well above or below the line the words follow
        mass = float(np.median([b.mask.sum() for b in line]))
        for _ in range(2):
            big = [b for b in line if b.mask.sum() >= mass] or line   # the line's slant, judged from its words
            w = [float(b.mask.sum()) for b in big]
            if len(big) >= 2 and max(b.cx for b in big) - min(b.cx for b in big) > 2 * mh:
                k, c = np.polyfit([b.cx for b in big], [b.cy for b in big], 1, w=np.sqrt(w))
                k = float(np.clip(k, -0.2, 0.2))
            else:
                k, c = 0.0, float(np.median([b.cy for b in big]))
            off = lambda b: abs(b.cy - (k * b.cx + c))
            keep = [b for b in line if _is_dot(b, line, mh) or not ((b.mask.sum() < 0.3 * mass and off(b) > 0.7 * mh)
                                                                   or (b.mask.sum() < 1.2 * mass and off(b) > 1.0 * mh))]
            if len(keep) == len(line) or not keep:
                break
            line = keep
    if len(line) >= 2:
        a, nxt = line[0], line[1]
        if a.h < 0.75 * mh and (a.x1 - a.x0) < 1.3 * mh and nxt.x0 - a.x1 > 1.5 * mh:
            line = line[1:]
    cap = int(1.1 * mh)
    shifts, total, right = [], 0, None
    for b in line:
        if right is not None and b.x0 - right > cap:
            total += (b.x0 - right) - cap
        shifts.append(total)
        right = b.x1 if right is None else max(right, b.x1)
    return line, shifts


def _render(line: list[_Blob], grays: list[np.ndarray], shape) -> np.ndarray | None:
    line, shifts = _tidy(line)
    canvas = np.full(shape, 255, np.uint8)
    allm = np.zeros(shape, bool)
    for b, dx in zip(line, shifts):
        # Draw each word with its full strokes: the dark core, plus the fainter pixels right around it (the
        # light edges and thin joins of a biro line), taken from the photo itself.
        g = grays[b.view]
        core = b.mask.astype(np.uint8)
        near = cv2.dilate(core, np.ones((5, 5), np.uint8)) > 0
        keep = (cv2.dilate(core, np.ones((3, 3), np.uint8)) > 0) | (near & (g < 205))
        if dx:   # slide this word left to close a wide gap
            src = keep[:, dx:] if dx < shape[1] else keep[:, :0]
            k2 = np.zeros_like(keep)
            k2[:, :shape[1] - dx] = src
            vals = np.full(shape, 255, np.uint8)
            vals[:, :shape[1] - dx] = grays[b.view][:, dx:]
            m2 = np.zeros_like(b.mask)
            m2[:, :shape[1] - dx] = b.mask[:, dx:]
            keep, gv, bm = k2, vals, m2
        else:
            gv, bm = grays[b.view], b.mask
        canvas[keep] = np.minimum(canvas[keep], gv[keep])
        allm |= bm
    ys, xs = np.nonzero(allm)
    if len(xs) < 20:
        return None
    # Straighten: fit the slant through the words' centres (weighted by size).
    if len(line) >= 2:
        k = np.polyfit([b.cx - dx for b, dx in zip(line, shifts)], [b.cy for b in line], 1,
                       w=[np.sqrt(b.mask.sum()) for b in line])[0]
    else:
        k = np.polyfit(xs, ys, 1)[0] if xs.max() - xs.min() > 40 else 0.0
    ang = float(np.degrees(np.arctan(np.clip(k, -0.2, 0.2))))
    pad = 14
    y0, y1 = max(0, ys.min() - pad), min(shape[0], ys.max() + pad)
    x0, x1 = max(0, xs.min() - pad), min(shape[1], xs.max() + pad)
    img = canvas[y0:y1, x0:x1]
    if abs(ang) > 1.0:
        h, w = img.shape
        big = cv2.copyMakeBorder(img, h, h, 0, 0, cv2.BORDER_CONSTANT, value=255)
        M = cv2.getRotationMatrix2D((w / 2, big.shape[0] / 2), ang, 1.0)
        big = cv2.warpAffine(big, M, (w, big.shape[0]), flags=cv2.INTER_LINEAR, borderValue=255)
        rows = np.nonzero((big < 200).sum(1))[0]
        img = big[max(0, rows.min() - pad):rows.max() + pad] if len(rows) else img
    return cv2.copyMakeBorder(img, 8, 8, 8, 8, cv2.BORDER_CONSTANT, value=255)


SEAM = 80   # px either side of the fold where both halves' views are checked


def _same_word(a: _Blob, b: _Blob) -> bool:
    """Two views' copies of one word: overlapping sideways, a similar size, not too far apart in height
    (the halves of a folded slip can disagree by a line or so)."""
    wa, wb = a.x1 - a.x0, b.x1 - b.x0
    ma, mb = float(a.mask.sum()), float(b.mask.sum())
    return (min(a.x1, b.x1) - max(a.x0, b.x0) > 0.4 * min(wa, wb)
            and abs(wa - wb) < 0.35 * max(wa, wb) and abs(a.h - b.h) < 0.4 * max(a.h, b.h)
            and min(ma, mb) > 0.6 * max(ma, mb) and abs(a.cy - b.cy) < 2.5 * max(a.h, b.h))


def _dedupe_seam(blobs: list[_Blob]) -> list[_Blob]:
    """Near the fold the same word can come from both views. A word belongs to the view whose own half holds
    most of it (b.home = share of its width inside that half). Other copies are kept only when the owning view
    doesn't have the word at all (both views put it just over the fold). On a badly folded slip the two
    views can place a word near the fold at quite different heights, hence the wide search in height."""
    def xov(a, c):
        return min(a.x1, c.x1) - max(a.x0, c.x0) > 0.3 * min(a.x1 - a.x0, c.x1 - c.x0)
    owned = [b for b in blobs if b.home >= 0.45]
    out = []
    for b in sorted(owned, key=lambda b: -b.home):
        if not any(o.view != b.view and _same_word(o, b) for o in out):
            out.append(b)
    for b in (b for b in blobs if b.home < 0.45):
        if not any(o.view != b.view and xov(o, b) and abs(o.cy - b.cy) < 4.5 * max(o.h, b.h) for o in owned):
            out.append(b)
    return out


def field_lines(views: list, side: str, box, multiline: bool, cache: dict | None = None) -> list[np.ndarray]:
    """views: [(x_from, x_to, padded BGR image)] as made by align (one per half if folded).
    box: the field in template coordinates. Returns grey line images, top to bottom."""
    x0, y0, x1, y1 = box
    # How far writing may stray outside the box. One-line fields: up and down. The Details box has a printed
    # border, but the last line is often squeezed in under it (there is nothing printed below the box).
    up, down = (14, 75) if multiline else (45, 45)
    # A one-line field's writing sits on or above its underline: a word may rise above the box, but a mark
    # centred below it is a descender or scrap from the next line (the circle around a Type, say).
    tol_up, tol_down = (6, 55) if multiline else (0.3 * (y1 - y0), 0.05 * (y1 - y0))
    cache = cache if cache is not None else {}
    grays, blobs = [], []
    shape = None
    for vi, (vx0, vx1, img) in enumerate(views):
        key = id(img)
        if key not in cache:
            cache[key] = _prep(img, side)
        g, raw, pm = cache[key]
        X1 = min(g.shape[1], x1 + (PAD_RIGHT if x1 >= g.shape[1] - PAD_RIGHT - 20 else 0))   # right-edge fields: include the margin
        Y0, Y1 = max(0, y0 + PAD - up), min(g.shape[0], y1 + PAD + down)
        reg = (slice(Y0, Y1), slice(x0, X1))
        hand = _clean(raw[reg], tuple(x[reg] for x in pm), single_line=not multiline)
        if not multiline:
            # (a field at the very top of the slip has no row above it: its writing may rise freely)
            hand = _own_row(hand, (y0 + PAD - Y0), (y1 + PAD - Y0), tol_down=0.05 * (y1 - y0), row_above=y0 > 20)
        shape = hand.shape if shape is None else shape
        if hand.shape != shape:   # views differ in width (shouldn't happen): fit to the first
            hand = cv2.resize(hand, shape[::-1], interpolation=cv2.INTER_NEAREST)
        gr = g[reg]
        grays.append(gr if gr.shape == shape else cv2.resize(gr, shape[::-1]))
        # Each half's own view supplies the words in that half. Near the fold both views are asked, because
        # they can place the same word a few px apart (it would otherwise be lost or appear twice).
        keep = (vx0 - SEAM, vx1 + SEAM) if len(views) > 1 else (0, 10 ** 9)
        for b in _blobs(hand, vi, keep_x=keep, x_off=x0):
            top, bot = (y0 + PAD - Y0) - tol_up, (y1 + PAD - Y0) + tol_down
            if top <= b.cy <= bot:
                bx0, bx1 = b.x0 + x0, b.x1 + x0
                b.home = max(0, min(bx1, vx1) - max(bx0, vx0)) / max(1, bx1 - bx0)   # share inside this view's half
                blobs.append(b)
    if len(views) > 1:
        blobs = _dedupe_seam(blobs)
    blobs = _denoise(blobs, not multiline, width=shape[1] if shape else 10 ** 6)
    if sum(int(b.mask.sum()) for b in blobs) < 200:   # a mark or two, not writing: leave the field empty
        return []
    out = []
    for L in _group(blobs, not multiline):
        im = _render(L, grays, shape)
        if im is not None:
            out.append(im)
    return out
