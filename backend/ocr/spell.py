"""Fix misread words in running text (location, offence, details) without any AI model.

How it works, for every word the reader produced:
  1. Collect candidates: the word itself, what the reader's other guesses had in that spot, and
     real words a letter or two away (from a bundled English word list, school words, words in
     past bookings and student names).
  2. Score each candidate on three things: how much the handwriting looked like it (letters that
     are easy to confuse in handwriting, like a/o or n/r, count as small changes), how common the
     word is, and whether past bookings use it after the previous word.
  3. Only swap the word when a candidate clearly beats it.

Everything runs locally. The word list is from hermitdave/FrequencyWords (OpenSubtitles 2018,
CC BY-SA 4.0).
"""
from __future__ import annotations

import gzip
import math
import re
from collections import Counter
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

WORDS_FILE = Path(__file__).parent / "data" / "words.txt.gz"          # common words: candidates for corrections
MORE_FILE = Path(__file__).parent / "data" / "more_words.txt.gz"      # rarer real words: never "corrected" away

# Words prefects write on slips that a general word list ranks too low (or spells the US way).
# Words a slip uses that a general word list doesn't know or ranks too low (or spells the US way).
# Kept to slip vocabulary on purpose: everyday words (drinks, phone, hit, strike...) get no help,
# so the checker never pulls one real word toward another just because it "sounds like a slip".
SCHOOL_WORDS = """
prefect prefects prefectorial offence offences offender behaviour misbehaviour misbehaving
canteen classroom recess assembly auditorium corridor staircase foyer quad
attire untucked unkempt sideburns fringe lanyard handphone earpiece earpieces earphones airpods
latecoming lateness ponding loitering vandalism vaping littering disrespectful vulgarities
pld designated
""".split()   # PLD: Personal Learning Device
SCHOOL_PRIOR = 9.5          # slip words count as at least this common (log-count; 'bottle' is about 10.5)
PRIOR_CAP = 10.0            # log-count; about 22,000 uses in the word list ('bottle' is 10.5)
DOMAIN_BOOST = 3.0          # per log of how often the word appears in past bookings
OOV_LOGP = 1.0              # log-count given to a word that is in no list
CHANNEL = 3.5               # cost of one full letter change, in log-count units
MARGIN = 1.6                # how much a candidate must win by before the word is changed
MARGIN_SEEN = 0.8           # ...when the reader itself also guessed that word

# Letters that look alike in handwriting: swapping them costs less than a full change.
_SIMILAR = ["od", "ao", "ae", "eo", "ec", "oc", "ce", "nr", "nm", "mw", "nh", "nu", "uv", "il", "lt", "ij", "rv",
            "hb", "hk", "gq", "gy", "sz", "ft", "ue", "ou", "ld", "ci", "ti", "vw", "pf", "yj", "rs", "kl"]
SIMILAR = {a + b for a, b in _SIMILAR} | {b + a for a, b in _SIMILAR}
CHEAP_INDEL = set("ilre'")   # strokes that come and go easily (an extra i or r, a lost e)


SWAP = 0.6   # two neighbouring letters the wrong way round ("perfect" / "prefect"): a common reading slip


def wdist(a: str, b: str) -> float:
    """Edit distance where look-alike letters, thin strokes and swapped neighbours cost less."""
    if a == b:
        return 0.0
    ind = lambda ch: 0.7 if ch in CHEAP_INDEL else 1.0
    n, m = len(a), len(b)
    d = [[0.0] * (m + 1) for _ in range(n + 1)]
    for j in range(1, m + 1):
        d[0][j] = d[0][j - 1] + ind(b[j - 1])
    for i in range(1, n + 1):
        d[i][0] = d[i - 1][0] + ind(a[i - 1])
        for j in range(1, m + 1):
            ca, cb = a[i - 1], b[j - 1]
            sub = 0.0 if ca == cb else (0.45 if ca + cb in SIMILAR else 1.0)
            v = min(d[i - 1][j] + ind(ca), d[i][j - 1] + ind(cb), d[i - 1][j - 1] + sub)
            if i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb and ca != cb:
                v = min(v, d[i - 2][j - 2] + SWAP)
            d[i][j] = v
    return d[n][m]


def _deletes(w: str) -> set[str]:
    return {w[:i] + w[i + 1:] for i in range(len(w))}


