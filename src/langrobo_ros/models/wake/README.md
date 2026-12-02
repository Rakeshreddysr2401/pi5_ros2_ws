# Wake Word Models (`models/wake/`)

Unlike the large TTS/STT models (Kokoro, Whisper) which are gigabytes and downloaded at runtime, **wake-word models in this directory ARE tracked in git** (see `.gitignore` lines 38-40).

## Available Models

| File | Size | Wake Word / Script | Description |
|---|---|---|---|
| `hey_kino_v10.onnx` | ~930 KB | "Hey Kino" | **Active since 2026-12-01 12:15** (+ wake_vad_threshold 0.5). |
| `hey_kino_v9.onnx` | ~930 KB | "Hey Kino" | Previous. Own model: streamed features, owner's AIRHUG recordings, Stone speaker channel. Results + retrain: `docs/voice/WAKE_WORD_HEY_KINO.md`. Needs openwakeword 0.6.0 (same embedding model as training). |
| `hey_kino_v8.onnx` | ~415 KB | "Hey Kino" | Previous (2026-12-01 morning); weaker through the speaker. |
| `kino.onnx` | ~414 KB | "Hey Kino" / "Kino" | Old, rejected 2026-11-29 (10/17 caught). Trained for "Hey Kino" (Knowledge Is Never Out) with Indian English, Telugu, US, and UK voices + conversational negative suppression. |
| `rakhi.onnx` | ~414 KB | "Rakhi" / "రాఖీ" / "Hey Rakhi" | Trained with native Telugu (`Geeta te_IN`), Indian English, and Telugu household negatives ("రాకీ", "చెప్పు", "ఆగు", etc.). |
| `*_verifier.pkl` | ~50 KB | Personal verifier | *(Optional)* Personal voice verifier trained on the owner's voice clips. |

## How the Robot Uses Them

- `pi5_voice_pkg/wake/openwakeword_detector.py` loads `wake_model_path` (`hey_kino_v10.onnx`).
- When `wake_verifier_path` is provided, it attaches the verifier (keyed by the file stem `rakhi` or `kino`).
- Enabled via `src/pi5_voice_pkg/config/voice_params.yaml`:
  ```yaml
  pi5_stt_node:
    ros__parameters:
      wake_detector: openwakeword
      wake_model_path: /home/rakhi24/ros2_ws/src/langrobo_ros/models/wake/hey_kino_v10.onnx
      wake_threshold: 0.7
      wake_vad_threshold: 0.5
      wake_verifier_path: ""   # or path to rakhi_verifier.pkl
      require_wake: true
  ```

See `docs/voice/WAKE_WORD_INTEGRATION.md` in the project root for the end-to-end recipe.
