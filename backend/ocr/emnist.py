"""EMNIST: ~130,000 real handwritten digits and letters (NIST), used to train the character model.

`python -m backend.ocr.emnist` downloads the official archive (about 560 MB, once) into
data/datasets/emnist and keeps only the "balanced" split.
"""
from __future__ import annotations

import gzip
import shutil
import struct
import sys
import urllib.request
import zipfile
from pathlib import Path

import numpy as np

URL = "https://biometrics.nist.gov/cs_links/EMNIST/gzip.zip"
PAGE = "https://www.nist.gov/itl/products-and-services/emnist-dataset"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"
# EMNIST "balanced" label index -> character (47 classes; some lowercase letters are merged).
BALANCED = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabdefghnqrt"


def read_idx(path: Path) -> np.ndarray:
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(path, "rb") as f:
        magic = struct.unpack(">I", f.read(4))[0]
        ndim = magic & 0xFF
        dims = struct.unpack(">" + "I" * ndim, f.read(4 * ndim))
        return np.frombuffer(f.read(), dtype=np.uint8).reshape(dims)


def load_balanced(root: Path, split: str = "train"):
    """Images (N, 28, 28) upright, and labels as characters (uppercased)."""
    root = Path(root)
    imgs = read_idx(root / f"emnist-balanced-{split}-images-idx3-ubyte.gz")
    labels = read_idx(root / f"emnist-balanced-{split}-labels-idx1-ubyte.gz")
    imgs = np.transpose(imgs, (0, 2, 1))  # EMNIST is stored transposed
    chars = np.array([BALANCED[i].upper() for i in labels])
    return imgs, chars


def download(root: Path) -> Path:
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    need = [f"emnist-balanced-{s}-{k}-idx{n}-ubyte.gz" for s in ("train", "test") for k, n in (("images", 3), ("labels", 1))]
    if all((root / n).exists() for n in need):
        print("EMNIST already downloaded.")
        return root
    zpath = root / "gzip.zip"
    if not zpath.exists():
        print(f"Downloading EMNIST from {URL} (~560 MB)...")
        part = root / "gzip.zip.part"
        try:
            req = urllib.request.Request(URL, headers={"User-Agent": UA, "Accept": "*/*"})
            with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as out:
                total, done = int(r.headers.get("Content-Length") or 0), 0
                while chunk := r.read(1 << 20):
                    out.write(chunk)
                    done += len(chunk)
                    if total:
                        sys.stdout.write(f"\r  {done * 100 // total}%  ({done >> 20} of {total >> 20} MB)")
                        sys.stdout.flush()
            part.rename(zpath)
            print()
        except Exception as e:
            part.unlink(missing_ok=True)
            raise SystemExit(
                f"\nCouldn't download it automatically ({e}).\n"
                f"Download it in your browser instead:\n"
                f"  1. Open {PAGE}\n"
                f"  2. Click the 'Binary format as the original MNIST dataset' download (gzip.zip, ~560 MB)\n"
                f"  3. Put gzip.zip in {root}\n"
                f"  4. Run this command again. It will unpack the file you downloaded.")
    with zipfile.ZipFile(zpath) as z:
        for name in z.namelist():
            base = name.split("/")[-1]
            if base in need:
                with z.open(name) as src, open(root / base, "wb") as dst:
                    shutil.copyfileobj(src, dst)
    zpath.unlink(missing_ok=True)
    print("EMNIST balanced split saved to", root)
    return root


if __name__ == "__main__":
    from ..config import DATA_DIR
    download(DATA_DIR / "datasets" / "emnist")
