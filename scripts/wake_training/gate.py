#!/usr/bin/env python3
"""Apply an AIRHUG-21-style noise gate to clips: quiet stretches become exact zeros.

Why: the robot's mic (AIRHUG 21) gates its output -- between words the samples are
exactly 0 (measured 2026-11-29: 34-69 % zeros in a sentence). Synthetic "Hey Kino"
clips are padded with zeros too, but general negatives (AudioSet) never are, so v4
learned "speech in digital silence = wake word" and fired on the owner's every
sentence. Gated negatives remove that shortcut.

    python gate.py SRC_DIR DST_DIR [--n 1500]
"""
import argparse
import glob
import os

import numpy as np
import soundfile as sf


def gate(x, rng):
    f = 160                                            # 10 ms frames
    n = len(x) // f
    rms = np.sqrt((x[:n * f].reshape(n, f).astype(np.float32) ** 2).mean(1))
    thr = np.percentile(rms, rng.uniform(25, 70))       # gate level varies per clip
    open_ = rms > thr
    hang = int(rng.integers(3, 12))                     # 30-120 ms hangover, like a real gate
    for i in np.flatnonzero(open_):
        open_[i:i + hang] = True
    y = x.copy()
    y[:n * f].reshape(n, f)[~open_] = 0
    y[n * f:] = 0
    return y


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--n", type=int, default=1500)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    rng = np.random.default_rng(a.seed)
    os.makedirs(a.dst, exist_ok=True)
    files = sorted(glob.glob(os.path.join(a.src, "*.wav")))
    for f in rng.choice(files, min(a.n, len(files)), replace=False):
        x, sr = sf.read(f, dtype="int16")
        sf.write(os.path.join(a.dst, "g_" + os.path.basename(f)), gate(x, rng), sr, subtype="PCM_16")
    print(f"gated {min(a.n, len(files))} clips -> {a.dst}")


if __name__ == "__main__":
    main()
