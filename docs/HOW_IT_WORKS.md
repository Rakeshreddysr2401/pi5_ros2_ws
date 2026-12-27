# How LangRobo Actually Works — End-to-End Walkthrough

A narrative trace of the running system: what happens, in order, at every step.
ARCHITECTURE_LLD.md is the reference (layout, rules, tables); this file is the story.
All of this was verified live on 2026-07-03 (18 turns, zero errors).

---


## The machines and what runs on each

| Machine | Runs | Talks over |
|---|---|---|
| **Pi5** (this repo) | `langrobo-brain` (agent_node) + `langrobo-microros` (ESP32 bridge), both systemd; plus `pi5_voice_pkg` (CPU-only stt_node/tts_node — docs/voice/PI5_VOICE.md) | ROS2 DDS on Ethernet LAN |
| **Jetson Orin** | Perception: cuVSLAM + nvblox + Nav2, plus the phase-4 VLM bridge (`image_bridge` republishes the colour frame as JPEG for `look()`; `pixel_to_goal` turns a VLM-picked pixel into an odom-frame Nav2 goal). Voice is OFF here — it runs on the Pi5 (docs/voice/PI5_VOICE.md) | ROS2 DDS |
| **Mac Mini** | llama.cpp server, Gemma multimodal GGUF, 4 KV-cache slots | HTTP (OpenAI-compatible) |
| **ESP32** | wheel firmware — 2-motor diff drive, BTS7960 + encoders, 50 Hz PID | micro-ROS over USB serial → Pi5 (`/dev/ttyUSB0`) |

---

## 1. Boot — what happens when the Pi powers on

1. systemd starts `langrobo-microros.service` → `scripts/run_microros.sh` →
   micro-ROS agent opens the ESP32's USB serial port (`/dev/ttyUSB0`, 115200;
   `run_microros.sh` resets the board first) and the ESP32 connects and subscribes to `/cmd_vel`.
2. systemd starts `langrobo-brain.service` (3s grace for the network) →
   `scripts/run_brain.sh` → `ros2 launch langrobo_ros brain_launch.py
   start_micro_ros:=false` → **agent_node** comes up. Its init order
   (`langrobo_ros/agent_node.py`):
   1. Loads `~/ros2_ws/.env`, scrubs LangSmith tracing unless `LANGROBO_TRACING=true`.
   2. `services.config.load_settings()` — validates every LANGROBO_* value;
      a malformed one **crashes now** (systemd restarts; fix .env) rather than
      misbehaving at 2am.
   3. Installs JSON logging (every line gets the current turn's `trace_id`).
   4. Reads ROS params (`agent_params.yaml`): provider, model, locations. The
      **KV slot map is not a param** — it comes from `registry.SLOTS`, and
      agent_node probes llama.cpp's real slot count to check it fits.
   5. Creates **ROS2Bridge** (the only ROS I/O object) and injects it into
      `langrobo_core.tools._bridge` — from now on every tool can reach the robot.
   6. Configures the LLM factory (`services/llm.py`) + arms the cloud fallback
      if `LANGROBO_FALLBACK_*` keys exist.
   7. Starts the **Telegram** long-poll thread (no-op without a token +
      allowlist). Messages sent while the brain was down arrive now.
   8. Builds the LangGraph graph (once) — four nodes, from `registry.SPECS`.
   9. Subscribes: `/voice/user_input`, `/voice/tts_stop`, `/voice/{stt,tts}_meta`,
      `/camera/color/image_raw/compressed`.
   10. Starts the **health API** (FastAPI, port 8090) on a daemon thread.
   11. Starts the worker thread, says **"I'm ready"** through TTS, and
       background-prefills chat's llama.cpp slot so the first real turn is fast.

After boot the process has these threads:
```
ROS spin (main)     → caches the camera frame, queues inputs. Must never block.
worker (daemon)     → the ONLY thread that runs the graph/LLM
telegram poller     → long-polls getUpdates → worker queue
health API          → serves /health /status /metrics
nav worker          → transient; one Nav2 goal each
cache warmer        → transient; prefills LLM slots while idle
```

---

## 2. A voice turn, end to end ("what time is it?")

```
you speak → Pi 5 Bluetooth mic (audio_device_node owns the speaker + mic)
  → stt_node: webrtcvad endpoints the utterance → noise gate (vad_gate.py)
  → transcribe (stt_provider: sarvam today, local faster-whisper as fallback)
  → no wake gate since 2026-10-12 (require_wake: false; the acoustic wake model
    is off until it is retrained): every sentence becomes a turn, except that one
    WITHOUT the name waits while a turn is running (HoldWhileBusy)
  → publishes String on /voice/user_input
```

(docs/voice/PI5_VOICE.md has the whole voice trio. The old Jetson voice stack --
echo-cancelled mic, openWakeWord, Kokoro on the GPU -- is retired. Speaking
while the robot talks is barge-in: the robot stops talking, and this brain
abandons its in-flight turn for the new one.)

1. **Spin thread** (`_on_user_input`): cancels any active navigation, interrupts
   any blocking motion (a new utterance always wins), stores the text as the
   pending user message, wakes the worker. If a previous message was still
   pending, the newer one replaces it.
2. **Worker thread** (`_process`): stamps a fresh `trace_id`, bumps
   `turns_total`, publishes `/brain/thinking=true`.
3. Builds the message list: persisted history + your new HumanMessage. Entry
   point is the **sticky agent** from last turn if there was one (all three
   agents are sticky), else chat — so a follow-up costs ONE LLM call, no
   router hop.
4. **Graph runs** (`langrobo_core/graph/build.py`):
   - `turn_entry` resets the per-turn loop counters, routes to chat.
   - `chat` builds its prompt: static system prompt (tools and web rules
     rendered from its bound tools) + today's date (never the clock — cache
     rule), and calls the LLM via `safe_invoke`.
   - The Mac Mini already has chat's prompt prefix cached in **slot 0**, so it
     only prefills your new sentence, then decodes.
   - Gemma decides it needs the clock → emits a `get_current_time` tool call
     → ToolNode runs it → result appended → loops back to chat → final answer.
