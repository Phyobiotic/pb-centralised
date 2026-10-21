"""Train the handwriting reader (TrOCR) on handwriting like the prefects'.

    pb finetune --gnhk        first time: GNHK (real-world phone photos of handwriting) + your slip lines
    pb finetune               later: your slip lines (with some GNHK mixed in, so it doesn't forget)

Where the lines come from:
  * GNHK, after `pb gnhk` (see backend/ocr/gnhk.py)
  * slip lines: every slip read saves its line images; the text comes from the submitted booking or from
    the "Teach the reader" page. About 1 in 7 lines is a test line: never trained on, only used to measure.

It prints the character error rate (CER: share of characters wrong) on the test lines before and after,
and keeps the model only if it got better. The model is saved to data/models/trocr-finetuned, which the
app uses automatically after a restart.

A graphics card (NVIDIA, with the CUDA build of PyTorch) makes this ~20x faster. Without one it still
runs, just slowly; use --max-gnhk 2000 to keep it short.
"""
from __future__ import annotations

import argparse
import json
import random
import sqlite3
import time
from datetime import date

import cv2
import numpy as np

from ..config import DB_PATH, MODEL_DIR
from . import dataset, gnhk
from .match import lev

OUT = MODEL_DIR / "trocr-finetuned"
BASE = "microsoft/trocr-base-handwritten"


def cer(pred: str, truth: str) -> float:
    return lev(pred, truth) / max(1, len(truth))


def slip_lines():
    """(train, test) from the ocr_lines table."""
    if not DB_PATH.exists():
        return [], []
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    try:
        rows = [dict(r) for r in con.execute("SELECT file, text, status, split FROM ocr_lines WHERE text IS NOT NULL AND text != ''"
                                             " AND status IN ('auto','verified')")]
    except sqlite3.OperationalError:
        rows = []
    con.close()
    for r in rows:
        r["path"] = str(dataset.LINES_DIR / r["file"])
    rows = [r for r in rows if (dataset.LINES_DIR / r["file"]).exists()]
    train = [r for r in rows if r["split"] == "train"]
    test = [r for r in rows if r["split"] == "test" and r["status"] == "verified"]   # only lines a person checked
    return train, test


def augment(g: np.ndarray, rng: random.Random) -> np.ndarray:
    """Small changes a phone photo might have: tilt, size, blur, contrast, pen thickness."""
    h, w = g.shape
    if rng.random() < 0.5:
        M = cv2.getRotationMatrix2D((w / 2, h / 2), rng.uniform(-2.5, 2.5), rng.uniform(0.92, 1.08))
        g = cv2.warpAffine(g, M, (w, h), borderValue=255)
    if rng.random() < 0.3:
        k = np.ones((2, 2), np.uint8)
        g = cv2.erode(g, k) if rng.random() < 0.5 else cv2.dilate(g, k)   # thicker / thinner pen
    if rng.random() < 0.3:
        g = cv2.GaussianBlur(g, (3, 3), rng.uniform(0.3, 1.0))
    if rng.random() < 0.4:
        a, b = rng.uniform(0.8, 1.15), rng.uniform(-15, 15)
        g = np.clip(g.astype(np.float32) * a + b, 0, 255).astype(np.uint8)
    return g


def _first(*vals):
    return next((v for v in vals if v is not None), None)


def _set_special_tokens(model, tok):
    """The start/pad/end token ids, set everywhere transformers might look for them. Where they live
    changed between versions (model config, generation config, decoder config), so read and write all three.
    The start token must stay the one the model was trained with, or training and reading disagree."""
    cfgs = [model.config, getattr(model, "generation_config", None), getattr(model.config, "decoder", None)]
    get = lambda name: _first(*[getattr(c, name, None) for c in cfgs if c is not None])
    start = _first(get("decoder_start_token_id"), tok.eos_token_id, tok.cls_token_id, tok.bos_token_id)
    pad = _first(get("pad_token_id"), tok.pad_token_id)
    eos = _first(get("eos_token_id"), tok.sep_token_id, tok.eos_token_id)
    for c in cfgs:
        if c is None:
            continue
        for name, v in (("decoder_start_token_id", start), ("pad_token_id", pad), ("eos_token_id", eos)):
            try:
                setattr(c, name, v)
            except Exception:
                pass