@lru_cache(maxsize=1)
def _base():
    counts = {}
    if WORDS_FILE.exists():
        with gzip.open(WORDS_FILE, "rt", encoding="utf8") as f:
            for line in f:
                w, c = line.split()
                counts[w] = int(c)
    logp = {w: math.log(c + 1) for w, c in counts.items()}
    for w in SCHOOL_WORDS:
        logp[w] = max(logp.get(w, 0.0), SCHOOL_PRIOR)
    index = {}
    for w, lp in logp.items():
        if len(w) >= 3:
            keys = _deletes(w) | {w}
            if len(w) >= 5 and lp >= 8.0:   # common longer words: also two letters away (e.g. helang -> belong)
                keys |= {d2 for d in _deletes(w) for d2 in _deletes(d)}
            for d in keys:
                index.setdefault(d, []).append(w)
    return logp, index


@lru_cache(maxsize=1)
def _more() -> dict:
    out = {}
    if MORE_FILE.exists():
        with gzip.open(MORE_FILE, "rt", encoding="utf8") as f:
            for line in f:
                w, c = line.split()
                out[w] = math.log(int(c) + 1)
    return out


_SUFFIXES = [("ing", ("", "e")), ("ed", ("", "e")), ("es", ("",)), ("s", ("",)), ("er", ("", "e")), ("ers", ("", "e")),
             ("ly", ("",)), ("ness", ("",)), ("ment", ("",)), ("ful", ("",)), ("less", ("",)), ("ion", ("", "e"))]
_PREFIXES = ("mis", "un", "re", "dis", "over", "under")


