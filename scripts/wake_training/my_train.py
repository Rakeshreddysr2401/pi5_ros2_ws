#!/usr/bin/env python3
"""Train the "Hey Kino" wake-word head on openWakeWord features. Our own loop.

Why not openWakeWord's train.py: with torch 2.4 it produced a model that scores its
own training positives ~0 (v1 + v2, 2026-11-29: recall 3 %), although a plain
logistic regression separates the same features at 94 % -- the data is fine, the
loop is not. This file is the same network (openWakeWord "dnn": Flatten -> Linear ->
LayerNorm -> ReLU -> n x [Linear -> LayerNorm -> ReLU] -> Linear -> Sigmoid, input
(1, 16, 96) embeddings), so the robot's detector loads the ONNX unchanged.

    python my_train.py --name v3 [--layer 64 --blocks 1 --steps 20000]

Selection uses ONLY synthetic test clips + the 10.7 h validation stream (false
wakes/hour). The owner's recordings (real/) are never seen: eval.py scores them after.
"""
import argparse
import json
import os
import time

import numpy as np
import torch
import torch.nn as nn

HERE = os.path.dirname(os.path.abspath(__file__))
F = os.path.join(HERE, "models", "hey_kino")
DEV = torch.device("cuda" if torch.cuda.is_available() else "cpu")


class Net(nn.Module):
    def __init__(self, layer=64, blocks=1):
        super().__init__()
        self.flatten = nn.Flatten()
        self.layer1 = nn.Linear(16 * 96, layer)
        self.layernorm1 = nn.LayerNorm(layer)
        self.relu1 = nn.ReLU()
        self.blocks = nn.ModuleList(nn.Sequential(nn.Linear(layer, layer), nn.LayerNorm(layer), nn.ReLU())
                                    for _ in range(blocks))
        self.last_layer = nn.Linear(layer, 1)
        self.last_act = nn.Sigmoid()

    def forward(self, x):
        x = self.relu1(self.layernorm1(self.layer1(self.flatten(x))))
        for b in self.blocks:
            x = b(x)
        return self.last_act(self.last_layer(x))


def stream_windows(frames):
    """(T, 96) feature stream -> (T-15, 16, 96) sliding windows (step 1 = 80 ms), a view."""
    T = frames.shape[0] - 15
    s0, s1 = frames.strides
    return np.lib.stride_tricks.as_strided(frames, shape=(T, 16, 96), strides=(s0, s0, s1), writeable=False)


@torch.no_grad()
def scores(model, X, bs=8192):
    out = []
    for i in range(0, len(X), bs):
        out.append(model(torch.from_numpy(np.ascontiguousarray(X[i:i + bs], dtype=np.float32)).to(DEV)).cpu().numpy().ravel())
    return np.concatenate(out) if out else np.zeros(0)


