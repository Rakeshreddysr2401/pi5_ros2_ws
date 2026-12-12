# "Hey Kino" wake word (own model, 2026-11-29 .. 12-01)

The robot sleeps until it hears **"Hey Kino"**, says "Yes boss", and listens for the
command and up to 2 follow-ups (`max_follow_ups`). A sentence that contains "Kino"
restarts the count. Owner priority (2026-12-01): *"when we call hey kino it needs to
trigger, that is important; sometimes triggering for other voices is OK."*

| What | Where |
|---|---|
| Live model | `src/langrobo_ros/models/wake/hey_kino_v10.onnx` (openWakeWord head, input (1,16,96)) |
| Settings | `src/pi5_voice_pkg/config/voice_params.yaml`: `wake_detector: openwakeword`, `wake_threshold: 0.7`, `wake_vad_threshold: 0.5` |
| Detector | `pi5_voice_pkg/wake/openwakeword_detector.py` |
| Training code | `scripts/wake_training/` (ran on the laptop, `~/kino_wake`, conda env `wake`) |
| Every wake + its audio | `~/ros2_ws/logs/wake/wake-DATE.jsonl` (`decision: wake-fire`, `score`) and `logs/wake/clips/*-wake-fire.wav` |

Undo: set `wake_detector: transcript_alias` and restart voice (`systemctl --user restart langrobo-voice`).

## Results (owner's own test recordings, never used for training)