class Speller:
    """Built once per slip read.
    texts: past text of fields that repeat (offences, locations). Its words and word pairs are preferred.
    known: past free text (details). Its words are only treated as real words, never preferred, because
           what one slip says is no evidence for what another says.
    names: student names, treated as real words."""

    def __init__(self, texts=(), names=(), known=()):
        self.logp, self.index = _base()
        self.more = _more()
        self.extra = {}
        self.bigrams = Counter()
        dom = Counter()
        for t in texts:
            ws = _words(t)
            dom.update(ws)
            self.bigrams.update(zip(ws, ws[1:]))
        self.bonus = {}
        for w, c in dom.items():
            self.extra[w] = self.logp.get(w, 7.0)             # a real word...
            self.bonus[w] = DOMAIN_BOOST * math.log(1 + c)    # ...that this kind of field keeps using
        for t in known:
            for w in _words(t):
                if len(w) >= 3 and w not in self.logp:
                    self.extra.setdefault(w, 7.0)
        for n in names:
            for w in _words(n):
                if len(w) >= 3 and w not in self.logp:
                    self.extra.setdefault(w, 7.0)   # a real name: leave it alone, but don't boost it
        self.extra_index = {}
        for w in self.extra:
            if w not in self.logp and len(w) >= 3:
                for d in _deletes(w) | {w}:
                    self.extra_index.setdefault(d, []).append(w)
        self.school = [w for w in SCHOOL_WORDS] + [w for w in dom if len(w) >= 5 and dom[w] >= 3]
        self.school_set = set(SCHOOL_WORDS)
        self.boosted = {w for w, c in dom.items() if c >= 3}   # words that keep coming back in offences/locations

    def known(self, w: str) -> bool:
        return w in self.logp or w in self.extra

    def is_real(self, w: str, depth: int = 0) -> bool:
        """A real English word, even if it isn't common enough to be a correction candidate: in either word
        list, or a form of one ("misusing" from "misuse", "untucking" from "untuck")."""
        if w in self.logp or w in self.extra or w in self.more:
            return True
        if depth > 1 or len(w) < 5:
            return False
        for suf, adds in _SUFFIXES:
            if w.endswith(suf) and len(w) - len(suf) >= 3:
                stem = w[:-len(suf)]
                stems = [stem + a for a in adds]
                if any(x in self.logp or x in self.more or x in self.extra for x in stems):
                    return True
        return any(w.startswith(p) and self.is_real(w[len(p):], depth + 1) for p in _PREFIXES if len(w) - len(p) >= 3)

    def special(self, w: str) -> bool:
        return w in self.school_set or w in self.boosted

    def prior(self, w: str) -> float:
        # Past a point, being more common says nothing: "close" isn't likelier than "class" on a slip.
        # So common words all count the same and the handwriting decides between them.
        p = max(self.logp.get(w, OOV_LOGP), self.extra.get(w, OOV_LOGP), self.more.get(w, OOV_LOGP))
        p = p if p <= PRIOR_CAP else PRIOR_CAP + 0.1 * (p - PRIOR_CAP)   # (only a tie-breaker above the cap)
        return p + self.bonus.get(w, 0.0)

    def candidates(self, w: str) -> set[str]:
        out = {w}
        keys = {w} | _deletes(w)
        if len(w) >= 5:
            keys |= {d2 for d in _deletes(w) for d2 in _deletes(d)}
        for k in keys:
            out.update(self.index.get(k, ()))
            out.update(self.extra_index.get(k, ()))
        # school and booking words: also a bit further away, since they matter most on a slip
        if len(w) >= 5:
            out.update(s for s in self.school if abs(len(s) - len(w)) <= 2 and wdist(w, s) <= 2.6)
        return out

    def channel(self, obs: str, cand: str, sup: dict[str, float]) -> float:
        """How unlike the handwriting `cand` is (0 = exactly what was read)."""
        cost = CHANNEL * wdist(obs, cand)
        if cand in sup and cand != obs:
            # The reader itself considered this word: the cost is how much less likely it found it,
            # not how different it looks.
            rel = sup[cand] / max(sup.get(obs, 0.0), sup[cand], 1e-6)
            cost = min(cost, -3.0 * math.log(max(rel, 1e-3)))
        return cost

    def options(self, raw: str, sup: dict[str, float], k: int = 8) -> list[tuple[str, float]]:
        """For the sentence check: the likeliest words at this spot, with their channel cost.
        Empty when the word should be left alone (short words, codes in capitals, names)."""
        m = re.fullmatch(r"[^A-Za-z']*([A-Za-z']+?)(?:'s|')?[^A-Za-z]*", raw)
        if not m:
            return []
        core = m.group(1)
        obs = core.lower()
        if len(obs) <= 2 or (core.isupper() and len(core) <= 4):
            return []
        if core[:1].isupper() and (not self.known(obs) or obs in self.extra):
            return []   # a name
        cands = self.candidates(obs) | set(sup)
        if self.is_real(obs):   # a real word stays unless the reader also saw something else, or a slip word fits
            cands = {c for c in cands if c == obs or c in sup or self.special(c)}
        scored = []
        for c in cands:
            cost = self.channel(obs, c, sup)
            if c not in sup and cost > CHANNEL * 2.6:
                continue
            # closest to the handwriting first; commonness only as a light tie-breaker
            scored.append((cost - 0.15 * self.prior(c), c, cost - self.bonus.get(c, 0.0)))
        scored.sort()
        return [(c, cost) for _, c, cost in scored[:k]]

    def score(self, obs: str, cand: str, prev: str | None, sup: dict[str, float]) -> float:
        s = self.prior(cand) - self.channel(obs, cand, sup)
        if prev and self.bigrams.get((prev, cand)):
            s += 2.0 * math.log(1 + self.bigrams[(prev, cand)])
        return s

    def fix_words(self, words: list[str], alts: list[dict[str, float]] | None = None) -> tuple[list[str], int]:
        """words: one line as read. alts[i]: other spellings the reader considered for word i, with weights 0..1."""
        out, changed, prev = [], 0, None
        for i, raw in enumerate(words):
            m = re.fullmatch(r"([^A-Za-z']*)([A-Za-z']+?)('s|')?([^A-Za-z]*)", raw)
            if not m:
                out.append(raw)
                prev = None
                continue
            lead, core, poss, tail = m.group(1), m.group(2), m.group(3) or "", m.group(4)
            obs = core.lower()
            sup = (alts[i] if alts and i < len(alts) else {}) or {}
            # Short words and words in capitals (names, class codes, acronyms) are left as written
            # unless the reader itself also saw something else there.
            acronym = core.isupper() and 2 < len(core) <= 4
            skip = len(obs) <= 2 or acronym
            proper = core[:1].isupper() and not self.known(obs)   # probably a name
            cands = ({obs} | set(sup)) if skip else (self.candidates(obs) | set(sup))
            if acronym:   # codes in capitals: only to a slip code that looks almost the same (PLO -> PLD)
                cands |= {w for w in (self.school_set | self.boosted) if len(w) == len(obs) and wdist(obs, w) <= 0.5}
            elif not skip and self.is_real(obs):
                # A real word is left as read ("misusing" is not a misread "missing"), unless the reader itself
                # also saw something else there, or a slip word fits.
                cands = {c for c in cands if c == obs or c in sup or self.special(c)}
            if proper:
                cands = {c for c in cands if wdist(obs, c) <= 1.0} | set(sup) | {obs}
            best, best_s = obs, self.score(obs, obs, prev, sup)
            base = best_s
            for c in cands:
                if c == obs:
                    continue
                # Big changes only to words that matter on a slip, or that the reader itself considered.
                if c not in sup and not self.special(c) and wdist(obs, c) > 1.5:
                    continue
                sc = self.score(obs, c, prev, sup)
                if sc > best_s:
                    best, best_s = c, sc
            if best != obs and best_s - base >= (MARGIN_SEEN if best in sup else MARGIN):
                changed += 1
                core = _match_case(core, best)
                obs = best
            out.append(lead + core + (poss if poss == "'s" else "") + tail)
            prev = obs
        return out, changed