def activations(s, thr, refractory=25):
    above = np.flatnonzero(s >= thr)
    n, last = 0, -10**9
    for i in above:
        if i - last > refractory:
            n, last = n + 1, i
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    ap.add_argument("--layer", type=int, default=64)
    ap.add_argument("--blocks", type=int, default=1)
    ap.add_argument("--steps", type=int, default=20000)
    ap.add_argument("--lr", type=float, default=1e-3)
    ap.add_argument("--acav_weight", type=float, default=0.0,
                    help="loss weight of the downloaded ACAV features (0 = unused: different extractor)")
    ap.add_argument("--general", default="data/feat/general_train.npy",
                    help="comma list of OUR-pipeline general negative windows (featurize_general.py)")
    ap.add_argument("--gen_weight", type=float, default=3.0)
    ap.add_argument("--extra", default="", help="small hard-negative set (e.g. the owner's own speech), own batch slot")
    ap.add_argument("--n_extra", type=int, default=256)
    ap.add_argument("--extra_weight", type=float, default=3.0)
    ap.add_argument("--pos_extra", default="", help="more synthetic positives (comma list) appended to P")
    ap.add_argument("--neg_extra", default="", help="more synthetic adversarial negatives appended to N")
    ap.add_argument("--extra_pos", default="", help="owner's real wake-word windows (comma list), own batch slot")
    ap.add_argument("--n_extra_pos", type=int, default=256)
    ap.add_argument("--extra_pos_weight", type=float, default=3.0)
    ap.add_argument("--gval", default="data/feat/general_val.npy", help="held-out OUR-pipeline audio for false wakes/h")
    ap.add_argument("--max_fph", type=float, default=0.5, help="false wakes/hour allowed when selecting")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--synth_dir", default="models/hey_kino",
                    help="where positive/negative_features_{train,test}.npy are (data/sfeat = streamed, as live)")
    ap.add_argument("--acav_blocks", type=int, default=300, help="x 4096 windows of general audio in RAM")
    a = ap.parse_args()
    torch.manual_seed(a.seed)
    rng = np.random.default_rng(a.seed)

    F = os.path.join(HERE, a.synth_dir)
    P = np.load(f"{F}/positive_features_train.npy").astype(np.float32)
    N = np.load(f"{F}/negative_features_train.npy").astype(np.float32)
    Pte = np.load(f"{F}/positive_features_test.npy").astype(np.float32)
    Nte = np.load(f"{F}/negative_features_test.npy").astype(np.float32)
    if a.pos_extra:
        P = np.concatenate([P] + [np.load(f"{HERE}/{e}").astype(np.float32) for e in a.pos_extra.split(",")])
    if a.neg_extra:
        N = np.concatenate([N] + [np.load(f"{HERE}/{e}").astype(np.float32) for e in a.neg_extra.split(",")])
    if a.acav_weight > 0:
        A_all = np.load(f"{HERE}/data/openwakeword_features_ACAV100M_2000_hrs_16bit.npy", mmap_mode="r")
        # Random reads from the 17 GB memmap made a step ~0.2 s; contiguous blocks in RAM.
        blocks = np.sort(rng.choice(len(A_all) // 4096, a.acav_blocks, replace=False))
        A = np.concatenate([np.asarray(A_all[b * 4096:(b + 1) * 4096]) for b in blocks])
    else:
        A = np.zeros((1, 16, 96), np.float16)
    G = np.concatenate([np.load(f"{HERE}/{g}", mmap_mode="r") for g in a.general.split(",")])
    X = (np.concatenate([np.load(f"{HERE}/{e}") for e in a.extra.split(",")]).astype(np.float32)
         if a.extra else np.zeros((1, 16, 96), np.float32))
    XP = (np.concatenate([np.load(f"{HERE}/{e}") for e in a.extra_pos.split(",")]).astype(np.float32)
          if a.extra_pos else np.zeros((1, 16, 96), np.float32))
    nXP = a.n_extra_pos if a.extra_pos else 0
    nX = a.n_extra if a.extra else 0
    Gv = np.load(f"{HERE}/{a.gval}")
    gidx = json.load(open(f"{HERE}/{a.gval}".replace(".npy", ".index.json")))
    val_hours = len(Gv) * 0.08 * gidx["step"] / 3600
    print(f"pos {len(P)} adv {len(N)} general {len(G)} acav {len(A) if a.acav_weight else 0} | "
          f"held-out general {val_hours:.2f} h", flush=True)

    def fph(scores_v, thr):
        n = 0
        for pc in gidx["pieces"]:
            r0, r1 = pc["rows"]
            n += activations(scores_v[r0:r1], thr, refractory=max(1, 25 // gidx["step"]))
        return n / val_hours

    model = Net(a.layer, a.blocks).to(DEV)
    opt = torch.optim.AdamW(model.parameters(), lr=a.lr, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=a.lr, total_steps=a.steps, pct_start=0.1)
    bce = nn.BCELoss(reduction="none")
    nP, nN, nG = 512, 512, 2048
    nA = 1024 if a.acav_weight > 0 else 0
    best, log = None, []
    t0 = time.time()
    for step in range(1, a.steps + 1):
        ip, inn = rng.integers(0, len(P), nP), rng.integers(0, len(N), nN)
        ia, ig, ix = rng.integers(0, len(A), nA), rng.integers(0, len(G), nG), rng.integers(0, len(X), nX)
        ixp = rng.integers(0, len(XP), nXP)
        xb = np.concatenate([P[ip], XP[ixp], N[inn], G[ig].astype(np.float32), A[ia].astype(np.float32), X[ix]])
        yb = np.r_[np.ones(nP + nXP), np.zeros(nN + nG + nA + nX)].astype(np.float32)
        wb = np.r_[np.ones(nP), np.full(nXP, a.extra_pos_weight), np.ones(nN), np.full(nG, a.gen_weight), np.full(nA, a.acav_weight),
                   np.full(nX, a.extra_weight)].astype(np.float32)
        x = torch.from_numpy(xb).to(DEV)
        x = x + 0.05 * x.std() * torch.randn_like(x)               # feature-space jitter
        y, w = torch.from_numpy(yb).to(DEV), torch.from_numpy(wb).to(DEV)
        loss = (bce(model(x).squeeze(1), y) * w).sum() / w.sum()
        opt.zero_grad()
        loss.backward()
        opt.step()
        sched.step()

        if step % 1000 == 0 or step == a.steps:
            model.eval()
            sp, sn, sv = scores(model, Pte), scores(model, Nte), scores(model, Gv)
            row = {"step": step, "loss": round(float(loss), 4)}
            for thr in (0.3, 0.5, 0.7, 0.9):
                row[f"rec@{thr}"] = round(float((sp >= thr).mean()), 3)
                row[f"adv@{thr}"] = round(float((sn >= thr).mean()), 3)
                row[f"fph@{thr}"] = round(fph(sv, thr), 2)
            # operating point: lowest threshold whose stream false wakes/h <= max_fph
            ok = [t for t in np.arange(0.05, 1.0, 0.05) if fph(sv, t) <= a.max_fph]
            thr = float(ok[0]) if ok else 0.99
            rec = float((sp >= thr).mean())
            row["op_thr"], row["op_recall"] = round(thr, 2), round(rec, 3)
            log.append(row)
            print(json.dumps(row), f"{time.time() - t0:.0f}s", flush=True)
            if best is None or rec > best[0]:
                best = (rec, step, thr, {k: v.detach().cpu().clone() for k, v in model.state_dict().items()})
            model.train()

    # also keep the final (fully annealed) weights: the synthetic-recall pick is a weak
    # proxy for the owner's voice (v8 picked step 1000)
    model.eval().cpu()
    torch.onnx.export(model, torch.zeros(1, 16, 96), os.path.join(HERE, "models", f"{a.name}_last.onnx"),
                      input_names=["x"], output_names=["score"], opset_version=13)
    model.to(DEV)
    rec, step, thr, state = best
    model.load_state_dict(state)
    model.eval().cpu()
    out = os.path.join(HERE, "models", f"{a.name}.onnx")
    torch.onnx.export(model, torch.zeros(1, 16, 96), out, input_names=["x"], output_names=["score"], opset_version=13)
    json.dump({"args": vars(a), "best_step": step, "op_threshold": thr, "op_recall_synthetic": rec, "log": log},
              open(out.replace(".onnx", ".json"), "w"), indent=1)
    print(f"saved {out}: best step {step}, threshold {thr:.2f} -> synthetic recall {rec:.3f} at <= {a.max_fph} false wakes/h")


if __name__ == "__main__":
    main()
