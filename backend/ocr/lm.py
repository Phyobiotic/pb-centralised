"""Sentence check: a small language model picks, among the reader's guesses, the words that make sense.

The reader (TrOCR) reads letter shapes and only knows a few words around each one. When it is unsure
between look-alike words ("strike" or "sprite", "battle" or "bottle"), this step asks a small language
model which version of the whole line reads like real English, and combines that with how close each
word is to the handwriting.

It runs on this computer; nothing is sent anywhere. The model downloads once (like TrOCR) and is then
used offline. Settings (.env):
    PB_LM_MODEL   distilgpt2 (default, ~350 MB), Qwen/Qwen2.5-0.5B (~1 GB, better, slower), or off
    PB_LM_WEIGHT  how much the sentence counts against the handwriting (default 1.0)
    PB_LM_FUSION  how much context counts while the reader reads each line (default 0 = off; see pb evaltext)

Try it:  pb lmtest "drank a sprite bottle" "drank a strike battle"
"""
from __future__ import annotations

import logging
import sys
import threading

from ..config import LM_FUSION, LM_MODEL, LM_WEIGHT
from . import spell

log = logging.getLogger("ocr")
THRESHOLD = 1.0      # a change must win by this much (log-probability units) to be made
MAX_PASSES = 3


class LanguageModel:
    def __init__(self, name: str = LM_MODEL):
        self.name = name
        self.ok = False
        self._model = None
        self._failed = False
        self._lock = threading.Lock()
        if name and name.lower() != "off":
            try:
                import torch  # noqa: F401
                import transformers  # noqa: F401
                self.ok = True
            except Exception:
                pass

    def _load(self):
        if self._model is None and not self._failed:
            with self._lock:
                if self._model is None and not self._failed:
                    try:
                        from transformers import AutoModelForCausalLM, AutoTokenizer
                        log.info("loading language model %s", self.name)
                        self.tok = AutoTokenizer.from_pretrained(self.name)
                        if self.tok.pad_token is None:
                            self.tok.pad_token = self.tok.eos_token
                        self.tok.padding_side = "right"
                        self.start = self.tok.bos_token or self.tok.eos_token or ""
                        self._model = AutoModelForCausalLM.from_pretrained(self.name).eval()
                        import torch
                        if torch.cuda.is_available():
                            self._model = self._model.to("cuda")
                    except Exception as e:   # no internet on first run, unknown model name...
                        log.warning("language model unavailable (%s); sentence check is off", e)
                        self._failed = True
        return self._model

    def score(self, texts: list[str]) -> list[float] | None:
        """Total log-probability of each text (higher = more natural English)."""
        model = self._load()
        if model is None or not texts:
            return None
        import torch
        out = []
        for k in range(0, len(texts), 16):   # in small batches: the output covers the whole vocabulary per token
            enc = self.tok([self.start + t for t in texts[k:k + 16]], return_tensors="pt", padding=True)
            dev = next(model.parameters()).device
            ids, att = enc.input_ids.to(dev), enc.attention_mask.to(dev)
            with torch.no_grad():
                logits = model(input_ids=ids, attention_mask=att).logits
                lp = -torch.nn.functional.cross_entropy(logits[:, :-1].float().transpose(1, 2), ids[:, 1:], reduction="none")
            out += (lp * att[:, 1:].float()).sum(1).tolist()
        return out


class Fusion:
    """Context while reading ("shallow fusion"): at every step of the reader's search, add the language
    model's opinion of each possible next piece of text, given the text so far. So "in front of ..."
    leans toward "prefect" and "drank a ..." toward a drink while the line is being read, instead of only
    choosing between finished guesses afterwards.

    The reader and the language model split text into pieces the same way (GPT-2's byte-pair pieces) but
    number them differently, so the pieces are matched by their text."""

    def __init__(self, lm: LanguageModel, reader_tok, weight: float = LM_FUSION):
        import torch
        self.lm, self.weight = lm, weight
        model = lm._load()
        self.ok = model is not None and weight > 0
        if not self.ok:
            return
        lm_vocab = lm.tok.get_vocab()
        r_vocab = reader_tok.get_vocab()
        pairs = [(rid, lm_vocab[t]) for t, rid in r_vocab.items() if t in lm_vocab]
        self.ok = len(pairs) > 0.5 * len(r_vocab)        # a reader with a different kind of vocabulary: no fusion
        if not self.ok:
            log.info("reader and language model vocabularies don't match; reading without context")
            return
        self.r_ids = torch.tensor([p[0] for p in pairs])
        self.l_ids = torch.tensor([p[1] for p in pairs])
        self.r2l = {r: l for r, l in pairs}
        self.r_specials = {i for i in (reader_tok.bos_token_id, reader_tok.eos_token_id, reader_tok.pad_token_id,
                                       getattr(reader_tok, "cls_token_id", None), getattr(reader_tok, "sep_token_id", None)) if i is not None}
        self.r_eos = reader_tok.eos_token_id
        self.l_eos = lm.tok.eos_token_id
        self.l_start = lm.tok.bos_token_id if lm.tok.bos_token_id is not None else lm.tok.eos_token_id
        self.context = []

    def set_context(self, text: str):
        self.context = self.lm.tok(text.strip() + " ", add_special_tokens=False).input_ids[-40:] if text and text.strip() else []

    def __call__(self, input_ids, scores):
        import torch
        seqs = []
        for row in input_ids.tolist():
            seq = [self.l_start] + self.context + [self.r2l[t] for t in row if t not in self.r_specials and t in self.r2l]
            seqs.append(seq)
        L = max(len(x) for x in seqs)
        ids = torch.full((len(seqs), L), self.lm.tok.pad_token_id or 0, dtype=torch.long)
        att = torch.zeros((len(seqs), L), dtype=torch.long)
        for i, x in enumerate(seqs):
            ids[i, :len(x)] = torch.tensor(x)
            att[i, :len(x)] = 1
        dev = next(self.lm._model.parameters()).device
        with torch.no_grad():
            logits = self.lm._model(input_ids=ids.to(dev), attention_mask=att.to(dev)).logits
        last = att.sum(1) - 1
        lp = torch.log_softmax(logits[torch.arange(len(seqs)), last.to(dev)].float(), dim=-1).to(scores.device)
        add = torch.zeros_like(scores)
        floor = lp.min(dim=-1, keepdim=True).values
        add[:] = floor                                   # pieces the language model doesn't know: its lowest score
        add[:, self.r_ids.to(scores.device)] = lp[:, self.l_ids.to(scores.device)]
        if self.r_eos is not None and self.l_eos is not None:
            add[:, self.r_eos] = lp[:, self.l_eos]       # "the line ends here"
        return scores + self.weight * add