5. **Streaming speech**: as answer tokens arrive, `SpeechStreamHandler` cuts
   them into sentences and publishes each on `/voice/robot_speech`
   immediately; the Pi 5's tts_node (tts_provider: sarvam_translate today,
   local kokoro-onnx as fallback) starts on the first sentence while the LLM
   is still writing the second. The utterance ends with the
   `<|eou|>` marker; tts_node holds `/voice/tts_speaking=true` (which mutes
   stt_node's capture) until it has played everything, plus a tail.
   - **Was it said to the robot?** (2026-10-12/13) The mic hears the whole room.
     The agent may answer exactly `[silent]` (TV, people talking to each other):
     nothing is spoken and nothing kept -- unless the name was said, then it asks
     to repeat. Because the model stays silent only about half the time
     (measured), code guards the side effects: a voice turn with no name and no
     robot reply in the last 20 s is "not addressed" (`utils/addressing.py`), and
     Telegram sends and memory remember/forget refuse on it.
6. **After the turn**: the full message list (tool calls included) is kept as
   history; the **cache warmer** prefills the next turn's prompt in the
   background so it starts warm; `last_turn_duration_seconds` updates;
   `/brain/thinking=false`.

Observed live: `→ TTS: It's currently 3:04 PM on Friday, July 3, 2026.`

---

## 3. A vision turn ("what do you see?")

The Jetson camera continuously publishes JPEG frames; the bridge caches only
the latest one (age tracked).

1. chat recognizes a visual query → calls `handover("local_agent")` →
   `handle_handover` writes a routing note and chains to **local_agent**.
2. If the last photo is over a minute old (or there is none) and the user's
   words ask about NOW, the graph takes a fresh one BEFORE local_agent's model
   runs (`graph/build.py` fresh view first -- a prompt rule alone answered from
   a photo taken before the lights came on). Otherwise local_agent calls
   **`look()`** itself:
   grabs the cached JPEG (rejected if >10s old — "I cannot see right now"
   beats describing a stale scene), base64-encodes it, and injects it as a
   HumanMessage *image block* into the conversation.
3. The multimodal LLM call runs on **slot 1** (local_agent's dedicated
   KV slot) so the expensive image prefix stays cached and is never evicted
   by text agents. Gemma sees the pixels and answers.
4. Every photo is also logged (`tools/photos.py`): "where did you see my
   bag?" later is answered over all of them by `ask_photos`, from any agent.
5. The frame **stays in history** — a follow-up ("did he wear spectacles?")
   reasons over the same image with no re-capture. Other agents get an
   image-stripped projection of the same history (they see
   `[Current camera view]` as text).

Observed live: it described the actual room — "a large, textured grey blanket…
a laptop sitting on what looks like a bed."

---

## 4. A proactive turn (the robot speaks first)

"Go to the kitchen" returns immediately — Nav2 drives in the background and
the turn ends. A minute later the robot speaks without being spoken to:

1. `ROS2Bridge._nav_worker` (its own thread, one per goal) gets the action
   result from Nav2.
2. It calls the registered `_on_nav_done` callback, which injects
   `[SYSTEM] Navigation succeeded: I've arrived at 'kitchen'.` into the
   **system queue** (FIFO, never dropped, processed between user turns).
   If the goal came from Telegram, the injected text also carries a routing
   instruction so the report lands in that chat instead of the speaker.
3. System turns enter at **chat** — the default responder, and the agent
   whose slot is already warm from ordinary use. They deliberately do not
   inherit stickiness: a proactive announcement must not be answered by
   whichever agent the user happened to leave active.
4. chat's reply streams to TTS: **"I've arrived at the kitchen."**

The report is built once, `movement.nav_report` (status, the errand from
`then`, Telegram routing, the held photo, the arrival check), for BOTH
processes that can drive: `agent_node` queues it as above, and LangGraph Studio
(`graph_studio.py`) posts it as a new run on the thread whose tool started the
drive -- before 2026-10-04 Studio had no listener and every report of a drive
started there was thrown away (`nav done ... listener=NONE`). "Where are you?"
and "did you get there?" are answered by `get_robot_status` from
`bridge.navigation_state()` -- the pose, the drive in progress and how far is
left, or how the last one ended -- never from the conversation.

The report carries more than "arrived" since 2026-10-02 (FIND_AND_GO.md
step 4): for a drive to an object, code checks it is really there ("I can see
the box in front of me, 0.5 m" / "But I can't see the box…"); and if the
request had an errand ("go to the box and tell me what is on it" → the drive
tool's `then`), the report says to do it now -- or that it was NOT done, if
the drive failed. The turn acts as the person who asked (a Telegram sender's
name and role).

**This is the pattern for every proactive behaviour.** A producer calls
`bridge.enqueue_system_turn(...)`; everything downstream already works. Don't
invent a second mechanism.

---

## 4b. A Telegram turn ("is anyone home? send me a pic")

You text the bot from outside the house:

1. The poller thread (`services/telegram.py`, `getUpdates` long-poll — no
   public IP needed) matches your chat_id against the allowlist, rate-limits,
   and drops the message into agent_node's **telegram FIFO**. Strangers are
   ignored silently; the getUpdates offset persists on disk, so texts sent
   while the robot was off are answered at boot.
2. The worker drains it **after** system events and any voice input (the
   person in the room wins) and runs a normal graph turn — same shared
   history, same KV-cache prefix — framed as
   `[Telegram from Rakesh] is anyone home? send me a pic`, with your name and
   role in state.
3. The agent answers with `look()` / `send_telegram_photo()` — the photo tool
   grabs a fresh camera frame and posts it to your chat. Capability checks run
   **inside the tools**: Mom (role `family`) texting "drive to the door" gets a
   polite refusal, and the attempt lands in the audit log.
4. The reply routes to your **chat, never the speaker** (typing indicator
   while it thinks; no TTS streaming, no barge-in).

Sending the bot a **photo** works too — it enters the turn as an image the
multimodal model can see (chat hands over to local_agent, same as camera
frames).

A drive you start from Telegram **reports back to your chat**, not to the
room: `tools/movement._last_nav_requester` remembers which channel asked, and
`_on_nav_done` writes that into the `[SYSTEM]` turn as a routing instruction.
Proactive pings respect `LANGROBO_QUIET_HOURS`; replies to your direct
messages always go through.

---

## 4c. A question KINO waits on ("add a pizza -- which kind?")

Since 2026-12-27 (`tools/ask.py`, docs/SCREEN.md "Questions"):
1. The model cannot go on without an answer and calls `ask_user("Which kind of pizza?", [...])`.
   The tool calls LangGraph's `interrupt`: the graph stops in the middle of the turn. agent_node
   compiles the graph with a checkpointer (InMemorySaver); every turn runs as its own thread,
   saved only when it ends (`durability="exit"`, ~1 ms) and deleted unless it is waiting.
2. The stream's last event carries `__interrupt__`: agent_node says the question, the screen shows
   it with a button per choice (Telegram turn: buttons in that chat). Nothing goes into the history
   yet; the question waits in `ask.Waiting` for 3 minutes.
3. The next words said to KINO (no "Hey Kino" needed for 9 s after it speaks), a tap on a button, or
   that Telegram chat's reply resume the SAME turn: `Command(resume=...)`. The tool returns the answer,
   the model goes on with everything it had, and the whole turn joins the history. The entry routers
   are skipped; anything said meanwhile on another channel stays in the history.
4. Something else said ("what time is it?") is still the answer: the tool tells the model to deal with
   it. No answer in 3 minutes, or a barge-in on the resumed turn: the question is kept as words.

## 5. A movement turn ("move forward ten centimeters")

Every movement turn goes through the graph. There is no regex lane any more
(see ARCHITECTURE_LLD.md §3.1 for why it was removed), so this costs **two**
LLM calls: `chat` reads the utterance and hands over, `navigate` picks the tool.

1. `chat` calls `handover("navigate", reason="movement request")`; the
   resolver routes straight through because chat said nothing itself.
2. `navigate` emits `move_robot("F:10")` and a one-sentence confirmation.
3. The tool computes the drive duration from calibrated wheel speed
   (`_PHYSICAL_VEL_MS`, see INTEGRATION_GAPS.md §3), then publishes Twist on
   `/cmd_vel` at 20Hz (feeding the ESP32's 500ms watchdog) until time is up,
   then publishes a zero Twist (stop).
4. micro-ROS agent forwards every Twist over UDP to the ESP32, whose 50 Hz PID
   tracks the commanded m/s against its encoders → wheels.
5. Interruptible at every tick: a new utterance or the spoken **"stop"**
   keyword (stt_node publishes `/voice/tts_stop`) sets the motion-interrupt
   event → the loop bails and stops the wheels immediately.

**"Stop" does not wait for the LLM.** `agent_node._on_user_input` calls
`cancel_navigation()` + `request_motion_stop()` on *every* incoming utterance
before the graph is touched at all, and `_drive_for_duration` polls that flag
every 5 ms and publishes a zero Twist on abort. So the wheels halt in
milliseconds no matter what the model later decides the sentence meant — the
two LLM calls buy the *spoken confirmation*, not the brake.

**Speak first** (2026-10-12, `utils/tool_speech.py`): agent_node says a line the
moment a slow tool is CALLED ("Looking for the helmet.", ~2.5 s after you speak,
was 13.5 s) and a plain success the moment it RETURNS ("Turned left 90
degrees."); the model's next run, which would only restate it, is muted.

`approach_described_object("the red bottle")` is the other shape: the VLM
looks at the current frame and points at a pixel, the Jetson's `pixel_to_goal`
deprojects that pixel with real depth into an odom-frame Nav2 goal with the
standoff already applied, and Nav2 drives there **avoiding obstacles**. It
returns as soon as the drive starts; arrival comes back later as a `[SYSTEM]`
turn. Not in view: it turns a full circle, 8 views; still not found, it drives
to an open spot it has not searched (from the LiDAR, `utils/viewpoints.py`) and
circles again -- 3 spots in all (2026-10-13; FIND_AND_GO.md has the whole flow).
`navigate_to_pose("kitchen")` goes to a saved location the same way
(saving and matching names: PLACES_AND_THINGS.md).

`follow_person` ("follow me" / "come to me") runs on the Jetson's follow_node
(INTEGRATION_GAPS.md §8). Nobody in view: it turns to find someone and says
"There you are" (2026-10-13). The person is photographed into the photo log,
and their clothes' colours are remembered: when they leave the view it turns
after them, drives to where they were last seen and looks all around there,
taking back only someone who looks like them -- up to 40 s before "lost".

---

## 6. When things fail (by design, nothing crashes)

| Failure | What happens |
|---|---|
| Mac Mini unreachable | `safe_invoke` retries once → marks primary down 60s → uses cloud fallback if `LANGROBO_FALLBACK_*` armed, else **speaks** "My brain server is offline…". Primary re-probed after cooldown. |
| Camera feed dead | `look()` refuses frames >10s old → robot says it cannot see right now. |
| Tavily key absent | Web search is off; chat says it cannot look that up; zero boot spam. |
| Telegram token/allowlist absent | The channel stays off. The bot never talks to strangers. |
| Jetson depth grounding silent | `approach_described_object` says the depth service isn't answering — distinct from "grounding failed", which comes back with a reason. |
| Agent routing loops | Structural guards: max 3 handover visits + max 8 node runs per turn, self-handover nudged once — then a plain spoken fallback, no more LLM calls. |
| Graph exception | Caught in `_process` → "I'm having trouble right now" spoken, `turn_errors_total` bumped, next turn unaffected. |
| Process crashes | systemd restarts it in ≤10s; saved locations reload from disk. |
| Pi reboots | Both units auto-start; "I'm ready" announces recovery. |

---

## 7. Why it's fast (the KV-cache story)

The Mac Mini caches the LLM's processed prompt (KV cache) per slot. A warm
turn only pays for the *new* tokens; a cold one re-processes ~2k+ tokens
(~20s on the 12B). Everything below protects warmth:

- **One slot per agent**: chat=0, local_agent=1, navigate=2. Three agents,
  three caches, nothing ever evicts anything. The map is declared beside the
  agents in `registry.py`; start llama.cpp with `--parallel 5` (`e12b5`; slot 3: the vision-tool slot: photo questions, search views, locate, the arrival check; slot 4: the voice filter). This matters
  because it was measured: when two agents shared a slot (2026-07-06), each
  call evicted the other's prefix and cost 18-50s of full-history re-prefill
  on the next turn.
- **Append-only history**: the per-agent projection never mutates or drops
  mid-history messages; trims happen only at turn boundaries, and the
  **cache warmer** re-prefills in the background right after each trim.
- **No clock in prompts** (the killer found in latency testing): only the
  date is in-prompt; the time is a tool.

Remaining latency is decode speed — a model choice (12B ≈ 9.5 tok/s; the 3n
E4B would roughly meet the ≤2s first-audio budget).

---

## 8. What's on disk

| Path | Contents |
|---|---|
| `~/.langrobo/locations.json` | spots saved with `save_location` — each stamped with the odom origin it was measured under; one from a since-reset origin is dropped unless the same house map is resumed (OPERATIONS.md §"Robot state files") |
| `~/.langrobo/telegram_offset` | inbound cursor — exactly-once across restarts |
| `~/.langrobo/telegram_deferred.json` | messages queued during quiet hours |
| `~/ros2_ws/.env` | keys + service settings (validated at boot) |
| `/etc/systemd/system/langrobo-*.service` | the two service units |
| journald | all logs (JSON, per-turn trace_id) |

Back up `~/.langrobo/` to preserve what the robot has been told; delete a file
to reset that piece.

---

## 9. Watching it work

```bash
journalctl -u langrobo-brain -f -o cat                     # live thoughts
journalctl -u langrobo-brain -o cat | jq 'select(.trace_id=="<id>")'  # one turn end-to-end
curl -s localhost:8090/status | jq                         # LLM/memory/turn state
python3 scripts/latency_replay.py "utterance"              # per-stage waterfall
```
