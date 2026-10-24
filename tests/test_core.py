"""Run with:  python -m pytest tests   (or: python tests/test_core.py)

Uses only synthetic data, so it is safe to keep in the repository.
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("PB_DATA_DIR", tempfile.mkdtemp(prefix="pbtest"))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from backend import vwts  # noqa: E402
from backend.ocr import align, ink  # noqa: E402
from backend.ocr.chars import segment, string_prob  # noqa: E402
from backend.ocr.layout import SIGNATURE_BOX, TEMPLATE_DIR, TYPE_OPTIONS  # noqa: E402
from backend.ocr.match import name_sim, parse_date, parse_time, rank_students  # noqa: E402


def W(offences):
    return [{"offence": o} for o in offences]


def test_vwts_same_offence():
    assert vwts.level(W([]), "same")["level"] == 0
    assert vwts.level(W(["Attire"]), "same", "Attire")["level"] == 2
    assert vwts.level(W(["Attire", "Hair"]), "same", "Attire")["level"] == 2
    assert vwts.level(W(["Attire", "Attire"]), "same", "Attire")["level"] == 3
    assert vwts.level(W(["Attire", "Hair"]), "same", "Device Misuse")["level"] == 1


def test_vwts_any_offence():
    assert vwts.level(W(["Attire", "Hair"]), "any", "Device Misuse")["level"] == 3
    used = vwts.counted_in_booking([{"offence": "Attire"}, {"offence": "Hair"}], "same", "Attire")
    assert used == [{"offence": "Attire"}]


def test_dates_and_times():
    assert parse_date("2/9/26") == "2026-09-02"
    assert parse_date("21/3/2026") == "2026-03-21"
    assert parse_date("nonsense") == ""
    assert parse_time("3.00pm") == "15:00"
    assert parse_time("3.00") == "15:00"
    assert parse_time("9:15am") == "09:15"


def test_name_matching():
    assert name_sim("Tan Jiahui", "TAN JIA HUI") > 0.9
    assert name_sim("Jonah Koh", "Jonnah Koh Wen Hao") > 0.8
    assert name_sim("Tan Wei", "Kumar Arjun") < 0.4
    students = [{"id": "a", "name": "TAN JIA HUI", "class": "2D", "reg": 20},
                {"id": "b", "name": "LIM ZI HAO", "class": "3A", "reg": 4}]
    top = rank_students(students, name_text="Tan Jiahui", class_text="2D", reg_text="20")
    assert top[0][1]["id"] == "a"


def test_string_prob_tolerates_one_extra_glyph():
    p = [{"2": 0.9}, {"D": 0.8}]
    assert string_prob(p, "2D") > 0.8
    assert string_prob(p + [{"Z": 0.5}], "2D") > 0.5   # a letter split in two
    assert string_prob(p, "3C") < 0.01


def _synthetic_slip(side, scribble_in=None):
    """Template + optional pen marks, then a perspective warp like a phone photo on a dark table."""
    tpl = cv2.imread(str(TEMPLATE_DIR / f"{side}.png"))
    img = tpl.copy()
    if scribble_in:
        x0, y0, x1, y1 = scribble_in
        pts = np.array([[x0 + 30, y1 - 25], [x0 + 90, y0 + 20], [x0 + 140, y1 - 20], [x0 + 210, y0 + 25], [x0 + 260, y1 - 30]], np.int32)
        cv2.polylines(img, [pts], False, (40, 30, 30), 3, cv2.LINE_AA)
    h, w = img.shape[:2]
    canvas = np.full((h + 400, w + 400, 3), 60, np.uint8)
    src = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
    dst = np.float32([[230, 160], [w + 150, 230], [w + 190, h + 260], [190, h + 210]])
    M = cv2.getPerspectiveTransform(src, dst)
    cv2.warpPerspective(img, M, (w + 400, h + 400), dst=canvas, borderMode=cv2.BORDER_TRANSPARENT)
    return canvas


def test_alignment_and_signature():
    signed = align.align(_synthetic_slip("front", SIGNATURE_BOX), "front")
    assert signed.ok, signed
    assert ink.signature_check(ink.handwriting(signed.image, "front"))["present"]
    blank = align.align(_synthetic_slip("front"), "front")
    assert not ink.signature_check(ink.handwriting(blank.image, "front"))["present"]


def test_circled_type():
    x0, y0, x1, y1 = TYPE_OPTIONS["Hair"]
    img = cv2.imread(str(TEMPLATE_DIR / "back.png"))
    cv2.ellipse(img, ((x0 + x1) // 2, (y0 + y1) // 2), ((x1 - x0) // 2 - 8, (y1 - y0) // 2 - 20), 0, 0, 360, (40, 30, 30), 3)
    a = align.align(img, "back")
    assert ink.circled_type(ink.handwriting(a.image, "back"))["type"] == "Hair"


def test_segment_two_digits():
    m = np.zeros((80, 140), np.uint8)
    cv2.putText(m, "2", (10, 65), cv2.FONT_HERSHEY_SIMPLEX, 2, 1, 4)
    cv2.putText(m, "7", (75, 65), cv2.FONT_HERSHEY_SIMPLEX, 2, 1, 4)
    assert len(segment(m)) == 2


if __name__ == "__main__":
    fails = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            try:
                fn()
                print("PASS", name)
            except Exception as e:  # noqa: BLE001
                fails += 1
                print("FAIL", name, repr(e))
    sys.exit(1 if fails else 0)


def test_spell_fixes_misreads_but_keeps_real_words():
    from backend.ocr.spell import Speller, correct, suggest_offences, STARTER_OFFENCES
    sp = Speller(names=["JONNAH KOH WEN HAO"])
    assert correct("did not belang in class", speller=sp)[0] == "did not belong in class"
    assert correct("Jonnah was using his phane in clas", speller=sp)[0] == "Jonnah was using his phone in class"
    assert correct("Misusing PLD in math class", speller=sp)[0] == "Misusing PLD in math class"   # real word: left alone
    assert correct("Mususe of PLO", speller=Speller(texts=["Misuse of PLD"] * 3))[0] == "Misuse of PLD"
    assert correct("was rude to the prefect when told to keep his phone", speller=sp) == \
        ("was rude to the prefect when told to keep his phone", 0)
    assert correct("2D classroom", speller=sp)[0] == "2D classroom"
    # the reader's other guesses can settle a real-word misread
    assert correct("he was stroking him", [("he was striking him", 0.9)], sp)[0] == "he was striking him"
    assert correct("drank a strike bottle", [("drank a sprite bottle", 0.8)], sp)[0] == "drank a strike bottle"  # reader's pick stands
    # words from past bookings are preferred
    # repeated offences are preferred...
    sp2 = Speller(texts=["Talking back to prefect"] * 10)
    assert correct("Talking back to prefer", speller=sp2)[0] == "Talking back to prefect"
    # ...but past free text never pulls one real word toward another
    sp3 = Speller(known=["drank a sprite bottle"] * 50)
    assert correct("was striking his classmate", speller=sp3)[0] == "was striking his classmate"
    assert correct("drank a strike bottle", speller=sp3)[0] == "drank a strike bottle"
    assert suggest_offences("usin phone in clss", STARTER_OFFENCES)[0]["text"] == "Using phone in class"


def test_sentence_check_picks_guesses_that_make_sense():
    from backend.ocr import lm, spell

    class Fake:   # stands in for the language model: likes sensible phrases
        ok = True
        good = {"sprite bottle": 6.0, "drank a sprite": 4.0, "punching a": 3.0}

        def score(self, texts):
            return [sum(v for k, v in self.good.items() if k in t.lower()) for t in texts]
    sp = spell.Speller(names=["JONNAH KOH"])
    raw = "but drank a strike battle in front of prefect".split()
    sups = [{} for _ in raw]
    sups[3] = {"strike": 0.6, "sprite": 0.4}           # the reader's second guesses
    sups[4] = {"battle": 0.6, "bottle": 0.4}
    assert " ".join(lm.refine(raw, raw, sups, sp, lm=Fake())[0]) == "but drank a sprite bottle in front of prefect"
    # a real word the reader never doubted stays, however much better another word reads
    r2 = "Misusing PLD in math class".split()
    assert lm.refine(r2, r2, [{} for _ in r2], sp, lm=Fake())[0] == r2
    r = "Jonnah was rude to the prefect".split()      # nothing better: unchanged, names untouched
    assert lm.refine(r, r, [{} for _ in r], sp, lm=Fake()) == (r, 0)


def test_line_labels_follow_the_confirmed_text():
    from backend.ocr.dataset import match_lines, split_for
    read = ["was too that sweet drinks", "but drank a strike bottle", "about punching a pretext"]
    typed = ["was told that sweet drinks but drank a sprite bottle. Also was talking about punching a prefect"]
    assert match_lines(read, typed) == ["was told that sweet drinks", "but drank a sprite bottle.", "about punching a prefect"]
    assert match_lines(["zzzz qqqq"], ["was told"]) == [None]          # not sure: left for a person to label
    assert split_for("abc") == split_for("abc")                         # a test line stays a test line


def test_env_lines_allow_trailing_comments():
    from backend.config import _parse_env_line as p
    assert p("GEMINI_API_KEY=   # none yet") == ("GEMINI_API_KEY", "")
    assert p("GEMINI_API_KEY=aaa,bbb") == ("GEMINI_API_KEY", "aaa,bbb")
    assert p('SMTP_PASSWORD="pa #ss word" # note') == ("SMTP_PASSWORD", "pa #ss word")
    assert p("SMTP_PASSWORD=ab#cd") == ("SMTP_PASSWORD", "ab#cd")             # a # without a space before it is part of the value
    assert p("# a comment") is None and p("no equals sign") is None


def test_cloud_reader_is_gated_and_cleans_answers():
    import json
    from backend import config
    from backend.ocr import cloudread
    img = np.full((40, 200), 255, np.uint8)
    old = (config.CLOUD_READER, config.GEMINI_API_KEY, cloudread._post)
    try:
        sent = []
        cloudread._post = lambda *a, **k: sent.append(1) or {}
        config.CLOUD_READER, config.GEMINI_API_KEY = "gemini", "k"
        assert cloudread.enabled() and "TEST" not in cloudread.status()["label"]

        def fake(url, headers, body):
            assert "k" not in url and headers["x-goog-api-key"] == "k"                                  # the key never goes in the URL
            return {"candidates": [{"content": {"parts": [{"text": json.dumps({"name": "  Tan   Jia Hui "})}]}}]}
        cloudread._post = fake
        assert cloudread.read_crops({"name": img}) == {"name": "Tan Jia Hui"}
        cloudread._post = lambda *a, **k: (_ for _ in ()).throw(OSError("down"))
        assert cloudread.read_crops({"name": img}) is None                                              # failure: local reader is used
        import urllib.error
        config.GEMINI_API_KEY, used = "a, b", []                                                        # two keys take turns
        def two(url, headers, body):
            used.append(headers["x-goog-api-key"])
            return {"candidates": [{"content": {"parts": [{"text": json.dumps({"name": "x"})}]}}]}
        cloudread._post = two
        for _ in range(4):
            cloudread.read_crops({"name": img})
        assert used[0] != used[1] and used[0] == used[2] and set(used) == {"a", "b"}
        def limited(url, headers, body):                                                                # first key rate-limited: use the other
            used.append(headers["x-goog-api-key"])
            if len([u for u in used if u]) % 2 == 1:
                raise urllib.error.HTTPError(url, 429, "Too Many Requests", {}, None)
            return {"candidates": [{"content": {"parts": [{"text": json.dumps({"name": "ok"})}]}}]}
        used.clear(); cloudread._post = limited
        assert cloudread.read_crops({"name": img}) == {"name": "ok"} and len(used) == 2
    finally:
        config.CLOUD_READER, config.GEMINI_API_KEY, cloudread._post = old
    assert cloudread.clean_class("2d", ["2D"]) == "2D" and cloudread.clean_class("9Z", None) == "" and cloudread.clean_class("2Q", None) == ""
    assert cloudread.clean_reg("No. 20") == "20" and cloudread.clean_reg("abc") == "" and cloudread.clean_reg("20000") == ""


def test_cloud_reader_reads_offence_and_details_without_struck_words():
    import numpy as np
    from backend import config
    from backend.ocr import cloudread
    img = np.full((80, 400, 3), 255, np.uint8)
    old = (config.CLOUD_READER, config.GEMINI_API_KEY, config.CLOUD_TEXT, cloudread._post)
    try:
        config.CLOUD_READER, config.GEMINI_API_KEY, config.CLOUD_TEXT = "gemini", "k", ""
        assert cloudread.text_enabled()
        seen = []
        def fake(url, headers, body):
            seen.append(body["contents"][0]["parts"][0]["text"])
            return {"candidates": [{"content": {"parts": [{"text": '{"offence": "Eating in the toilet", "details": "This is a test.\\n\\nHe ate a kit-kat."}'}]}}]}
        cloudread._post = fake
        out = cloudread.read_crops({"offence": img, "details": img})
        assert out == {"offence": "Eating in the toilet", "details": "This is a test.\nHe ate a kit-kat."}
        assert "crossed out" in seen[0]
        config.CLOUD_TEXT = "off"
        assert not cloudread.text_enabled()
    finally:
        (config.CLOUD_READER, config.GEMINI_API_KEY, config.CLOUD_TEXT, cloudread._post) = old


def test_cloud_reader_can_read_the_whole_photos():
    import json as _j
    import cv2
    import numpy as np
    from backend import config
    from backend.ocr import cloudread
    ok, buf = cv2.imencode(".jpg", np.full((120, 200, 3), 255, np.uint8))
    raw = buf.tobytes()
    old = (config.CLOUD_READER, config.GEMINI_API_KEY, config.CLOUD_FULL, cloudread._post)
    try:
        config.CLOUD_READER, config.GEMINI_API_KEY, config.CLOUD_FULL = "gemini", "k", ""
        assert cloudread.full_enabled()
        seen = {}
        def fake(url, headers, body):
            seen["parts"] = body["contents"][0]["parts"]
            ans = {k: "" for k in cloudread.SLIP_FIELDS}
            ans.update(offender_name="Tan Jia Hui", offence="Eating in the toilet", details="Line one.\nLine two.")
            return {"candidates": [{"content": {"parts": [{"text": _j.dumps(ans)}]}}]}
        cloudread._post = fake
        out = cloudread.read_slip(raw, raw)
        assert out["offender_name"] == "Tan Jia Hui" and out["details"] == "Line one.\nLine two."
        assert sum(1 for p in seen["parts"] if "inline_data" in p) == 2 and "crossed out" in seen["parts"][0]["text"]
        config.CLOUD_FULL = "off"
        assert not cloudread.full_enabled() and cloudread.read_slip(raw, None) is None
    finally:
        (config.CLOUD_READER, config.GEMINI_API_KEY, config.CLOUD_FULL, cloudread._post) = old


def test_database_url_with_odd_password_characters():
    from backend.config import _fix_db_url as f
    assert f("postgresql://postgres.ab:pa@ss/w#rd2011@aws-0-x.pooler.supabase.com:5432/postgres") == \
        "postgresql://postgres.ab:pa%40ss%2Fw%23rd2011@aws-0-x.pooler.supabase.com:5432/postgres"
    assert f("postgresql://u:already%40encoded@h:5432/db") == "postgresql://u:already%40encoded@h:5432/db"
    assert f("postgresql://u:plain@h:5432/db") == "postgresql://u:plain@h:5432/db"
    assert f("") == ""
