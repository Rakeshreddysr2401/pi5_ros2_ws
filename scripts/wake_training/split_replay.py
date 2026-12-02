#!/usr/bin/env python3
"""Cut the re-recorded training playlist into clips + measure the speaker->room->mic channel.

    python split_replay.py REC.wav playlist.json sweep.npy

The Pi played /tmp/playlist.wav (2 s silence, 6 s log sweep, then every TRAINING clip with
1.5 s gaps) through the boAt Stone while the AIRHUG recorded (2026-12-01). The sweep is
found by cross-correlation (Bluetooth adds an unknown delay); its deconvolution gives the
channel impulse response -> data/channel_ir.npy (used to augment synthetic clips).
Clips -> real/replay_train_pos, real/replay_train_neg (0.3 s before .. 0.6 s after).
"""
import json
import os
import sys

import numpy as np
import soundfile as sf
from scipy.signal import fftconvolve

HERE = os.path.dirname(os.path.abspath(__file__))
SR = 16000


def main():
    rec, _ = sf.read(sys.argv[1], dtype="float32")
    rec = rec if rec.ndim == 1 else rec[:, 0]
    idx = json.load(open(sys.argv[2]))
    sweep = np.load(sys.argv[3]).astype(np.float32) / 32767
    # where does the sweep start in the recording?
    c = fftconvolve(rec[:20 * SR], sweep[::-1], mode="valid")
    s0 = int(np.argmax(np.abs(c)))
    offset = s0 - idx["sweep_start"]
    print(f"sweep found at {s0 / SR:.3f} s -> offset {offset / SR * 1000:.0f} ms")

    # channel IR: regularised spectral division over the sweep band
    seg = rec[s0:s0 + len(sweep) + SR]
    n = 1 << int(np.ceil(np.log2(len(seg) + len(sweep))))
    S, Y = np.fft.rfft(sweep, n), np.fft.rfft(seg, n)
    H = Y * np.conj(S) / (np.abs(S) ** 2 + 1e-3 * np.max(np.abs(S) ** 2))
    f = np.fft.rfftfreq(n, 1 / SR)
    H[(f < 60) | (f > 7900)] = 0
    ir = np.fft.irfft(H, n)
    pk = int(np.argmax(np.abs(ir[:SR])))
    ir = ir[max(0, pk - 32):pk + int(0.25 * SR)]
    ir /= np.abs(ir).max()
    np.save(f"{HERE}/data/channel_ir.npy", ir.astype(np.float32))
    mag = 20 * np.log10(np.abs(np.fft.rfft(ir, 4096)) + 1e-6)
    ff = np.fft.rfftfreq(4096, 1 / SR)
    bands = [(100, 250), (250, 500), (500, 1000), (1000, 2000), (2000, 4000), (4000, 7000)]
    ref = mag[(ff > 500) & (ff < 1000)].mean()
    print("channel response (dB vs 500-1000 Hz): " + "  ".join(
        f"{a}-{b}Hz {mag[(ff > a) & (ff < b)].mean() - ref:+.0f}" for a, b in bands))

    n_ok = 0
    for cl in idx["clips"]:
        a = cl["start"] + offset - int(0.3 * SR)
        b = cl["start"] + offset + cl["len"] + int(0.6 * SR)
        if a < 0 or b > len(rec):
            continue
        out = f"{HERE}/real/replay_{cl['set']}/{cl['file']}"
        os.makedirs(os.path.dirname(out), exist_ok=True)
        sf.write(out, rec[a:b], SR, subtype="PCM_16")
        n_ok += 1
    print(f"{n_ok}/{len(idx['clips'])} clips cut")


if __name__ == "__main__":
    main()
