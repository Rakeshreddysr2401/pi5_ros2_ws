#!/usr/bin/env python3
"""General "not the wake word" audio -> openWakeWord feature windows, with OUR pipeline.

Why: the downloaded ACAV100M / validation features were made with a different
feature-extractor version. v3 (2026-11-29) never fired on them (0 %) but fired on
25/30 plain AudioSet clips run through our pipeline: it had learned "their
features vs ours", not "Hey Kino vs everything else". Negatives must come from the
same pipeline as the positives -- and as the robot.

    python featurize_general.py OUT.npy file_or_dir [...] [--step 1] [--max_s 10]

Each file is cut into max_s-second pieces (the last one zero-padded), embedded with
AudioFeatures.embed_clips (as compute_features_from_generator does for positives),
and every 16-frame window (step frames apart) is saved, float16, shape (N, 16, 96).
Also writes OUT.index.json: per piece, which window rows belong to it (for FP/hour).
"""
import argparse
import glob
import json
import os

import numpy as np
import soundfile as sf
from openwakeword.utils import AudioFeatures


def pieces(files, max_s):
    n = int(max_s * 16000)
    for f in files:
        try:
            x, sr = sf.read(f, dtype="int16")
        except Exception:
            continue
        if sr != 16000:
            continue
        if x.ndim > 1:
            x = x[:, 0]
        for i in range(0, len(x), n):
            p = x[i:i + n]
            if len(p) < 16000:          # under 1 s: too short for a 16-frame window
                continue
            yield f, np.pad(p, (0, n - len(p)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("inputs", nargs="+")
    ap.add_argument("--step", type=int, default=1)
    ap.add_argument("--max_s", type=float, default=10.0)
    ap.add_argument("--batch", type=int, default=16)
    a = ap.parse_args()
    files = []
    for p in a.inputs:
        files += sorted(glob.glob(os.path.join(p, "*.wav"))) if os.path.isdir(p) else [p]
    F = AudioFeatures(inference_framework="onnx", device="gpu")
    out, index, row = [], [], 0
    batch, names = [], []

    def flush():
        nonlocal row
        if not batch:
            return
        clips = np.stack(batch if len(batch) > 1 else batch * 2)         # embed_clips breaks on B=1
        emb = F.embed_clips(clips, batch_size=len(clips))[:len(batch)]   # (B, T, 96)
        for name, e in zip(names, emb):
            w = np.stack([e[i:i + 16] for i in range(0, e.shape[0] - 15, a.step)]).astype(np.float16)
            out.append(w)
            index.append({"file": os.path.basename(name), "rows": [row, row + len(w)]})
            row += len(w)
        batch.clear()
        names.clear()

    for f, p in pieces(files, a.max_s):
        batch.append(p)
        names.append(f)
        if len(batch) == a.batch:
            flush()
    flush()
    X = np.concatenate(out)
    np.save(a.out, X)
    json.dump({"step": a.step, "max_s": a.max_s, "pieces": index}, open(a.out.replace(".npy", ".index.json"), "w"))
    print(f"{len(files)} files -> {len(index)} pieces -> {X.shape} windows ({X.nbytes / 1e9:.2f} GB)")


if __name__ == "__main__":
    main()
