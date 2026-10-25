"""Read a booking slip: two photos in, suggested fields out.

    result = analyze(front_bytes, back_bytes, students)

Nothing here is trusted blindly: the prefect sees every suggestion and corrects it, and the
corrections are saved as training data (see dataset.py).
"""
from __future__ import annotations

import base64
import logging
import re
from dataclasses import dataclass, field

import cv2
import numpy as np

from ..config import MODEL_DIR

log = logging.getLogger("pb.ocr")
from . import align as A
from . import chars as C
from . import ink
from . import fieldtext, lm, spell
from .layout import BACK_FIELDS, FRONT_FIELDS, SHORT_FIELDS, SIGNATURE_BOX, TEXT_FIELDS
from .chars import string_prob
from .match import parse_date, parse_time, rank_students
from .textocr import engine

char_model = C.CharModel(MODEL_DIR / "chars.joblib")

SLIP_TYPES = ["Attire", "Hair", "Electronics Usage", "Others"]
PREFILL_CONF = 0.75   # below this, TrOCR text is shown as a hint instead of filled in


@dataclass
class SlipReading:
    front_quality: float = 0.0
    back_quality: float = 0.0
    signature: dict = field(default_factory=dict)
    type: dict = field(default_factory=dict)
    fields: dict = field(default_factory=dict)       # field -> {"text", "confidence"}
    candidates: list = field(default_factory=list)   # offender suggestions
    matches: dict = field(default_factory=dict)      # "prefect"/"witness" -> best name-list match
    witness_candidates: list = field(default_factory=list)   # witness suggestions (name + reg no. + class, like the offender)
    engine: str = ""
    warnings: list = field(default_factory=list)
    crops: dict = field(default_factory=dict)        # field -> handwriting mask (kept server-side)
    photos: dict = field(default_factory=dict)       # field -> cleaned photo crop for whole-word OCR (server-side)
    previews: dict = field(default_factory=dict)     # "front"/"back" -> small JPEG data URL of the straightened slip
    offence_options: list = field(default_factory=list)  # known offences, for the Offence box to suggest
    lines: dict = field(default_factory=dict)        # field -> [(line image, text, raw reader text)] for training (server-side)

    def public(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if k not in ("crops", "photos", "lines")}


def _reading_view(al) -> tuple[np.ndarray, int]:
    """What the reader actually looks at: the slip with a margin above and below (writing often rises above
    the first line), each half from its own straightened view when the slip was folded."""
    if not al.views:
        return al.image, 0
    h = al.views[0][2].shape[0]
    W = al.image.shape[1]
    out = np.full((h, W, 3), 255, np.uint8)
    for x0, x1, v in al.views:
        x1 = min(x1, W)
        out[:, x0:x1] = v[:, x0:x1]
    return out, A.PAD


