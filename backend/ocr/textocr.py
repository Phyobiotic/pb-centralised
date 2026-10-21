"""Recognisers for whole fields (names, location, offence, details).

Two engines:
  * TrOCR (Microsoft's transformer handwriting model). Used when `torch` and `transformers`
    are installed. Starts from the pretrained handwriting model and, after you run
    `python -m backend.ocr.finetune`, from the copy fine-tuned on your own slips.
  * Tesseract, a classic OCR engine. Weak on handwriting, but with the name list to match
    against, it is usually enough to pick the right student.
"""
from __future__ import annotations

import logging
import math
import shutil
import threading

import cv2
import numpy as np

from ..config import LM_FUSION, MODEL_DIR, OCR_ENGINE, TESSERACT_CMD, TROCR_MODEL

log = logging.getLogger("ocr")
FINETUNED = MODEL_DIR / "trocr-finetuned"


def mask_to_image(mask: np.ndarray, pad: int = 12) -> np.ndarray:
    """Black ink on white, cropped to the writing with a margin. Returns None if empty."""
    ys, xs = np.nonzero(mask)
    if len(xs) < 20:
        return None
    y0, y1 = max(0, ys.min() - pad), min(mask.shape[0], ys.max() + pad)
    x0, x1 = max(0, xs.min() - pad), min(mask.shape[1], xs.max() + pad)
    m = mask[y0:y1, x0:x1]
    img = (255 - m * 255).astype(np.uint8)
    return cv2.copyMakeBorder(img, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=255)


def split_lines(mask: np.ndarray) -> list[np.ndarray]:
    """For the multi-line Details box: cut at empty rows."""
    rows = mask.sum(1)
    on = rows > max(2, 0.004 * mask.shape[1])
    lines, start = [], None
    for i, v in enumerate(list(on) + [False]):
        if v and start is None:
            start = i
        elif not v and start is not None:
            if i - start > 12:
                lines.append(mask[max(0, start - 4):i + 4])
            start = None
    return lines


