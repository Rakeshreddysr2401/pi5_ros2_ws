#!/usr/bin/env python3
"""Score a wake-word model on the OWNER's real audio (never used for training).

    python eval.py models/hey_kino.onnx [--threshold 0.5]

Sets (AIRHUG 21 on the robot, 2026-11-29):
  real/heykino_pos   41 "Hey Kino" said many ways      -> want all to fire
  real/heykino_neg   29 sound-alikes ("Hey Kinnu"...)  -> want none
  real/room/*.wav    long room recordings              -> false wakes per hour
  real/song/*.wav    music through the boAt Stone      -> false wakes per hour

Streams every file in 80 ms chunks exactly like the robot (openWakeWord.predict),
peak score per clip; for long files counts activations with a 2 s refractory gap.
Prints a threshold sweep so the operating point is chosen on data, not guessed.
"""
import argparse
import glob
import os
import wave

import numpy as np
from openwakeword.model import Model

CHUNK = 1280
HERE = os.path.dirname(os.path.abspath(__file__))


def load(path):
    with wave.open(path) as w:
        assert w.getframerate() == 16000 and w.getnchannels() == 1, path
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)


def scores(model, pcm):
    model.reset()
    pad = np.zeros(16000, np.int16)                    # 1 s of lead-in, like a live stream
    x = np.concatenate([pad, pcm, pad])
    out = []
    for i in range(0, len(x) - CHUNK + 1, CHUNK):
        out.append(list(model.predict(x[i:i + CHUNK]).values())[0])
    return np.array(out)


def activations(s, thr, refractory=25):                # 25 chunks = 2 s
    n, last = 0, -10**9
    for i, v in enumerate(s):
        if v >= thr and i - last > refractory:
            n, last = n + 1, i
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("model")
    ap.add_argument("--threshold", type=float, default=0.5)
    a = ap.parse_args()
    m = Model(wakeword_models=[a.model], inference_framework="onnx")

    pos = {os.path.basename(f): scores(m, load(f)).max() for f in sorted(glob.glob(f"{HERE}/real/heykino_pos/*.wav"))}
    neg = {os.path.basename(f): scores(m, load(f)).max() for f in sorted(glob.glob(f"{HERE}/real/heykino_neg/*.wav"))}
    # Same clips played through the robot's speaker (boAt Stone) and re-recorded by the AIRHUG
    # (Pi ~/voice_lab/replay, 2026-12-01): the speaker + room channel the plain clips lack.
    rpos = {os.path.basename(f): scores(m, load(f)).max() for f in sorted(glob.glob(f"{HERE}/real/replay_pos/*.wav"))}
    rneg = {os.path.basename(f): scores(m, load(f)).max() for f in sorted(glob.glob(f"{HERE}/real/replay_neg/*.wav"))}
    long_sets = {}
    for name in ("room", "song"):
        files = sorted(glob.glob(f"{HERE}/real/{name}/*.wav"))
        if files:
            long_sets[name] = [(scores(m, load(f)), len(load(f)) / 16000) for f in files]

    print(f"model {os.path.basename(a.model)}")
    print("thr   | Hey Kino caught | sound-alike fires | replay caught | replay s-a | " + " | ".join(f"{k} wakes/h" for k in long_sets))
    for thr in (0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9):
        p = sum(v >= thr for v in pos.values())
        n = sum(v >= thr for v in neg.values())
        cols = []
        for k, lst in long_sets.items():
            acts = sum(activations(s, thr) for s, _ in lst)
            hours = sum(d for _, d in lst) / 3600
            cols.append(f"{acts / hours:6.1f} ({acts} in {hours * 60:.0f} min)")
        mark = " <-" if abs(thr - a.threshold) < 1e-6 else ""
        rp = sum(v >= thr for v in rpos.values())
        rn = sum(v >= thr for v in rneg.values())
        print(f"{thr:.1f}   | {p:2d}/{len(pos)} ({100 * p / max(1, len(pos)):3.0f} %)   | "
              f"{n:2d}/{len(neg)}             | {rp:2d}/{len(rpos)} ({100 * rp / max(1, len(rpos)):3.0f} %) | "
              f"{rn:2d}/{len(rneg)}      | " + " | ".join(cols) + mark)
    thr = a.threshold
    print(f"\nmissed at {thr}: " + ", ".join(f"{k} {v:.2f}" for k, v in pos.items() if v < thr))
    print(f"false at {thr}:  " + ", ".join(f"{k} {v:.2f}" for k, v in neg.items() if v >= thr))


if __name__ == "__main__":
    main()