_lm = {}


def model() -> LanguageModel:
    if "m" not in _lm:
        _lm["m"] = LanguageModel()
    return _lm["m"]


def refine(raw: list[str], cur: list[str], sups: list[dict], speller: spell.Speller,
           context: str = "", lm: LanguageModel | None = None) -> tuple[list[str], int]:
    """raw: the line as the reader gave it, word by word. cur: after the word checker (same length).
    sups: for each word, the reader's other guesses there. Returns (words, number changed)."""
    lm = lm or model()
    if not lm.ok or not cur:
        return cur, 0
    opts = [speller.options(r, s) for r, s in zip(raw, sups)]
    words = list(cur)
    key = [spell._words(w)[0] if spell._words(w) else "" for w in words]
    for i, o in enumerate(opts):   # make sure the current word is one of the options, with its real cost
        if o and key[i] and key[i] not in {c for c, _ in o}:
            r = spell._words(raw[i])
            o.append((key[i], speller.channel(r[0] if r else key[i], key[i], sups[i])))
    cost = {}
    for i, o in enumerate(opts):
        for c, k in o:
            cost[(i, c)] = k
    changed = set()
    prefix = (context.strip() + " ") if context.strip() else ""
    for _ in range(MAX_PASSES + 1):
        # Score every one-word change to the line in one batch...
        tries = [(i, c) for i, o in enumerate(opts) for c, _ in o if c != key[i]]
        if not tries:
            break
        texts = [prefix + " ".join(words)] + [
            prefix + " ".join(words[:i] + [spell.swap_word(words[i], c)] + words[i + 1:]) for i, c in tries]
        scores = lm.score(texts)
        if scores is None:
            return cur, 0
        best = {}
        for (i, c), sc in zip(tries, scores[1:]):
            gain = LM_WEIGHT * (sc - scores[0]) - (cost[(i, c)] - cost.get((i, key[i]), 0.0))
            if gain > THRESHOLD and gain > best.get(i, (None, THRESHOLD))[1]:
                best[i] = (c, gain)
        if not best:
            break
        # ...then make the biggest wins, never two neighbouring words at once (they affect each other;
        # the next pass looks at them again).
        taken = set()
        for i, (c, _) in sorted(best.items(), key=lambda kv: -kv[1][1]):
            if i - 1 in taken or i + 1 in taken:
                continue
            words[i] = spell.swap_word(words[i], c)
            key[i] = c
            changed.add(i)
            taken.add(i)
    n = sum(1 for i in changed if key[i] != (spell._words(cur[i])[0] if spell._words(cur[i]) else ""))
    return words, n


def main(argv):
    """pb lmtest "sentence one" "sentence two" ...  prints how natural the model finds each."""
    lm = model()
    if not lm.ok:
        raise SystemExit("torch/transformers aren't installed, or PB_LM_MODEL=off.")
    sents = argv or ["but drank a sprite bottle in front of prefect", "but drank a strike battle in front of prefect",
                     "also was talking about punching a prefect", "also was talking about purchasing a prefect"]
    scores = lm.score(sents)
    if scores is None:
        raise SystemExit("Couldn't load the language model (see the message above).")
    print(f"model: {lm.name}   (higher = more natural)")
    for s, sc in sorted(zip(sents, scores), key=lambda t: -t[1]):
        print(f"  {sc:8.2f}  {s}")
    sp = spell.Speller()
    demo = "but drank a strike battle in front of prefect".split()
    sups = [{} for _ in demo]
    sups[3] = {"strike": 0.6, "sprite": 0.4}
    out, n = refine(demo, demo, sups, sp, lm=lm)
    print("\nsentence check on 'but drank a strike battle in front of prefect'")
    print("  (pretending the reader's second guess for 'strike' was 'sprite')")
    print("  ->", " ".join(out), f"({n} changed)")


if __name__ == "__main__":
    main(sys.argv[1:])
