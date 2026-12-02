#!/usr/bin/env python3
"""The owner's TRAINING session (AIRHUG, 2026-11-30) -> feature windows for my_train.py.

    python featurize_owner.py            # -> data/feat/owner_pos.npy, owner_neg.npy

real/train_pos (40 x "Hey Kino ...") and real/train_neg (50 sound-alikes / other talk),
4 s each, 16 kHz. The test set (real/heykino_pos, heykino_neg) is a different session
and is never used here.

Positives: where the wake word ends is found with v6's peak (score >= 0.25), else from the
speech segments (gate zeros make them clean): a short first segment = the wake word; a long
one = wake word + command, the word taken as its first 0.8 s. Windows c-1..c+3 are
positives; windows ending >= 7 frames (0.56 s) before c hold only "Hey" -> negatives.
Negatives: every window of train_neg.
Each clip is used 8x: as recorded, quieter, louder (clipped), 3 background mixes
(AudioSet clips 0-849 only, held-out 850-999 untouched) at 0-20 dB SNR, one MIT room
reverb, and one noise-mix re-gated like the AIRHUG.
"""
import glob
import os

import numpy as np
import onnxruntime as ort
import soundfile as sf
from openwakeword.utils import AudioFeatures
from scipy.signal import fftconvolve

from gate import gate

HERE = os.path.dirname(os.path.abspath(__file__))
PAD = 16000
rng = np.random.default_rng(7)
BG = [f for f in sorted(glob.glob(f"{HERE}/data/background/as_*.wav"))
      if not 850 <= int(os.path.basename(f)[3:8]) <= 999]
RIRS = sorted(glob.glob(f"{HERE}/data/mit_rirs/*.wav"))


def load(f):
    x, sr = sf.read(f, dtype="float32")
    assert sr == 16000, f
    return x if x.ndim == 1 else x[:, 0]


def noise_like(n):
    b = load(BG[rng.integers(len(BG))])
    if len(b) < n:
        b = np.tile(b, n // len(b) + 1)
    s = rng.integers(0, len(b) - n + 1)
    return b[s:s + n]


def mix(x, snr_db):
    b = noise_like(len(x))
    px, pb = (x ** 2).mean() + 1e-9, (b ** 2).mean() + 1e-9
    return x + b * np.sqrt(px / pb / 10 ** (snr_db / 10))


def reverb(x):
    r = load(RIRS[rng.integers(len(RIRS))])
    y = fftconvolve(x, r)[:len(x)]
    return y * (np.abs(x).max() / (np.abs(y).max() + 1e-9))


def variants(x):
    out = [x, x * 0.35, np.clip(x * 2.5, -1, 1)]
    out += [mix(x, rng.uniform(0, 20)) for _ in range(3)]
    out.append(reverb(x))
    g = (np.clip(mix(x, rng.uniform(5, 20)), -1, 1) * 32767).astype(np.int16)
    out.append(gate(g, rng).astype(np.float32) / 32767)
    return [(np.clip(v, -1, 1) * 32767).astype(np.int16) for v in out]


def windows(F, clips):
    p = np.stack([np.pad(c, (PAD, PAD)) for c in clips])
    if len(p) == 1:
        p = np.concatenate([p, p])
    emb = F.embed_clips(p, batch_size=len(p))[:len(clips)]
    return [np.stack([e[i:i + 16] for i in range(e.shape[0] - 15)]) for e in emb]


def segments(x):
    f = 160
    n = len(x) // f
    e = np.abs(x[:n * f].reshape(n, f)).max(1) > 0.01
    out, i = [], 0
    while i < n:
        if e[i]:
            j = i
            while j < n and (e[j] or e[j:j + 12].any()):
                j += 1
            if j - i >= 15:                                  # ignore clicks < 150 ms
                out.append((i / 100, j / 100))
            i = j
        else:
            i += 1
    return out


def wake_end_window(W, sess, x):
    sc = np.array([sess.run(None, {"x": w[None].astype(np.float32)})[0][0, 0] for w in W])
    if sc.max() >= 0.25:              # 38.wav: first segment is "Hey" alone, v6 0.29 is right
        return int(sc.argmax()), "v6"
    s0, s1 = segments(x)[0]
    end = s1 if s1 - s0 < 1.1 else s0 + 0.8
    return int(round((end - 1.12) / 0.08)), "seg"


def main():
    F = AudioFeatures(inference_framework="onnx", device="gpu")
    sess = ort.InferenceSession(f"{HERE}/models/v6.onnx")
    pos, neg, how = [], [], []
    for f in sorted(glob.glob(f"{HERE}/real/train_pos/*.wav")):
        x = load(f)
        c, src = wake_end_window(windows(F, [(x * 32767).astype(np.int16)])[0], sess, x)
        how.append(f"{os.path.basename(f)}:{src}{c}")
        for W in windows(F, variants(x)):
            pos.append(W[max(0, c - 1):c + 4])
            if c - 7 > 0:
                neg.append(W[:c - 7])
    for f in sorted(glob.glob(f"{HERE}/real/train_neg/*.wav")):
        for W in windows(F, variants(load(f))):
            neg.append(W)
    P, N = np.concatenate(pos).astype(np.float16), np.concatenate(neg).astype(np.float16)
    np.save(f"{HERE}/data/feat/owner_pos.npy", P)
    np.save(f"{HERE}/data/feat/owner_neg.npy", N)
    print(" ".join(how))
    print(f"owner_pos {P.shape}  owner_neg {N.shape}")


if __name__ == "__main__":
    main()