class Tesseract:
    name = "tesseract"

    def __init__(self):
        self.ok = False
        try:
            import pytesseract
            if TESSERACT_CMD:
                pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD
            elif not shutil.which("tesseract"):
                for p in (r"C:\Program Files\Tesseract-OCR\tesseract.exe", r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"):
                    if shutil.os.path.exists(p):
                        pytesseract.pytesseract.tesseract_cmd = p
                        break
            pytesseract.get_tesseract_version()
            self.pt = pytesseract
            self.ok = True
        except Exception as e:  # not installed: names fall back to typing
            log.info("Tesseract not available: %s", e)

    def read(self, img: np.ndarray, multiline: bool = False) -> str:
        if not self.ok or img is None:
            return ""
        cfg = "--psm 6" if multiline else "--psm 7"
        try:
            return " ".join(self.pt.image_to_string(img, config=cfg).split())
        except Exception as e:
            log.warning("tesseract failed: %s", e)
            return ""


class TrOCR:
    name = "trocr"

    def __init__(self):
        self.ok = False
        self._model = None
        self._lock = threading.Lock()
        try:
            import torch  # noqa: F401
            import transformers  # noqa: F401
            self.ok = True
        except Exception:
            pass

    def _load(self):
        if self._model is None:
            with self._lock:
                if self._model is None:
                    from transformers import TrOCRProcessor, VisionEncoderDecoderModel
                    src = str(FINETUNED) if (FINETUNED / "config.json").exists() else TROCR_MODEL
                    log.info("loading TrOCR from %s", src)
                    self.processor = TrOCRProcessor.from_pretrained(src)
                    self._model = VisionEncoderDecoderModel.from_pretrained(src).eval()
                    import torch
                    if torch.cuda.is_available():   # a graphics card on the computer running the site: use it
                        self._model = self._model.to("cuda")
        return self._model

    def read(self, img: np.ndarray, multiline: bool = False) -> str:
        return self.read_conf(img)[0]

    def read_conf(self, img: np.ndarray) -> tuple[str, float | None]:
        text, conf, _ = self.read_nbest(img, n=1, fusion=0.0)   # names and short fields: no sentence context
        return text, conf

    def _fusion(self):
        """The language model, joined into the reader's search (None if unavailable)."""
        if not hasattr(self, "_fus"):
            self._fus = None
            try:
                from . import lm
                m = lm.model()
                if m.ok:
                    f = lm.Fusion(m, self.processor.tokenizer, weight=1.0)
                    self._fus = f if f.ok else None
            except Exception as e:
                log.warning("reading without context: %s", e)
        return self._fus

    def _own_conf(self, model, px, seqs) -> list[float]:
        """How sure the reader itself is of each sequence (mean token probability), without the
        language model's influence, so 'Unsure' still means the handwriting was unclear."""
        import torch
        dec_in = seqs[:, :-1]
        target = seqs[:, 1:]
        with torch.no_grad():
            logits = model(pixel_values=px, decoder_input_ids=dec_in).logits
        lp = torch.log_softmax(logits.float(), dim=-1).gather(2, target.unsqueeze(-1)).squeeze(-1)
        pad = self.processor.tokenizer.pad_token_id
        mask = (target != pad).float()
        return torch.exp((lp * mask).sum(1) / mask.sum(1).clamp(min=1)).tolist()

    def read_nbest(self, img: np.ndarray, n: int = 5, context: str = "", fusion: float | None = None):
        """Text, a 0..1 confidence (mean token probability), and for each piece of the line the reader's
        top guesses [(text, weight 0..1 relative to the best)]. Long lines are cut into word groups first,
        because TrOCR squeezes every image into a 384x384 square and long lines become unreadable."""
        if not self.ok or img is None:
            return "", None, []
        import torch
        from PIL import Image
        model = self._load()
        chunks = chunk_line(img)
        pils = [Image.fromarray(cv2.cvtColor(c, cv2.COLOR_GRAY2RGB)) for c in chunks]
        beams = max(3, n)
        weight = LM_FUSION if fusion is None else fusion
        fus = self._fusion() if weight > 0 else None
        extra = {}
        if fus is not None:
            fus.weight = weight
            from transformers import LogitsProcessorList
            fus.set_context(context)
            extra["logits_processor"] = LogitsProcessorList([fus])
            extra["no_repeat_ngram_size"] = 3      # a language model loves loops ("5.5.5.5"); handwriting doesn't repeat like that
        with torch.no_grad():
            px = self.processor(images=pils, return_tensors="pt").pixel_values.to(next(model.parameters()).device)
            try:
                out = model.generate(px, max_new_tokens=48, num_beams=beams, num_return_sequences=n,
                                     return_dict_in_generate=True, output_scores=True, **extra)
            except Exception as e:
                if not extra:
                    raise
                log.warning("context while reading failed (%s); reading without it", e)
                self._fus = None
                out = model.generate(px, max_new_tokens=48, num_beams=beams, num_return_sequences=n,
                                     return_dict_in_generate=True, output_scores=True)
        texts = [t.strip() for t in self.processor.batch_decode(out.sequences, skip_special_tokens=True)]
        scores = getattr(out, "sequences_scores", None)
        own = None
        if extra:   # with context the search scores mix in the language model: measure the reader's own certainty
            try:
                own = self._own_conf(model, px.repeat_interleave(n, dim=0), out.sequences)
            except Exception as e:
                log.debug("no own confidence: %s", e)
        pieces, confs = [], []
        for i in range(len(chunks)):
            rows = list(range(i * n, (i + 1) * n))
            if scores is not None:
                sc = [float(scores[r]) for r in rows]   # length-normalised log probability
                confs.append(own[rows[0]] if own else math.exp(sc[0]))
                pieces.append([(texts[r], math.exp(sc[k] - sc[0])) for k, r in enumerate(rows)])
            else:
                pieces.append([(texts[r], 1.0 if k == 0 else 0.5) for k, r in enumerate(rows)])
        pieces = [p for p in pieces if p and p[0][0]]
        conf = sum(confs) / len(confs) if confs else None
        return " ".join(p[0][0] for p in pieces), conf, pieces


def chunk_line(img: np.ndarray, max_aspect: float = 7.0) -> list[np.ndarray]:
    """Cut a wide single-line image at the widest gaps between words until each piece is at most
    max_aspect times wider than tall."""
    h, w = img.shape[:2]
    if w <= max_aspect * h:
        return [img]
    ink = (img < 200).sum(0)
    # candidate cut points: centres of blank column runs at least h/6 wide (gaps between words)
    gaps, start = [], None
    for x, v in enumerate(list(ink == 0) + [False]):
        if v and start is None:
            start = x
        elif not v and start is not None:
            if x - start >= max(6, h // 6):
                gaps.append(((start + x) // 2, x - start))
            start = None
    cuts, last = [0], 0
    for c, _ in gaps:
        if c - last > max_aspect * h * 0.8:
            # cut at the last gap before this piece gets too wide
            prev = [g for g, _ in gaps if last + h * 2 < g < c]
            cut = prev[-1] if prev else c
            cuts.append(cut)
            last = cut
    cuts.append(w)
    pieces = []
    for x0, x1 in zip(cuts, cuts[1:]):
        if x1 - x0 > 8:
            pieces.append(cv2.copyMakeBorder(img[:, x0:x1], 0, 0, 8, 8, cv2.BORDER_CONSTANT, value=255))
    return pieces or [img]


_engines = {}


def engine():
    """The best available whole-field engine (cached)."""
    if "e" not in _engines:
        tr = TrOCR() if OCR_ENGINE in ("auto", "trocr") else None
        _engines["e"] = tr if tr and tr.ok else Tesseract()
    return _engines["e"]
