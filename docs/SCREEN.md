# KINO's screen: a face, cards and confirmations (optional, 2026-12-26)

Off by default: without `LANGROBO_SCREEN=1` none of this runs and the brain is as before.

| `.env` | Meaning |
|---|---|
| `LANGROBO_SCREEN=1` | the brain serves the face on port 8098 |
| `LANGROBO_SCREEN_LAN=1` | a phone on the home Wi-Fi may open it, with the private key (else this machine only) |
| `LANGROBO_SCREEN_PORT` | another port (a second brain, e.g. the twin's, needs its own) |

## The screen in use: a phone (Realme 6: 6.5", 1080 x 2400; Chrome reports 3 pixels per point)

Measured by the page itself (it logs its size on connecting): on its side **800 x 360 in full screen**, only
**761 x 209** before (Chrome's and Android's bars), upright 360 x 649. Before full screen the idle face says
"Tap to fill the screen" and a compact layout keeps every button reachable.
1. `LANGROBO_SCREEN=1` and `LANGROBO_SCREEN_LAN=1` in `~/ros2_ws/.env`, restart the brain.
2. `python3 scripts/screen_phone.py` prints the private link (`--new` makes a new key; every phone must then open
   the new link). Turn it into a QR code and open it in Chrome on the phone once: the key is kept in the page
   (`localStorage`), so the bare address works afterwards. Without the key the page shows the face but gets no
   data and cannot tap (`screen/access.py`; refusals are logged with the reason).
3. Touch the face once: full screen and on its side. Phone settings: screen timeout longest, Do Not Disturb.
- **Mounting (2026-12-26):** the LiDAR sits on a 5.5 cm riser in front of which the phone stands. Phone and holder
  must stay **below the laser plane, under ~8 cm above the frame top**, or the LiDAR sees them as an obstacle (the
  rover repo's `description/params.yaml`). Do not charge the phone from the Pi: its supply reports 900 mA.
- A 5-inch HDMI/DSI display works too: `scripts/screen_install.sh` (undo: `... remove`) starts Firefox full
  screen (~700 MB, a tenth of a core on the Pi 5; not tried on a real display yet).

## What it shows
| KINO is | Face (glossy orange eyes, the only look since 2026-12-27) | Sign | Words |
|---|---|---|---|
| idle | orange, blinks, glances, follows a finger | -- | the time, top right |
| listening (your turn) | blue | the screen edge glows, sound arcs come in from both sides | "Listening", "Speak now" |
| heard you | blue, still | arcs stop, glow dims | "Got it" (`/voice/debug_vad` "utterance detected") |
| thinking | purple, looking up | three dots | what it does now (`steps.py`), your words in quotes |
| speaking | orange | a mouth that moves (rhythm, not lip-sync) | "Speaking", its words appear one by one |
| resting (90 s quiet) | closed | -- | a large clock and the date (dimmer after 22:00) |

Feelings on top: happy (arcs) on waking, arriving, a placed order; worried when a drive fails or an order is
unclear; confused when it woke and heard nothing; love (hearts) when the face is stroked; a tap makes it smile.
The eyes look where the robot turns (`/cmd_vel`). The face dims while the robot cannot be reached.

**Layout:** the face is four rows that cannot overlap (top line, eyes, words, strip; a card is a second column).
The eyes fit their row, so words, a card or a busy strip make them smaller instead of covering anything; a long
answer keeps its newest words in view and fades the older ones. `python3 scripts/screen_layout_check.py` measures
all of it: ~30 states (every face, a long answer, driving + timers + music, every card) at 8 sizes, and fails on
any overlap, anything off screen, a hidden newest word or a button a finger cannot reach (2026-12-27: all clear).

**The strip under the face** (`screen/tray.py`, `web/tray.js`, no model involved): Stop and "Going to the hall"
while driving, timers with a ring (tap to cancel), the song with pause / next, and the `···` menu (saved places,
5/10/20 min timers, Look around, Weather, Play music; it closes itself 45 s after the last touch). When a timer
rings, a card says so, with OK and Stop. **Stop sends the same message as a spoken "stop"
(wheels, speech, music). It goes over Wi-Fi through the brain: handy, not an emergency stop.**

**Cards** beside the face: a list (`household_list` shows it), the places it can drive to (`list_saved_locations`;
tap one to go), dishes, a size, the cart, the order to confirm (with "Powered by Swiggy"), a photo from `look()`.
A tool shows its card from its own data with `screen.show`, never by reading the spoken words. A new kind is one function in `KINDS` (`web/cards.js`); show one with
`screen.show({"kind": "notice", "title": "...", "text": "..."})`, a picture with `screen.photo(jpeg)`, a feeling
with `screen.feel("happy")`.

## Showing things: photos, web pictures, lists, places (2026-12-27)
A tool shows what it found with `screen.ui.show(kind, **fields)`. Kinds and their fields are checked in `screen/ui.py`
(`COMPONENTS`: photo, web, list, places, notice); the page draws them in `web/cards.js` (`KINDS`) and small in the
conversation (`web/talk.js` `SMALL`). Inside a graph run the item is a **LangGraph UI message**
(`push_ui_message`): it goes out on the custom stream, which `screen/steps.py` hands to the screen, and into the
turn's state under `ui` (`graph/state.py`). Outside a run (a tap, a thread) it goes to the screen directly.
No model call: the tool shows from its own data and tells the model in words ("the photo is on the screen").
- `last_seen`: the frame from the Mac's memory where it saw the thing, the thing boxed (fetched in the background).
- `ask_photos`: the photo from the photo log the answer came from, boxed. `look()`: what the camera sees.
- web search (Tavily): pictures (`include_images`, only with a screen) and the sources.
- `household_list`, `list_saved_locations`: the list, the places (tap one to go).
Pictures of our own are kept a short while and served as `/img/<id>.jpg` (`screen/images.py`, key needed).

**Questions** (`tools/ask.py`, 2026-12-27): when the model cannot go on without an answer ("which
pizza?", "which bedroom?") it calls `ask_user(question, options)`. That is a LangGraph **interrupt**: the
turn pauses inside its graph (agent_node compiles it with a checkpointer; each turn is its own thread,
saved only when it ends and forgotten unless it waits). KINO says the question, the screen shows it with
a button per choice, and a Telegram turn gets the buttons there. The first answer resumes the same turn
(`Command(resume=...)`) and the model goes on with everything it had:
- asked aloud: the next words said to KINO (within the 9 s after it speaks no "Hey Kino" is needed), or a tap;
- asked on Telegram: that chat, a reply or a button.
Anything said counts as the answer, so "what time is it?" is simply answered and the question dropped.
Not answered in 3 minutes: dropped, and kept in the conversation as words. Not kept over a restart.
The tool is called alone (on resume LangGraph runs the tool step again, so a tool beside it would run
twice; it refuses). chat, navigate and food have it. Food's "confirm order" stays on `confirm.py`: it
must survive a restart and wants those exact words.

**The conversation** (the speech-bubble button in the strip): what was said and shown, newest at the bottom:
your words (as heard, `Mood.heard`), KINO's (as spoken, `Mood.saying`), and the photos and lists small inside;
a tap opens one full size. It goes back to the face after a quiet minute. A Telegram turn does not show on the
robot's screen (`agent_node`: `show_ui` is a no-op for it).

## See it without the robot
`python3 scripts/screen_demo.py` on the Pi (pretend restaurant, pretend robot; buttons for every face, feeling and
card; `/demo?mm=<laptop screen width in mm>` shows it at real size). `LANGROBO_SCREEN_PORT=8096` runs a copy beside
the real screen, for `screen_layout_check.py`; its `checks()` puts the screen in any state. `--live`: the face also follows the REAL
robot, and Stop, music and timers reach it; nothing else is sent:
`source ~/ros2_ws/scripts/ros_env.sh; kino_dds; LANGROBO_SCREEN_LAN=1 python3 scripts/screen_demo.py --live`.

## Files
| File | Job |
|---|---|
| `langrobo_core/screen/state.py` | what is shown now; `Mood`: which face the robot's signals mean |
| `langrobo_core/screen/server.py` | the page, live updates (`/events`), taps (`/tap`) |
| `langrobo_core/screen/access.py` | who may use it: this machine, or a phone with the key |
| `langrobo_core/screen/steps.py` | "Searching the web": from LangGraph's stream, no model call |
| `langrobo_core/screen/ui.py`, `images.py` | what a tool shows (checked kinds, LangGraph UI messages); its pictures |
| `langrobo_core/screen/tray.py` | the strip's content and buttons |
| `langrobo_core/screen/web/` | `index.html`, `style.css` (all colours, the rows), `face.js` (`MODES`, `FEELINGS`), `cards.js`, `tray.js`, `main.js` |
| `langrobo_ros/screen_link.py` | robot topics -> screen, screen -> robot |
| `langrobo_core/confirm.py` | one question waiting for yes / no by voice, screen or Telegram |
| `langrobo_core/food/taps.py` | what the food buttons do |

Tests: `tests/test_screen.py`, `test_screen_ui.py`, `test_ask.py`, `test_screen_tray.py`, `test_screen_steps.py`, `test_confirm.py`,
`test_telegram_buttons.py`.

## LangGraph
- `interrupt` + `Command(resume=...)` + checkpoints in `confirm.py`: the question waits beside the conversation, so
  one can still ask the time. After a power cut a waiting question is still there; one being carried out is thrown
  away, never repeated. Kept over a restart only with `langgraph-checkpoint-sqlite==3.1.0` (+ aiosqlite, sqlite-vec;
  3.2.0 needs a newer langgraph-checkpoint than the robot has). Installed on the robot 2026-12-27 (`pip --user --no-deps`).
  Without it everything works but forgets a waiting question at a restart. (Today only food asks such questions.)
- The live stream, `stream_mode=["values", "custom"]` (`screen/steps.py`): after each step the tool call says what
  comes next (a hand-over too: "Planning the way", "Looking with my camera"); a long tool can report more with
  `progress("Looking around, 2 of 4")` (`scan_surroundings` does). The page logs its real size when it connects.
- Not used: node timeouts (async nodes only; ours are sync). UI messages (`push_ui_message`): they live in the
  graph state for a React page served by the LangGraph server; our cards must also open from a tap, when no graph
  runs, and the page has no build step.

## Not done yet
- LIVE since 2026-12-27 10:24: the Pi's `~/ros2_ws` runs `kino_0.9.0_food` with `LANGROBO_SCREEN=1` and
  `LANGROBO_SCREEN_LAN=1` (food off). Undo: `~/kino_screen_rollback.sh` (old branch, old `.env`, restarts the brain).
- Stop and the turning eyes not tried on a real drive. Not tried on a real 5-inch display.
- The mouth follows a rhythm, not the voice's loudness.
- Phase 3, place and restaurant cards: planned in `docs/plans/SCREEN_PHASE3.md` (owner decisions first).
- Phase 1 + 2 not yet tried by the owner on the phone; memory photos and web pictures only with pretend pictures.