def _words(t: str) -> list[str]:
    return re.findall(r"[a-z]+(?:'[a-z]+)?", (t or "").lower())


def swap_word(token: str, new: str) -> str:
    """Replace the word inside a token, keeping its punctuation and capitals."""
    m = re.fullmatch(r"([^A-Za-z']*)([A-Za-z']+?)('s|')?([^A-Za-z]*)", token)
    if not m:
        return token
    return m.group(1) + _match_case(m.group(2), new) + (m.group(3) if m.group(3) == "'s" else "") + m.group(4)


def _match_case(like: str, w: str) -> str:
    if like.isupper() and len(like) > 1:
        return w.upper()
    if like[:1].isupper():
        return w[:1].upper() + w[1:]
    return w


def align_alts(best: str, others: list[tuple[str, float]]) -> list[dict[str, float]]:
    """For each word of the best reading, what the other readings had in the same place.
    others: (text, weight) with weight 0..1 relative to the best reading."""
    bw = best.split()
    keyb = [re.sub(r"[^a-z']", "", w.lower()) for w in bw]
    total = 1.0 + sum(wt for _, wt in others)
    alts = [{k: 1.0 / total} if k else {} for k in keyb]
    for text, wt in others:
        ow = [re.sub(r"[^a-z']", "", w.lower()) for w in text.split()]
        for tag, i1, i2, j1, j2 in SequenceMatcher(None, keyb, ow, autojunk=False).get_opcodes():
            if tag == "equal" or (tag == "replace" and i2 - i1 == j2 - j1):
                for a, b in zip(range(i1, i2), range(j1, j2)):
                    if ow[b]:
                        alts[a][ow[b]] = alts[a].get(ow[b], 0.0) + wt / total
    return alts


def correct(text: str, others: list[tuple[str, float]] | None = None, speller: Speller | None = None) -> tuple[str, int]:
    """Correct one line. Returns (text, number of words changed)."""
    sp = speller or Speller()
    alts = align_alts(text, others or []) if others else None
    words, n = sp.fix_words(text.split(), alts)
    return " ".join(words), n


# Offences --------------------------------------------------------------------------------------
STARTER_OFFENCES = [
    "Eating in class", "Drinking in class", "Eating outside the canteen", "Using phone in class",
    "Using phone during assembly", "Using phone without permission", "Wearing earphones", "Playing games in class",
    "Improper attire", "Shirt untucked", "Not wearing lanyard", "Wrong shoes", "Wearing jacket in class",
    "Hair too long", "Coloured hair", "Fringe too long", "Earrings / piercing",
    "Late for assembly", "Late for class", "Littering", "Loitering during lesson time",
    "Misuse of facilities", "Vandalism", "Running in the corridor", "Rude to a prefect", "Disrespect to a prefect",
    "Vulgar language", "Talking back to a prefect", "Skipping lessons",
]


def offence_sim(read: str, known: str) -> float:
    """0..1: how well an offence as read matches a known offence (word by word, both directions)."""
    a, b = _words(read), _words(known)
    if not a or not b:
        return 0.0

    def one(x, y):
        return 1 - min(1.0, wdist(x, y) / max(len(x), len(y)))

    def cover(xs, ys):
        return sum(max(one(x, y) for y in ys) for x in xs) / len(xs)
    return 0.4 * cover(a, b) + 0.6 * cover(b, a)


def suggest_offences(read: str, known: list[str], k: int = 3, cutoff: float = 0.55) -> list[dict]:
    seen, scored = set(), []
    for o in known:
        key = o.strip().lower()
        if not key or key in seen:
            continue
        seen.add(key)
        s = offence_sim(read, o)
        if s >= cutoff:
            scored.append((s, o.strip()))
    scored.sort(reverse=True)
    return [{"text": o, "score": round(s, 2)} for s, o in scored[:k]]
