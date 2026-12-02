# Mac mini services -- what KINO runs there, and the one switch

**Updated 2026-11-29.** The Mac mini (`singireddys-mac-mini.local`, user `singireddy`) runs the
robot's heavy models. The Pi 5 and the Jetson only call it over the LAN, by mDNS name (never a
pinned IP: DHCP has moved the Mac several times).

## What runs on the Mac

| Job | Service | Port | launchd label | Used by |
|---|---|---|---|---|
| Brain: thinking + looking at photos (Gemma 4 12B, LLM + VLM) | patched llama.cpp `llama-server` | 8080 | `com.kino.llama-server` | Pi brain (every turn, `look`, survey, find checks) |
| Speech to text, English (Apple's on-device recogniser) | `kino-stt.app` | 8091 | `com.kino.stt` | Pi `stt_node` (`stt_provider: apple`) |
| Frame memory: image/text embeddings (EmbeddingGemma 2, CPU) | `llama-server` (b11753) | 8093 | `com.kino.kmem-eg2` | `kino_memory` only (localhost) |
| Frame memory: store + search ("where did I see X?") | `kino_memory.py` | 8094 | `com.kino.kmem-memory` | Jetson `frame_uploader`, `kino_find` |
| Find chain: OWLv2 boxes + Gemma yes/no | `kino_find.py` | 8095 | `com.kino.kmem-find` | Pi brain (`last_seen`, "go near X") |

The Mac does **not** do text-to-speech (Sarvam cloud, Piper on the Pi as fallback) or the wake word
(on the Pi).

## The one switch: `e12b5`

Owner, 2026-11-29: "tie everything to e12b5". In a Terminal on the Mac:

```
e12b5           # start everything (asks the Mac password once per boot: GPU memory limit)
e12b5 status    # LLM slots/context/RAM, speech, frame memory
e12b5 stop      # stop the LLM + frame memory (kino-stt stays: tiny, and STT falls back without it)
e12b5 log       # follow the LLM log
```

- Start order: kino-stt -> the LLM (waits for `/health`) -> frame memory (`kmem start`, never
  blocks the LLM). Measured 2026-11-29: up in 4-6 s with the model files in the page cache.
- **Nothing starts at login** except kino-stt (its LaunchAgent is in `~/Library/LaunchAgents`).
  FileVault is on, so after a power-on someone types the Mac password anyway; then run `e12b5`.
- While running, **launchd restarts any piece that crashes** (`KeepAlive`, at most one restart per
  10 s). Tested 2026-11-29: kino_memory killed -> back in ~2 s.
- `kmem` still works on its own (`kmem start|stop|status|log|install|uninstall`) -- e12b5 calls it.
- Over ssh `~/.local/bin` is not on PATH: `zsh -lc "~/.local/bin/e12b5 status"`.

## Where the files are

| On the Mac | Source in this repo |
|---|---|
| `~/.local/bin/e12b5` (a **copy**, since 2026-11-29) | `scripts/mac_mini/e12b5` |
| `~/.local/bin/kmem` (a copy) | `scripts/mac_mini/kmem` |
| `~/llama.cpp-kino/com.kino.llama-server.plist` (written by e12b5 at every start) | -- |
| `~/kino-memory/launchd/com.kino.kmem-*.plist` (written by `kmem install`) | -- |
| `~/kino-memory/kino_memory.py`, `kino_find.py` | `scripts/mac_mini/` |
| `~/kino-stt/` (kino-stt.app + ensure.sh) | `scripts/mac_mini/stt_server/` (build with its `install.sh`) |
| Logs: `~/Library/Logs/llama-server.log`, `kmem-eg2.log`, `kmem.log`, `kfind.log`; `/tmp/kino-stt.log` | -- |

Deploy a change: edit here, then `scp scripts/mac_mini/{e12b5,kmem} singireddy@<mac>:.local/bin/`
(and `kino_memory.py` / `kino_find.py` to `~/kino-memory/`), then `e12b5` (it restarts the LLM)
or `kmem stop; kmem`. Until 2026-11-29 `e12b5` was a symlink into an old Mac clone of this repo
(`~/PycharmProjects/pi5_ros2_ws`, branch dev-1.6.11-review) -- that clone is stale; do not use it.

## When the Mac is off, and when it comes back

| Piece | Mac off | Mac back |
|---|---|---|
| Brain (agent_node) | every turn answers in ~3 s: "My brain server is offline right now..." | `services/llm_watch.py` checks `/health` every 5 s; on the way back (or when llama.cpp restarted -- its `prompt_tokens_total` counter went down) it warms the prompt cache at once. See "Speed after the Mac comes back" below |
| STT (Apple) | first failure -> the Mac is skipped, every utterance goes straight to local Parakeet (no 5 s wait each) | a background `/health` check every 3 s ends the skip (at most 60 s without it) |
| Frame memory / find | finds say the Mac did not answer; the Jetson keeps frames and uploads them later | used again on the next call (no state on the Pi) |

## Speed after the Mac comes back (measured 2026-11-29)

A Mac restart empties llama.cpp's prompt cache. Each agent's prompt is 2.8-4.5k tokens and this
Mac reads ~115 tok/s (close to an M4 base GPU's limit for a 12B model), so a COLD read is 25-40 s.
What the brain does about it (agent_node, `_warm_all` / `_warm_cache`):

1. **Warm at once** when the Mac is back (llm_watch), not after the first slow turn.
2. **A warm gives way**: it sends through its own abortable client
   (`services/abortable_http.py`) and hangs up the moment a turn is pending or starts
   (`_turn_seq`); llama.cpp cancels it ("stop: cancel task") and keeps what it read.
3. **Only the entry agent warms during a conversation**; local_agent / navigate warm after
   20 s of quiet (`WARM_OTHERS_IDLE_S`).
4. **`-b 512`** on the server (e12b5): llama.cpp switches slots / honours a cancel only between
   `-b`-token steps; the default 2048 is ~16 s here.

| Test (Mac `e12b5 stop` + `e12b5`, questions asked right away) | Before | After |
|---|---|---|
| 1st question | 32.6 s, 74 s | 18-21 s (one cold read of chat's prompt) |
| 2nd-4th questions | 36-46 s (+ 140 s behind a room-noise turn) | 4.2-4.5 s |
| small question right after a warm hung up (`scripts/voice_lab/abort_bench.py`, 4 runs) | -b 2048: 13.8-33.2 s | -b 512: 5.1-9.3 s |
| full cold read, 3.5k tokens | -b 2048: 115-118 tok/s | -b 512: 112-113 tok/s (-3 %, kept) |

Left: a question asked while a quiet-time cold warm runs still waits ~5 s (one 512-token step).
Faster cold reads need smaller prompts or a faster Mac -- not started.

## Bugs fixed on the way (2026-11-29)

- `e12b5 stop` matched every `llama-server -m`, so it also killed kmem's EmbeddingGemma and then
  waited for it forever (hung e12b5). It now matches only the server on `--port 8080`.
- kmem ran as plain background jobs: a crash stayed down, and after a power-on nobody started it
  ("Connection refused" on every find, 2026-11-28 21:52-22:07). Now launchd-owned and part of e12b5.

Related: [MAC_MINI_TASKS.md](MAC_MINI_TASKS.md) (history), [LLAMA_CACHE_ISSUE.md](LLAMA_CACHE_ISSUE.md)
(why the patched llama.cpp and 5 slots), [../voice/MAC_STT.md](../voice/MAC_STT.md),
[../plans/FRAME_MEMORY.md](../plans/FRAME_MEMORY.md), OPERATIONS.md "Mac Mini LLM server".
