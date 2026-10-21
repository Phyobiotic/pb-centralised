"""Train the character model.

    python -m backend.ocr.train            # synthetic + sklearn digits + EMNIST (if downloaded) + your slips
    python -m backend.ocr.train --quick    # small run, for testing the pipeline

Training data, in order of how much it matters for your slips:
  1. Characters cut from real, confirmed booking slips (data/ocr_dataset/chars), weighted x5.
  2. EMNIST balanced: 112k real handwritten digits/letters (run `python -m backend.ocr.emnist` first).
  3. scikit-learn's bundled handwritten digits (1,797 samples).
  4. Synthetic characters drawn in several fonts with random slant, rotation and stroke width,
     so ':' '/' '.' '-' and every letter exist even before real data does.
A slice of the real-slip characters (or EMNIST test set) is held out and the accuracy is printed.
"""
from __future__ import annotations

import argparse
import json
import time

import cv2
import numpy as np

from ..config import DATA_DIR, MODEL_DIR
from . import chars as C
from . import dataset

FONTS = [cv2.FONT_HERSHEY_SIMPLEX, cv2.FONT_HERSHEY_PLAIN, cv2.FONT_HERSHEY_DUPLEX, cv2.FONT_HERSHEY_COMPLEX,
         cv2.FONT_HERSHEY_TRIPLEX, cv2.FONT_HERSHEY_SCRIPT_SIMPLEX, cv2.FONT_HERSHEY_SCRIPT_COMPLEX,
         cv2.FONT_HERSHEY_COMPLEX_SMALL]


def synth_char(ch: str, R: np.random.Generator) -> np.ndarray:
    c = np.zeros((96, 96), np.uint8)
    cv2.putText(c, ch, (20, 70), FONTS[R.integers(len(FONTS))], R.uniform(1.6, 2.6), int(R.integers(2, 6)), 255, cv2.LINE_AA)
    M = cv2.getRotationMatrix2D((48, 48), R.uniform(-14, 14), 1.0)
    M[0, 1] += R.uniform(-0.3, 0.3)
    M[0, 0] *= R.uniform(0.75, 1.25)
    c = cv2.warpAffine(c, M, (96, 96))
    return C.norm_glyph(c > 100)


def build_dataset(n_synth: int, emnist_limit: int, seed: int = 0, log=print):
    R = np.random.default_rng(seed)
    X, y, w = [], [], []

    def add(glyph, label, weight=1.0):
        X.append(C.features(glyph)); y.append(label); w.append(weight)

    for ch in C.CHARSET:
        for _ in range(n_synth):
            add(synth_char(ch, R), ch, 0.5)
    log(f"synthetic: {len(y)}")

    from sklearn.datasets import load_digits
    d = load_digits()
    for img, t in zip(d.images, d.target):
        g = cv2.resize((img * 16).clip(0, 255).astype(np.uint8), (24, 24), interpolation=cv2.INTER_CUBIC)
        add(C.norm_glyph(g > 60), str(t))
    log(f"+ sklearn digits: {len(y)}")

    emnist_test = None
    root = DATA_DIR / "datasets" / "emnist"
    if (root / "emnist-balanced-train-images-idx3-ubyte.gz").exists():
        from .emnist import load_balanced
        imgs, labels = load_balanced(root, "train")
        keep = np.isin(labels, list(C.CHARSET))
        imgs, labels = imgs[keep], labels[keep]
        idx = R.permutation(len(labels))[:emnist_limit]
        for i in idx:
            add(C.norm_glyph(imgs[i] > 100), labels[i])
        log(f"+ EMNIST: {len(y)}")
        ti, tl = load_balanced(root, "test")
        keep = np.isin(tl, list(C.CHARSET))
        sel = R.permutation(keep.sum())[:3000]
        emnist_test = (ti[keep][sel], tl[keep][sel])
    else:
        log("EMNIST not found (run `python -m backend.ocr.emnist` to add 112k real handwritten characters)")

    real_X, real_y = dataset.load_chars()
    held = []
    if real_X:
        order = R.permutation(len(real_y))
        n_hold = max(1, len(order) // 5) if len(order) >= 10 else 0
        for k, i in enumerate(order):
            if k < n_hold:
                held.append((real_X[i], real_y[i]))
            else:
                add(real_X[i], real_y[i], 5.0)
    log(f"+ your slips: {len(real_y) - len(held)} train, {len(held)} held out")
    return np.array(X), np.array(y), np.array(w), held, emnist_test


def train(quick: bool = False, log=print) -> dict:
    import warnings
    from sklearn.svm import SVC
    import joblib
    warnings.filterwarnings("ignore", category=FutureWarning)  # sklearn's SVC(probability=True) deprecation notice
    t0 = time.time()
    X, y, w, held, emnist_test = build_dataset(n_synth=40 if quick else 160, emnist_limit=3000 if quick else 40000, log=log)
    log(f"training on {len(y)} characters...")
    # Probability calibration is built in so the matcher can weigh alternatives.
    clf = SVC(C=10, gamma="scale", probability=True, cache_size=1000)
    clf.fit(X, y, sample_weight=w)
    report = {"samples": int(len(y)), "seconds": round(time.time() - t0, 1)}
    if held:
        pred = clf.predict(np.stack([C.features(g) for g, _ in held]))
        report["accuracy_your_slips"] = round(float(np.mean(pred == np.array([l for _, l in held]))), 3)
        report["held_out_your_slips"] = len(held)
    if emnist_test is not None:
        ti, tl = emnist_test
        pred = clf.predict(np.stack([C.features(C.norm_glyph(g > 100)) for g in ti]))
        report["accuracy_emnist_test"] = round(float(np.mean(pred == tl)), 3)
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    joblib.dump(clf, MODEL_DIR / "chars.joblib")
    (MODEL_DIR / "chars.json").write_text(json.dumps(report, indent=2))
    log(json.dumps(report, indent=2))
    return report


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true")
    train(quick=ap.parse_args().quick)
