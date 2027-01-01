# Faces — KINO knows the family (2027-01-01)

"Kino, remember me, I'm Rakesh" · "who am I?" · "forget my face" · and a hello when family walks up.

```
Jetson (rover)                                           Pi 5 (this repo)
perception/nodes/face_id_node.py  (./rover face)         langrobo_core/tools/faces.py        remember_face / who_is_here / forget_face
  YuNet finds faces, SFace fingerprints them,  ◀─ /vision/face_cmd ──   ROS2Bridge.face_command  (id in, same id back)
  face_gallery.py names them or "guest"        ── /vision/face_result ▶
  watches once a second (FACE_WATCH_HZ=1)      ── /vision/face_event ─▶ agent_node._on_face_event
                                                  {"event":"arrived"}    └ services/greeter.py  "Good morning, Rakhi!"
```

## What people can say

| said | tool | what happens |
|---|---|---|
| "remember me, I'm Priya" / "learn my face" / "call me Pinky" | `remember_face(name, nickname)` | speaks "look at my camera ~15 s, turn your head a little", shows it on the screen, saves 6-30 views |
| "who am I?" / "do you know me?" / "who is here?" / "who do you know?" | `who_is_here` | names known people in view ("Rakesh (call them Rakhi; owner and boss of KINO)"), counts unknown faces, lists everyone known |
| "forget my face" / "forget Priya's face" | `forget_face(name)` | deletes the face on the Jetson and the nickname here |
| (someone known walks up) | — | a hello by nickname, see below |

Rules (in the tools, not the prompt):
- **Learning and forgetting a face: in person only** (voice or Studio turns), never from Telegram.
- **Forget:** the person themselves (seen in front of the camera), or someone in `LANGROBO_FACE_ADMINS`.
- **who_is_here** is chat's and local_agent's; the other two are chat's.
- Naming works to about 1-1.3 m (colour stream 448x252, fx 225); sideways faces read "guest" for a few seconds.

## The greeting (services/greeter.py)

The Jetson sends one `arrived` event when a known person is named after 120 s unseen. The greeter says hi:
- once per person per 3 h (`LANGROBO_GREET_COOLDOWN_S`), only 7-22 (`LANGROBO_GREET_HOURS`), never a guest;
- by nickname (`people.json`), with the time of day ("Good evening, Rakhi!");
- not over a turn or speech: waits up to 8 s, else no hello;
- it is shown on the screen, goes into the history, and opens the follow-up window (reply without "Hey Kino").

## Settings and files

| | where | |
|---|---|---|
| `LANGROBO_FACES=1` | Pi `.env` | the tools, prompt lines, intent examples and greeting; `0` = the brain exactly as before |
| `LANGROBO_FACE_ADMINS=Rakesh` | Pi `.env` | may remove someone else's face |
| `LANGROBO_GREET_COOLDOWN_S`, `LANGROBO_GREET_HOURS` | Pi `.env` | default 10800, `7-22` |
| `FACE_WATCH_HZ` | Jetson, `./rover face` | default 1; `0` = face_id asleep unless asked (no greeting) |
| `~/.langrobo/people.json` | Pi | name -> nickname, note |
| `~/rover/maps/faces/` (0700) | Jetson | fingerprints + one small picture per person; never in git, never leaves the robot |

## Cost (measured 2027-01-01 on the robot)

face_id watching: 7.5 % of one Jetson core (raw frames, only the looked-at ones decoded; camera info read once).
Brain: no measurable change (one more small subscription).

## Tests

`tests/test_faces.py` (14, a fake Jetson), `tests/test_greeter.py` (7); core suite passes with `LANGROBO_FACES` 0 and 1.
Live 2027-01-01: owner "who am I?" -> "You are Rakesh"; a pretend arrival -> "Good afternoon, Rakhi!".
Not yet: a real walk-up greeting; other family members enrolled.

## Next (family plan)

Reminders for a person, said when KINO sees them; voice ID (who is speaking without a face in view).