def main():
    ap = argparse.ArgumentParser(description="Train the handwriting reader.")
    ap.add_argument("--gnhk", action="store_true", help="train on GNHK (run pb gnhk first) as well as slip lines")
    ap.add_argument("--max-gnhk", type=int, default=0, help="use at most this many GNHK lines (0 = all)")
    ap.add_argument("--epochs", type=int, default=0, help="default: 3 with --gnhk, else 8")
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--lr", type=float, default=4e-5)
    ap.add_argument("--base", default="", help="model to start from (default: your last trained model, else " + BASE + ")")
    args = ap.parse_args()

    import torch
    from PIL import Image
    from transformers import TrOCRProcessor, VisionEncoderDecoderModel

    rng = random.Random(0)
    s_train, s_test = slip_lines()
    g_train = gnhk.load("train") if args.gnhk else []
    if args.gnhk and not g_train:
        raise SystemExit("No GNHK lines yet. Download GNHK and run: pb gnhk")
    if not args.gnhk and (OUT / "config.json").exists():
        g_train = gnhk.load("train")   # a share of GNHK keeps the reader from forgetting general handwriting
        rng.shuffle(g_train)
        g_train = g_train[:max(500, 2 * len(s_train))]
    if args.max_gnhk:
        rng.shuffle(g_train)
        g_train = g_train[:args.max_gnhk]
    g_test = gnhk.load("test", limit=300)
    if len(s_train) + len(g_train) < 30:
        raise SystemExit(f"Only {len(s_train)} slip lines with text so far. Label lines on the Teach the reader page, "
                         "submit more bookings, or add GNHK (pb gnhk, then pb finetune --gnhk).")
    train = g_train + s_train * 3          # slip lines count 3x: they're what matters
    rng.shuffle(train)
    epochs = args.epochs or (3 if args.gnhk else 8)

    device = "cuda" if torch.cuda.is_available() else "cpu"
    base = args.base or (str(OUT) if (OUT / "config.json").exists() else BASE)
    print(f"Training on {len(g_train)} GNHK + {len(s_train)} slip lines (x3), {epochs} epochs, on {device.upper()}")
    print(f"Test lines: {len(s_test)} slip, {len(g_test)} GNHK.   Starting from {base}")
    if device == "cpu":
        print("  No graphics card in use: this will be slow. With an NVIDIA card, install the CUDA build of PyTorch "
              "(see README, 'Training the reader').")
    if len(s_test) < 15:
        print(f"  Only {len(s_test)} checked slip test lines: accuracy on slips can't be measured well yet. "
              "Check test lines on the Teach the reader page (aim for 40).")

    processor = TrOCRProcessor.from_pretrained(base)
    model = VisionEncoderDecoderModel.from_pretrained(base).to(device)
    tok = processor.tokenizer
    _set_special_tokens(model, tok)

    def image(r, aug=False):
        g = cv2.imread(r["path"], cv2.IMREAD_GRAYSCALE)
        if g is None:
            g = np.full((64, 256), 255, np.uint8)
        if aug:
            g = augment(g, rng)
        return Image.fromarray(cv2.cvtColor(g, cv2.COLOR_GRAY2RGB))

    def evaluate(rows):
        if not rows:
            return None
        model.eval()
        total = 0.0
        with torch.no_grad():
            for i in range(0, len(rows), 16):
                b = rows[i:i + 16]
                px = processor(images=[image(r) for r in b], return_tensors="pt").pixel_values.to(device)
                with torch.autocast(device_type=device, dtype=torch.float16, enabled=device == "cuda"):
                    ids = model.generate(px, max_new_tokens=64, num_beams=3)
                out = processor.batch_decode(ids, skip_special_tokens=True)
                total += sum(cer(p.strip(), r["text"]) for p, r in zip(out, b))
        return total / len(rows)

    def report(tag, sc, gc):
        parts = [f"slip test lines {sc:.1%}" if sc is not None else None, f"GNHK test lines {gc:.1%}" if gc is not None else None]
        print(f"{tag}: characters wrong on " + ", ".join(p for p in parts if p))

    before = {"slip_test_cer": evaluate(s_test), "gnhk_test_cer": evaluate(g_test)}
    report("Before", before["slip_test_cer"], before["gnhk_test_cer"])
    use_slip = len(s_test) >= 15
    key = "slip_test_cer" if use_slip else "gnhk_test_cer"
    if before[key] is None:
        key = "slip_test_cer" if before["slip_test_cer"] is not None else None
    best = before[key] if key else None

    opt = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=0.01)
    steps = epochs * ((len(train) + args.batch - 1) // args.batch)
    sched = torch.optim.lr_scheduler.LambdaLR(opt, lambda s: min(1.0, (s + 1) / 200) * max(0.05, 1 - s / steps))
    scaler = torch.amp.GradScaler("cuda", enabled=device == "cuda")
    saved = False
    for ep in range(epochs):
        model.train()
        rng.shuffle(train)
        t0, loss_sum = time.time(), 0.0
        for i in range(0, len(train), args.batch):
            b = train[i:i + args.batch]
            px = processor(images=[image(r, aug=True) for r in b], return_tensors="pt").pixel_values.to(device)
            labels = tok([r["text"] for r in b], padding=True, truncation=True, max_length=96, return_tensors="pt").input_ids
            labels[labels == tok.pad_token_id] = -100
            with torch.autocast(device_type=device, dtype=torch.float16, enabled=device == "cuda"):
                loss = model(pixel_values=px, labels=labels.to(device)).loss
            scaler.scale(loss).backward()
            scaler.unscale_(opt)
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            scaler.step(opt)
            scaler.update()
            opt.zero_grad()
            sched.step()
            loss_sum += loss.item() * len(b)
            done = i // args.batch + 1
            if done % 200 == 0:
                print(f"  epoch {ep + 1}: {done * args.batch}/{len(train)} lines, {time.time() - t0:.0f}s")
        sc, gc = evaluate(s_test), evaluate(g_test)
        print(f"epoch {ep + 1}/{epochs}: training loss {loss_sum / len(train):.3f}")
        report(f"  after epoch {ep + 1}", sc, gc)
        now = {"slip_test_cer": sc, "gnhk_test_cer": gc}
        if key is None or best is None or now[key] < best:
            best = now[key] if key else None
            OUT.mkdir(parents=True, exist_ok=True)
            model.save_pretrained(OUT)
            processor.save_pretrained(OUT)
            (OUT / "metrics.json").write_text(json.dumps({
                "date": date.today().isoformat(), "before": before, "after": now, "measured_on": key,
                "trained_on": {"gnhk": len(g_train), "slip": len(s_train)}, "test_lines": {"slip": len(s_test), "gnhk": len(g_test)},
            }, indent=1))
            saved = True
            print(f"  saved (best so far) to {OUT}")
    if saved:
        print("Done. Restart run.bat to use the trained reader.")
    else:
        print("The trained reader wasn't better than the one you have, so nothing was saved.")


if __name__ == "__main__":
    main()
