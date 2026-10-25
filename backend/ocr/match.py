"""Turn noisy readings into a student from the name list.

Reg no. + class identify a student on their own, and the name confirms it, so every student is
scored on all three readings together. A weak reading of one field is rescued by the others.
"""
from __future__ import annotations

import re
from datetime import date

import numpy as np

from .chars import string_prob


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z\s]", " ", (s or "").lower())).strip()


def lev(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a or not b:
        return len(a) or len(b)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def name_sim(a: str, b: str) -> float:
    """0..1. Tolerates spacing ("Jiahui" vs "Jia Hui"), missing middle names and OCR slips."""
    a, b = norm(a), norm(b)
    if not a or not b:
        return 0.0
    sa, sb = a.replace(" ", ""), b.replace(" ", "")
    whole = 1 - lev(sa, sb) / max(len(sa), len(sb))
    tb = b.split()
    tok = np.mean([max([1 - lev(t, u) / max(len(t), len(u)) for u in tb] + [1 - lev(t, sb) / max(len(t), len(sb))])
                   for t in a.split()])
    return float(max(whole, 0.97 * tok))


def rank_students(students, name_text: str = "", class_probs=None, reg_probs=None,
                  class_text: str = "", reg_text: str = "", top: int = 5):
    """students: iterable of dicts with id, name, class, reg. Returns [(score, student, parts)]."""
    out = []
    for s in students:
        cls, reg = s["class"].upper(), str(s["reg"])
        parts = {}
        parts["name"] = name_sim(name_text, s["name"]) if name_text else None
        if class_probs:
            hyps = class_probs if isinstance(class_probs[0], list) else [class_probs]
            parts["class"] = max(string_prob(h, cls) for h in hyps if h) if any(hyps) else 0.0
        elif class_text:
            parts["class"] = 1.0 if re.sub(r"\s", "", class_text.upper()) == cls else 0.0
        else:
            parts["class"] = None
        if reg_probs:
            # reg_probs may hold several readings of the same field (e.g. one blob vs two digits)
            hyps = reg_probs if isinstance(reg_probs[0], list) else [reg_probs]
            parts["reg"] = max(string_prob(h, reg) for h in hyps if h) if any(hyps) else 0.0
        elif reg_text:
            parts["reg"] = 1.0 if re.sub(r"\D", "", reg_text) == reg else 0.0
        else:
            parts["reg"] = None
        weights = {"name": 0.6, "class": 0.25, "reg": 0.15}      # a name is read more reliably than an index number
        num = sum(weights[k] * v for k, v in parts.items() if v is not None)
        den = sum(weights[k] for k, v in parts.items() if v is not None)
        if den == 0:
            continue
        out.append((num / den * min(1.0, den / 0.5), s, parts))
    out.sort(key=lambda t: t[0], reverse=True)
    return out[:top]


def parse_date(text: str, today: date | None = None) -> str:
    """Slips are written day/month/year: '2/9/26' -> '2026-09-02'. Returns '' if unreadable."""
    today = today or date.today()
    t = (text or "").strip()
    m = re.search(r"(\d{1,2})\s*[/.\-]\s*(\d{1,2})(?:\s*[/.\-]\s*(\d{2,4}))?", t)
    if not m:
        return ""
    d, mo = int(m.group(1)), int(m.group(2))
    y = m.group(3)
    y = today.year if not y else int(y) + (2000 if len(y) == 2 else 0)
    if mo > 12 and d <= 12:
        d, mo = mo, d
    try:
        return date(y, mo, d).isoformat()
    except ValueError:
        return ""


def parse_time(text: str) -> str:
    """'3.00pm' -> '15:00'. Returns '' if unreadable."""
    t = (text or "").lower().replace(" ", "")
    m = re.search(r"(\d{1,2})[.:\-]?(\d{2})?(am|pm|a|p)?", t)
    if not m:
        return ""
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3) or ""
    if ap.startswith("p") and h < 12:
        h += 12
    if ap.startswith("a") and h == 12:
        h = 0
    if not ap and 1 <= h <= 6:  # school day: "3.00" means afternoon
        h += 12
    if h > 23 or mi > 59:
        return ""
    return f"{h:02d}:{mi:02d}"
