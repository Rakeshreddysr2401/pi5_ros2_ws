#!/usr/bin/env python3
"""Feature windows made the way the ROBOT makes them: streamed, 1280 samples (80 ms) at a time.

Why (2026-11-30): openWakeWord trains on AudioFeatures.embed_clips (whole clip at once), but
live it runs Model.predict -> AudioFeatures._streaming_features (80 ms chunks, melspec over
each chunk + 480 samples of overlap). The two differ: mean |diff| 2.9 on a feature scale of
11.8 for the same audio, and v7 fired on a song streamed (0.50) but not batched (0.01).
Every model up to v7 was trained on batch features and tested/used on streamed ones.

    python featurize_stream.py synth  OUT_PREFIX CLIP_DIR [--rounds 1]   # augmented 2 s clips, last window each
    python featurize_stream.py files  OUT.npy  DIR_or_FILE [...]         # long audio, every window (+ .index.json)
    python featurize_stream.py owner                                     # owner TRAINING session -> owner_pos/neg

The stream always starts with LEAD_S of zeros (the AIRHUG gate outputs zeros between
sounds), and those warm-up frames are dropped, so no window sees the start-up state.
"""
import argparse
import glob
import json
import os
from multiprocessing import Pool

import numpy as np
import soundfile as sf

HERE = os.path.dirname(os.path.abspath(__file__))
CH = 1280
LEAD_S = 2.0
LEAD = int(LEAD_S * 16000)
_F = None


def feats():
    global _F
    if _F is None:
        from openwakeword.utils import AudioFeatures
        _F = AudioFeatures(inference_framework="onnx", device="cpu", ncpu=1)
    return _F