Test set: 41 x "Hey Kino" and 29 sound-alikes ("Hey Keno", "Hey Gino", "Casino", "Hey
Siri"...), recorded 2026-11-29 on the AIRHUG; the same 70 played through the boAt Stone and
re-recorded ("replay"); 40 min of room noise; a 2 min song.

| Model | Caught | Caught via speaker | Sound-alikes that wake it | Room wakes/h | Song wakes/h |
|---|---|---|---|---|---|
| Name-in-text gate (before) | 29/41 | - | 3/29 | - | - |
| v6 (batch features) | 35/41 @0.9 | - | 13/29 | 10.4 | 160 |
| v8 (streamed features + owner clips) @0.7 | 41/41 | 30/41 | 8/29 | 3.0 | 160 |
| v9 (+ speaker channel) @0.7 | 41/41 | 37/41 (Pi: 35/41) | 13/29 | 3.0 | 120 |
| v9 + VAD 0.5 | 41/41 | 34/41 | 12/29 | 0 (today's room: 6/h) | 40 |
| **v10 (+ today's room + live false wakes) + VAD 0.5 @0.7** | **41/41** | **37/41** (Pi: 35/41) | **10/29** | **0 (today's room: 0)** | 120 |

Sound-alikes: "Hey Keno", "Hey Gino", "Hey Kina" are acoustically almost "Hey Kino"; a
second check (Apple STT with the Kino language model on the wake audio) could filter them
but would also drop some real calls, so it is off (owner priority = never miss).

## Lessons (each one cost a model)

1. **Train on the features the robot computes.** openWakeWord trains on
   `AudioFeatures.embed_clips` (whole clip) but runs `Model.predict` (80 ms chunks); the two
   differ ~25 %. `featurize_stream.py` makes every training window by streaming, exactly
   like the robot (checked: max |diff| 0.0 vs `Model.predict`).
2. **Same library + feature models on the robot as in training.** The Pi had openWakeWord
   0.4.0 with an older `embedding_model.onnx`: "Hey Kino" through the speaker scored
   0.11-0.29 on the Pi, 0.97-0.99 on the laptop. The Pi now runs 0.6.0 (`pip install --user
   --no-deps` of the laptop's wheel, plus `resources/models/{melspectrogram,embedding_model}.onnx`
   copied in). Old package: `~/oww_0.4.0_backup`.
3. **Negatives from the same pipeline.** The downloaded ACAV100M features came from another
   extractor version: v3 never fired on them and fired on everything real.
4. **The AIRHUG gates silence to exact zeros**; synthetic positives are zero-padded, so v4
   learned "speech after digital silence = wake". `gate.py` makes gated negatives.
5. **The owner's own voice** (40 "Hey Kino" + 50 sound-alike sentences, `record_set.py
   --timed 4`) fixed recall: 85 % -> 100 %.
6. **The speaker->room->mic channel.** Played through the Stone, v8 caught 73 %. The training
   clips were re-recorded through the speaker (`mk_replay_playlist.py`, `split_replay.py`), and a
   sweep gave the channel response (Stone: +7 dB at 100-250 Hz) used to filter synthetic clips.

## Robot fixes found by the live test (2026-12-01)

- **Wake cue was 9 s of noise**: Sarvam has no credits, so the Telugu cue text went to the
  English Piper fallback, which read the Telugu letters as 9 s of noise. The mic heard it
  ("Tabo Tabo"). Now: if the cue voice fails, the fallback says the English default ("Yes
  boss"); cues are trimmed of silence; the log names the voice that really rendered it.
- **Cue played with the mic open** -> it now goes through the speech queue (mic muted, BT drain).
- **No follow-up limit in acoustic mode** -> room talk kept the robot awake; now
  command + `max_follow_ups`, then "Hey Kino" again.
- **Noise kept the window open**: every captured sound reopened the full 9 s; now only a
  real command does (`TRANSCRIBE_GRACE_S` = 3 s while a sound is transcribed).
- **Bluetooth speaker suspend**: PipeWire suspended the Stone after 5 s idle; resuming took
  ~2 s and cut the start of sounds. `~/.config/wireplumber/bluetooth.lua.d/51-kino-bt-no-suspend.lua`
  sets `session.suspend-timeout-seconds = 0` for `bluez_output.*` (latency after idle 2 s -> 0.4 s).

## Live false wakes and the VAD gate (2026-12-01)

30 min of the real room (daytime, owner out): **13 false wakes** (26/h), none became a
command, but each made the robot say "Yes boss". The saved clips: faint noise, -40..-50 dB,
no speech. The "3/h" room figure above was optimistic: 11 of the 20 min of `room_clean.wav`
are digital zeros (mic muted), and the AIRHUG no longer gates to zeros at all.

Fix 1 (live): `wake_vad_threshold: 0.5` = openWakeWord's Silero VAD gate (a score counts only
if speech was heard 0.4-0.56 s before it; `silero_vad.onnx` copied into the package
resources). Offline on the saved fire clips: 10 -> 3 still fire; owner test 41/41 kept,
speaker replay 36 -> 34 (Pi: 35/41 both ways).
Fix 2 (v10, live 2026-12-01 12:15): today's room audio (`~/voice_lab/room/room3_day.wav`) + the false-wake
clips as hard negatives.

## Retrain (laptop)

```
cd ~/kino_wake                              # or scripts/wake_training + the data folders
./build_sfeat.sh                            # streamed features -> data/sfeat
./build_ch.sh                               # owner replays + channel-filtered sets
python my_train.py --name v10 --layer 128 --blocks 2 --seed 1 --synth_dir data/sfeat \
  --gval data/sfeat/general_val.npy --steps 20000 --max_fph 2.5 \
  --general data/sfeat/general_train.npy,data/sfeat/gated_train.npy,data/sfeat/room_train.npy,data/sfeat/general_train_ch.npy \
  --extra data/sfeat/owner_old.npy,data/sfeat/owner_neg.npy,data/sfeat/owner_replay_neg.npy --n_extra 512 \
  --extra_pos data/sfeat/owner_pos.npy,data/sfeat/owner_replay_pos.npy \
  --pos_extra data/sfeat/positive_features_train_ch.npy --neg_extra data/sfeat/negative_features_train_ch.npy
python eval.py models/v10_last.onnx --threshold 0.7      # v9 = v9b_last of this recipe
```

Next data to add: the saved `*-wake-fire.wav` clips that were false wakes (hard negatives).

## Live checks after v10 (2026-12-01)

- 3/3 full turns through the speaker: "Hey Kino" -> "Yes boss" -> "what time is it now" ->
  brain answer (~1.8 s) -> spoken.
- Live false wakes: v9 without VAD 13 in 30 min; v9 + VAD 2 in 40 min (both while people
  talked nearby). Keep watching `wake-fire` lines in `logs/wake/`; false ones -> negatives.

## Conversation end (2026-12-02)

- `max_follow_ups: 4` (was 2; the owner was cut off mid-conversation twice).
- **Sleep chime**: two soft falling notes (`tts_node.sleep_chime`, cue `sleep`) whenever the
  robot stops listening: 9 s of silence after its answer, the follow-up limit, or an end
  phrase. `sleep_cue: false` turns it off.
- **End phrases** (`end_phrase.py`, param `end_phrases`): a sentence made only of
  "thanks / thank you / that's all / bye / go to sleep / we're done..." plus the name and
  filler ends the conversation at once; nothing goes to the brain. "Don't go to sleep" or
  "thank you, what about tomorrow?" are not endings (tests/test_end_phrase.py).
- Live check: wake -> "What time is it?" -> answer -> "Thank you so much Kino, that is all"
  -> `end phrase -- going to sleep` + chime; and wake -> question -> answer -> silence ->
  window closed after 9 s + chime.

## Live fixes 2026-12-10 .. 12-13 (branch kino_0.6.0)

Mic AIRHUG 21 (AI noise cancellation ON: measured best, 5/5 wakes, 0 extra, 0 % WER in a
quiet room) and speaker boAt Stone 650 are the permanent pair (owner).

- **Lead-in 0.8 s** (`wake_lead_in_s`): the ring is re-seeded from the wake history at the
  fire, so "Hey Kino what time is it" keeps "what".
- **Wake word while awake** = listen again (`wake-again` in the log).
- **Name tail drop**: the first utterance after a fire with < 400 ms of speech is the end
  of "Kino" (`WAKE_TAIL_MS`), not a command.
- **Cue**: spoken "Yes boss" (`wake_cue_style: voice`; `chime` = a 0.15 s ding, which the
  owner could not hear). `CueGate.continue_s` 0.25 s: a VAD blip after the name no longer
  cancels the cue. Every cue request/play/skip is logged (`cue 'wake': playing`).
- **Speaker keep-alive** (`speaker_keepalive_dbfs: -50`, tts_node): the Stone sleeps after
  a few seconds of silence and fades in over ~0.5 s. Mic-measured, the 0.84 s "Yes boss"
  came out 0.42 s after 3 s idle and 0.20 s after 12 s; with an inaudible noise floor on its
  own stream 4/4 came out whole.
- **Empty after a wake**: an empty Apple result with >= 0.6 s of loud audio is retried on
  Parakeet; still empty -> "Sorry, say that again?" (cue `sorry`, `cue_sorry_text`) and the
  robot keeps listening. Gate drops right after a wake are logged (`dropped after the wake
  word`).
- **Music**: paused (not ducked) from "Hey Kino" until asleep (`media_node.hold_action`);
  a song asked for plays at once; live streams are skipped. Stop commands with fillers
  ("stop the music please") pass (`stop_command.py`).
- Tools: `~/voice_lab/tools/ab_score.py` (noise-cancel A/B), `~/voice_lab/tools/clipcheck.py`
  (Apple + Parakeet on saved clips).
- Open: "stop the music" over music was lost 3 times on 12-13 01:52 (nothing captured);
  later the long form worked. Apple sometimes returns '' on clear speech (Parakeet covers).