def _preview(img: np.ndarray, boxes, dy: int = 0) -> str:
    vis = img.copy()
    for (x0, y0, x1, y1) in boxes:
        cv2.rectangle(vis, (x0, y0 + dy), (x1, y1 + dy), (60, 140, 90), 2)
    vis = cv2.resize(vis, (800, int(800 * vis.shape[0] / vis.shape[1])), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", vis, [cv2.IMWRITE_JPEG_QUALITY, 70])
    return "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode()


# Classes are Year 1-4, A to M. If a name list is loaded, only its classes are allowed.
DEFAULT_CLASSES = [f"{y}{c}" for y in "1234" for c in "ABCDEFGHIJKLM"]


def _read_short(kind: str, mask: np.ndarray, classes=DEFAULT_CLASSES):
    glyphs = C.segment(mask)
    probs = char_model.predict(glyphs)
    if kind == "class":
        if not probs:
            return "", 0.0, probs
        # Pick the real class the strokes fit best, so "20" written for 2D still comes out as 2D.
        best = max(classes, key=lambda c: string_prob(probs, c))
        return best, string_prob(probs, best), probs
    allowed = {"digits": "0123456789", "date": "0123456789/.-", "time": "0123456789.:-APM"}[kind]
    text, conf = C.best_string(probs, allowed)
    if kind == "digits" and len(glyphs) == 1:
        # One blob may be two joined digits ("20"): keep both readings for matching.
        two = C.segment(mask, force_two=True)
        if len(two) == 2:
            alt = char_model.predict(two)
            return text, conf, [probs, alt]
    return text, conf, [probs]


_TO_DIGIT = {"O": "0", "D": "0", "Q": "0", "I": "1", "L": "1", "|": "1", "/": "1", "Z": "2", "S": "5", "B": "8", "G": "6", "T": "7"}
_TO_LETTER = {"0": "D", "1": "I", "8": "B", "6": "G", "4": "A", "7": "J", "3": "E", "5": "S", "2": "Z"}


def _clean_short(kind: str, t: str, classes) -> str:
    """Normalise a TrOCR reading of a short field. Returns '' if it doesn't make sense."""
    t = (t or "").strip().upper().replace(" ", "")
    if kind == "digits":
        d = "".join(_TO_DIGIT.get(c, c) for c in t)
        d = re.sub(r"\D", "", d)[:2]
        return d if d and 1 <= int(d) <= 45 else ""
    if kind == "class":
        t = re.sub(r"[^0-9A-Z]", "", t)
        if len(t) < 2:
            return ""
        c = _TO_DIGIT.get(t[0], t[0]) + _TO_LETTER.get(t[1], t[1])
        return c if c in classes else ""
    return (t or "").lower() if kind == "time" else t


def _clean_text(t: str, classes, multiline: bool = False, prefer: str = "") -> str:
    """Tidy OCR text: no stray full stops or commas on their own, no space before punctuation,
    single spaces, and class codes that look like '2D' fixed (e.g. 'ID classroom' -> '2D classroom')."""
    cls = set(classes)

    def fix_line(line):
        words = []
        for w in line.split():
            if re.fullmatch(r"[.,:;'\"`_\-|#*~^=]+", w):
                continue  # a lone mark: a speck on the paper, or a bullet/asterisk read as "#"
            core = w.strip(".,;:")
            if len(core) == 2:
                cand = _TO_DIGIT.get(core[0].upper(), core[0]) + _TO_LETTER.get(core[1].upper(), core[1].upper())
                if cand in cls and (core[0].isdigit() or core[0].upper() in _TO_DIGIT):
                    # an unclear digit with the same letter as the offender's class is most likely that class
                    if prefer and prefer != cand and prefer[1:] == cand[1:] and core[0].upper() in "I1L|7Z2/":
                        cand = prefer
                    w = w.replace(core, cand)
            words.append(w)
        line = " ".join(words)
        line = re.sub(r"\s+([.,;:!?])", r"\1", line)
        line = re.sub(r"([.,;:!?]){2,}", r"\1", line)
        return line.strip(" .,;:-'\"")
    lines = (t or "").split("\n") if multiline else [(t or "").replace("\n", " ")]
    return "\n".join(l for l in (fix_line(x) for x in lines) if l)


def _onehot(text: str) -> list[dict[str, float]]:
    return [{ch: 0.9} for ch in text.upper()]


def _clean_name(t: str) -> str:
    """Keep the words of a name; drop digits and stray marks the reader picked up at the edges."""
    words = [w for w in re.findall(r"[A-Za-z][A-Za-z'\-]*", t or "") if len(w) > 1 or w.isupper()]
    return " ".join(words)


def _cand(sc, s, parts):
    return {"id": s["id"], "name": s["name"], "class": s["class"], "reg": s["reg"], "score": round(sc, 3),
            "parts": {k: (round(v, 2) if v is not None else None) for k, v in parts.items()}}


def _cloud_second_opinion(r: SlipReading, photos: dict, classes, probs: dict, known_offences=(), front=None, back=None) -> None:
    """If the cloud reader is on, let it read the offender's and witness's name, reg no. and class from small crops.
    Its answer replaces the local one only when it is usable (a real class, a real number); the name is always
    matched to the name list afterwards, so a misread name is still caught. Any failure falls back to the local reader."""
    from . import cloudread
    if not cloudread.enabled():
        return
    fields = ["offender_name", "offender_reg", "offender_class", "witness_name", "witness_reg", "witness_class"]
    if cloudread.text_enabled():
        fields += ["offence", "details"]
    out = cloudread.read_slip(front, back) if cloudread.full_enabled() else None     # whole photos, nothing cropped
    if out is None:
        want = {f: photos.get(f) for f in fields}
        out = cloudread.read_crops({f: im for f, im in want.items() if im is not None})
    if out is None:
        why = cloudread.last_error[0]
        r.warnings.append("The cloud reader didn't answer, so these fields were read on this computer." + (f" ({why})" if why else ""))
        return
    r.engine += "+gemini"
    for f, t in out.items():
        old = r.fields.get(f, {})
        if f in ("location", "date", "time"):
            if t:
                r.fields[f] = {**old, "text": t, "local": old.get("text", ""), "source": "gemini", "confidence": 0.9, "prefill": True, "unsure": False}
        elif f in ("offence", "details"):
            if t:
                r.fields[f] = {**old, "text": t, "read_as": old.get("text", ""), "source": "gemini", "confidence": 0.9,
                               "prefill": True, "unsure": False, "fixed": 0, "matched": False}
                if f == "offence":
                    sg = spell.suggest_offences(t, known_offences)
                    r.fields[f]["suggestions"] = sg
                    if sg and sg[0]["score"] >= 0.85 and (len(sg) == 1 or sg[0]["score"] - sg[1]["score"] >= 0.08):
                        r.fields[f].update(read_as=t, text=sg[0]["text"], matched=True)
        elif f.endswith("_name"):
            t = _clean_name(t)
            if t:
                r.fields[f] = {**old, "text": t, "local": old.get("text", ""), "source": "gemini", "prefill": True, "unsure": False}
        elif f.endswith("_class"):
            c = cloudread.clean_class(t, classes)
            if c:
                r.fields[f] = {"text": c, "confidence": 0.95, "local": old.get("text", ""), "source": "gemini"}
                probs[f] = [_onehot(c)] + list(probs.get(f) or [])
        else:
            g = cloudread.clean_reg(t)
            if g:
                r.fields[f] = {"text": g, "confidence": 0.95, "local": old.get("text", ""), "source": "gemini"}
                probs[f] = [_onehot(g)] + list(probs.get(f) or [])


def analyze(front: bytes, back: bytes | None, students, context: dict | None = None) -> SlipReading:
    """context: {"texts": past booking text, "offences": past offences} for the word checker."""
    r = SlipReading()
    context = context or {}
    eng = engine()
    r.engine = (eng.name if eng.ok else "none") + ("+chars" if char_model.available else "")
    if not char_model.available:
        log.info("the character model isn't trained yet; reg no., class, date and time come from the cloud reader only (python -m backend.ocr.train)")
    if not eng.ok:
        log.info("no local text reader (Tesseract/TrOCR): names, location and offence come from the cloud reader only")

    fa = A.align(A.decode_image(front), "front")
    r.front_quality = round(fa.quality, 2)
    hand_f = ink.handwriting(fa.image, "front")
    r.signature = ink.signature_check(hand_f)
    fv, fdy = _reading_view(fa)
    r.previews["front"] = _preview(fv, list(FRONT_FIELDS.values()) + [SIGNATURE_BOX], dy=fdy)
    if not fa.ok:
        r.warnings.append("Couldn't line up the front of the slip. Retake it flat, with the whole slip in frame.")
    elif fa.folded:
        r.warnings.append("The front looks folded. Writing across the fold may be misread, so flatten the slip for the best result.")

    masks = {k: ink.crop(hand_f, box) for k, box in FRONT_FIELDS.items()}
    photos = {k: ink.photo_crop(fa.image, masks[k], box) for k, box in FRONT_FIELDS.items()}
    if back:
        ba = A.align(A.decode_image(back), "back")
        r.back_quality = round(ba.quality, 2)
        hand_b = ink.handwriting(ba.image, "back")
        r.type = ink.circled_type(hand_b)
        bv, bdy = _reading_view(ba)
        r.previews["back"] = _preview(bv, list(BACK_FIELDS.values()), dy=bdy)
        bm = {k: ink.crop(hand_b, box) for k, box in BACK_FIELDS.items()}
        masks.update(bm)
        photos.update({k: ink.photo_crop(ba.image, bm[k], box) for k, box in BACK_FIELDS.items()})
        if not ba.ok:
            r.warnings.append("Couldn't line up the back of the slip. Retake it flat.")
        elif ba.folded:
            r.warnings.append("The back looks folded. Writing across the fold may be misread, so flatten the slip for the best result.")
    r.crops = masks
    r.photos = photos

    students = list(students)
    classes = sorted({s["class"] for s in students}) or DEFAULT_CLASSES
    trocr = eng.ok and eng.name == "trocr"
    names = [s["name"] for s in students]
    # Offences and locations repeat from slip to slip, so past ones are preferred. Details are free text:
    # past details only tell the checker which words are real, never which to prefer.
    # Built only when a local text reader will use them: the word index is large and slow to build, and not needed
    # when the cloud reader does the reading.
    speller_rep = speller_free = None
    if eng.ok:
        speller_rep = spell.Speller(context.get("texts", ()), names, known=context.get("free_texts", ()))
        speller_free = spell.Speller((), names, known=list(context.get("texts", ())) + list(context.get("free_texts", ())))
    known_offences = list(context.get("offences", ())) + spell.STARTER_OFFENCES
    r.offence_options = sorted({o.strip() for o in known_offences if o and o.strip()}, key=str.lower)
    probs = {}
    ft_cache = {}
    for f, mask in masks.items():
        side_ok = fa.ok if f in FRONT_FIELDS else r.back_quality >= 0.35
        if f in SHORT_FIELDS:
            kind = SHORT_FIELDS[f]
            text, conf, hyps = ("", 0.0, [])
            if char_model.available and side_ok:
                text, conf, hyps = _read_short(kind, mask, classes)
                hyps = hyps if (hyps and isinstance(hyps[0], list)) else ([hyps] if hyps else [])
            # TrOCR reads short fields well too; add its reading as another hypothesis.
            if trocr and side_ok:
                t = eng.read(photos.get(f)) if trocr else ""
                tt = _clean_short(kind, t, classes)
                if tt and kind in ("date", "time"):
                    if (parse_date if kind == "date" else parse_time)(tt):
                        text, conf = tt, 0.9      # only take it if it is a real date/time
                elif tt:
                    hyps.append(_onehot(tt))
                    if not text or conf < 0.6:
                        text, conf = tt, 0.9
                    elif kind == "class" and tt in classes:
                        text = tt
            probs[f] = hyps
            r.fields[f] = {"text": text, "confidence": round(conf, 2)}
        elif f in TEXT_FIELDS and eng.ok and side_ok:
            # Each line of writing is cut out whole (words grouped along their slant, strokes repaired where
            # they cross printed lines, writing outside the box kept) and straightened before it is read.
            on_back = f in BACK_FIELDS
            al = ba if on_back else fa
            box = BACK_FIELDS.get(f) or FRONT_FIELDS[f]
            line_imgs = fieldtext.field_lines(al.views, "back" if on_back else "front", box,
                                              multiline=(f == "details"), cache=ft_cache)
            confs, fixed = [], []
            speller = speller_free if f == "details" else speller_rep

            prev_line = [""]
            last_raw = [""]

            def read(img):
                if f.endswith("_name"):   # names are matched to the name list instead
                    last_raw[0] = eng.read_conf(img)[0] if trocr else eng.read(img)
                    return last_raw[0]
                if trocr:
                    _, c, pieces = eng.read_nbest(img, context=prev_line[0])
                    if c is not None:
                        confs.append(c)
                else:
                    t = eng.read(img)
                    pieces = [[(t, 1.0)]] if t else []
                raw, cur, sups = [], [], []
                for guesses in pieces:
                    # 1) each word against the reader's other guesses and the word list
                    best = guesses[0][0]
                    alts = spell.align_alts(best, guesses[1:]) if len(guesses) > 1 else [{} for _ in best.split()]
                    words, n = speller.fix_words(best.split(), alts)
                    fixed.append(n)
                    raw += best.split()
                    cur += words
                    sups += alts
                last_raw[0] = " ".join(raw)
                # 2) the whole line: which of the likely words make a sensible sentence
                words, n = lm.refine(raw, cur, sups, speller, context=prev_line[0])
                fixed.append(n)
                prev_line[0] = " ".join(words)
                return prev_line[0]
            pairs = []
            for im in line_imgs:
                t = read(im)
                pairs.append((im, t, last_raw[0]))   # line image, text after checking, what the reader itself read
            r.lines[f] = pairs
            texts = [t for _, t, _ in pairs if t]
            text = "\n".join(texts) if f == "details" else " ".join(texts)
            if f.endswith("_name"):
                text = _clean_name(text)
            # Only fill the box in when the reader is fairly sure; otherwise the page shows it as a
            # "Read as: ..." hint. Names are always checked against the name list anyway.
            text = _clean_text(text, classes, multiline=(f == "details"),
                               prefer=r.fields.get("offender_class", {}).get("text", ""))
            conf = round(min(confs), 2) if confs else None
            # TrOCR text is always filled in; "unsure" makes the page ask the prefect to check it.
            # Tesseract text is too rough to fill in, so the page only shows it as a hint.
            r.fields[f] = {"text": text, "confidence": conf, "prefill": trocr, "fixed": sum(fixed),
                           "unsure": trocr and conf is not None and conf < PREFILL_CONF}
            if f == "offence" and text:
                sg = spell.suggest_offences(text, known_offences)
                r.fields[f]["suggestions"] = sg
                # A clear match to a known offence is almost always what was written: use it, keep the raw read.
                if sg and sg[0]["score"] >= 0.85 and (len(sg) == 1 or sg[0]["score"] - sg[1]["score"] >= 0.08):
                    r.fields[f].update(read_as=text, text=sg[0]["text"], matched=True)
        else:
            r.fields[f] = {"text": "", "confidence": None}

    _cloud_second_opinion(r, photos, classes, probs, known_offences, front, back)

    r.fields["date"]["parsed"] = parse_date(r.fields["date"]["text"])
    r.fields["time"]["parsed"] = parse_time(r.fields["time"]["text"])
    if not students:
        r.warnings.append("The name list is empty, so the offender can't be matched to a student. Import the VWTS spreadsheet in Admin → Name list & rosters.")

    # Everyone on the slip is a student, so match each person against the name list.
    # Reg no. + class identify a student on their own; the name (if read) confirms it.
    def rank(prefix, top=5):
        return rank_students(students, name_text=r.fields[f"{prefix}_name"]["text"],
                             class_probs=probs.get(f"{prefix}_class"), reg_probs=probs.get(f"{prefix}_reg"), top=top)
    r.candidates = [_cand(*t) for t in rank("offender") if t[0] > 0]
    for who in ("prefect", "witness"):
        written = any(r.fields.get(f"{who}_{k}", {}).get("source") == "gemini" and r.fields[f"{who}_{k}"].get("text") for k in ("name", "reg", "class"))
        if not written and masks.get(f"{who}_name") is not None and masks[f"{who}_name"].sum() < 40 and masks[f"{who}_reg"].sum() < 40:
            continue  # nothing written (witness is optional)
        top = rank(who, top=5)
        if who == "witness":
            # the witness is crosschecked like the offender: name, reg no. and class each count toward the match
            r.witness_candidates = [_cand(*t) for t in top if t[0] > 0.3]
            if r.witness_candidates:
                r.matches[who] = r.witness_candidates[0]
            continue
        top = top[:2]
        if top and top[0][0] > 0.5 and (len(top) == 1 or top[0][0] - top[1][0] >= 0.05):
            r.matches[who] = _cand(*top[0])
    return r
