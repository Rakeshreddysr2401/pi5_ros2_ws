# Build one long playlist wav: 2 s silence, log sine sweep (for the channel response), then every training clip
# with 1.5 s gaps. Writes the playlist + a JSON of where each clip starts.
import glob, json, os, wave
import numpy as np
SR = 16000
R = os.path.expanduser("~/voice_lab/recordings")
def rd(f):
    w = wave.open(f); x = np.frombuffer(w.readframes(w.getnframes()), np.int16)
    return x[::2] if w.getnchannels() == 2 else x
T = 6.0; t = np.arange(int(T * SR)) / SR; f1, f2 = 60.0, 7900.0
K = T / np.log(f2 / f1)
sweep = (0.5 * np.sin(2 * np.pi * f1 * K * (np.exp(t / K) - 1)) * 32767).astype(np.int16)
parts = [np.zeros(2 * SR, np.int16), sweep, np.zeros(2 * SR, np.int16)]
pos = sum(len(p) for p in parts); index = {"sweep_start": 2 * SR, "sweep_len": len(sweep), "clips": []}
gap = np.zeros(int(1.5 * SR), np.int16)
for d in ["train_pos", "train_neg"]:
    for f in sorted(glob.glob(f"{R}/{d}/*.wav")):
        x = rd(f); index["clips"].append({"set": d, "file": os.path.basename(f), "start": pos, "len": len(x)})
        parts += [x, gap]; pos += len(x) + len(gap)
y = np.concatenate(parts + [np.zeros(2 * SR, np.int16)])
o = wave.open("/tmp/playlist.wav", "wb"); o.setnchannels(1); o.setsampwidth(2); o.setframerate(SR); o.writeframes(y.tobytes()); o.close()
np.save("/tmp/sweep.npy", sweep)
json.dump(index, open("/tmp/playlist.json", "w"))
print(f"playlist {len(y)/SR/60:.1f} min, {len(index['clips'])} clips")