def stream(pcm):
    """int16 audio -> (T, 96): one embedding per 80 ms chunk, as live (lead-in frames dropped)."""
    F = feats()
    F.reset()
    x = np.concatenate([np.zeros(LEAD, np.int16), pcm.astype(np.int16)])
    x = x[:len(x) // CH * CH]
    out = []
    for i in range(0, len(x), CH):
        F(x[i:i + CH])
        out.append(F.feature_buffer[-1].copy())
    return np.asarray(out[LEAD // CH:], np.float32)


def all_windows(E):
    return np.stack([E[i:i + 16] for i in range(len(E) - 15)]) if len(E) >= 16 else np.zeros((0, 16, 96), np.float32)


def bg_paths():
    return [f for f in sorted(glob.glob(f"{HERE}/data/background/as_*.wav"))
            if not 850 <= int(os.path.basename(f)[3:8]) <= 999]          # 850-999 = held-out val


# ---------------------------------------------------------------- synthetic clips
_IR = None


def _channel(c, rng):
    """Speaker -> room -> AIRHUG: convolve with the measured IR, keep the level, sometimes gate."""
    x = c.astype(np.float32)
    y = np.convolve(x, _IR)[:len(x)]
    y *= np.sqrt((x ** 2).mean() + 1e-9) / np.sqrt((y ** 2).mean() + 1e-9) * rng.uniform(0.5, 1.5)
    y = np.clip(y, -32767, 32767).astype(np.int16)
    if rng.random() < 0.4:
        from gate import gate
        y = gate(y, rng)
    return y


def _synth_batch(batch):
    if _IR is not None:
        rng = np.random.default_rng(int(np.abs(batch[:, :100]).sum()) % (2 ** 32))
        batch = [_channel(c, rng) for c in batch]
    return np.stack([stream(c)[-16:] for c in batch])


def _init_ir(path):
    global _IR
    _IR = np.load(path) if path else None


def synth(out, clip_dir, rounds, ir=""):
    from openwakeword.data import augment_clips
    clips = sorted(glob.glob(os.path.join(clip_dir, "*.wav"))) * rounds
    gen = augment_clips(clips, total_length=32000, batch_size=64, background_clip_paths=bg_paths(),
                        RIR_paths=sorted(glob.glob(f"{HERE}/data/mit_rirs/*.wav")))
    res = []
    with Pool(10, initializer=_init_ir, initargs=(ir,)) as pool:
        for k, r in enumerate(pool.imap(_synth_batch, gen, chunksize=1)):
            res.append(r.astype(np.float16))
            if k % 50 == 0:
                print(f"  {out}: {len(res) * 64}/{len(clips)}", flush=True)
    X = np.concatenate(res)
    np.save(out, X)
    print(f"{clip_dir} -> {out} {X.shape}", flush=True)


# ---------------------------------------------------------------- long files
def _file(f):
    if isinstance(f, tuple):
        f, irp = f
        _init_ir(irp)
    try:
        x, sr = sf.read(f, dtype="int16")
    except Exception:
        return f, None
    if sr != 16000:
        return f, None
    x = x if x.ndim == 1 else x[:, 0]
    if _IR is not None:
        x = _channel(x, np.random.default_rng(len(x)))
    return f, all_windows(stream(x)).astype(np.float16)


def files(out, inputs, ir=""):
    fs = []
    for p in inputs:
        fs += sorted(glob.glob(os.path.join(p, "*.wav"))) if os.path.isdir(p) else [p]
    res, index, row = [], [], 0
    with Pool(10) as pool:
        for f, W in pool.imap(_file, [(f, ir) for f in fs] if ir else fs, chunksize=4):
            if W is None or not len(W):
                continue
            res.append(W)
            index.append({"file": os.path.basename(f), "rows": [row, row + len(W)]})
            row += len(W)
    X = np.concatenate(res)
    np.save(out, X)
    json.dump({"step": 1, "streamed": True, "pieces": index}, open(out.replace(".npy", ".index.json"), "w"))
    print(f"{len(fs)} files -> {out} {X.shape} ({X.nbytes / 1e9:.2f} GB)", flush=True)


# ---------------------------------------------------------------- owner training session
def _owner_pos(args):
    import onnxruntime as ort
    from featurize_owner import variants, segments
    f, seed = args
    import featurize_owner
    featurize_owner.rng = np.random.default_rng(seed)
    x, _ = sf.read(f, dtype="float32")
    x = x if x.ndim == 1 else x[:, 0]
    W0 = all_windows(stream((x * 32767).astype(np.int16)))
    s = ort.InferenceSession(os.environ.get("ALIGN_MODEL", f"{HERE}/models/v7.onnx"))
    sc = np.array([s.run(None, {"x": w[None]})[0][0, 0] for w in W0])
    if sc.max() >= 0.25:
        c, how = int(sc.argmax()), "v7"
    else:                                  # window index c ends at audio time (c + 16) * 0.08 s
        s0, s1 = segments(x)[0]
        end = s1 if s1 - s0 < 1.1 else s0 + 0.8
        c, how = int(np.ceil(end / 0.08)) - 16 + 1, "seg"
    pos, neg = [], []
    for v in variants(x):
        W = all_windows(stream(v))
        pos.append(W[max(0, c - 1):c + 4])
        if c - 7 > 0:
            neg.append(W[:c - 7])
    return f"{os.path.basename(f)}:{how}{c}", pos, neg


def _owner_neg(args):
    from featurize_owner import variants
    import featurize_owner
    f, seed = args
    featurize_owner.rng = np.random.default_rng(seed)
    x, _ = sf.read(f, dtype="float32")
    x = x if x.ndim == 1 else x[:, 0]
    return [all_windows(stream(v)) for v in variants(x)]


def owner(pos_dir="real/train_pos", neg_dir="real/train_neg", tag="owner"):
    pf = sorted(glob.glob(f"{HERE}/{pos_dir}/*.wav"))
    nf = sorted(glob.glob(f"{HERE}/{neg_dir}/*.wav"))
    pos, neg, how = [], [], []
    with Pool(10) as pool:
        for h, p, n in pool.imap(_owner_pos, [(f, i) for i, f in enumerate(pf)]):
            how.append(h)
            pos += p
            neg += n
        for n in pool.imap(_owner_neg, [(f, 1000 + i) for i, f in enumerate(nf)]):
            neg += n
    P, N = np.concatenate(pos).astype(np.float16), np.concatenate(neg).astype(np.float16)
    np.save(f"{HERE}/data/sfeat/{tag}_pos.npy", P)
    np.save(f"{HERE}/data/sfeat/{tag}_neg.npy", N)
    print(" ".join(how))
    print(f"{tag}_pos {P.shape} {tag}_neg {N.shape}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["synth", "files", "owner"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--rounds", type=int, default=1)
    ap.add_argument("--ir", default="", help="channel impulse response .npy (speaker->room->mic)")
    a = ap.parse_args()
    os.makedirs(f"{HERE}/data/sfeat", exist_ok=True)
    if a.mode == "synth":
        synth(a.args[0], a.args[1], a.rounds, a.ir)
    elif a.mode == "files":
        files(a.args[0], a.args[1:], a.ir)
    else:
        owner(*a.args)


if __name__ == "__main__":
    main()
