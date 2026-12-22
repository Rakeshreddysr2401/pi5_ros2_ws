# Places and things: "save this as the hall", "go to the dining table"

Since 2026-12-22 (branch `kino_0.7.0_agents`). KINO keeps two kinds of location.

| | A **place** (hall, kitchen) | A **thing** (TV unit, dining table) |
|---|---|---|
| Saved as | where the ROBOT stands | where the THING is, measured by camera + depth |
| Before saving | drive the rover there | face it, 1-2 m away, in good light |
| Say | "Hey Kino, save this location as the hall" | "Hey Kino, this is the dining table, remember it" |
| Tool | `save_location` | `remember_object` |
| File | `~/.langrobo/locations.json` | `~/.langrobo/object_memory.json` |
| "Go to ..." | `navigate_to_pose` | `approach_described_object` (looks for it again on the way) |

"Which places have you saved?" lists them. Going there starts a real drive: floor clear, teleop in AUTO.

## How a name is matched
- `place_key`: case, punctuation and "the / my / this ..." do not matter: "the Dining Table" = `dining_table`.
- `find_place`: part of a name finds the ONLY place that has it ("hall" -> "ajay hall"). Two matches: it asks.
- Not a saved place but a remembered thing: `navigate_to_pose` goes on to the approach by itself.
- No name ("save this location"): it asks what to call the place, and saves nothing.
- The navigate prompt lists the saved places, so a slightly misheard name still works.

## Do they survive a restart?
Yes, **while the Jetson resumes the same house map**: each place also stores its pose in that map (`/home/room` id).
A new, empty map loses them. So `./rover stop` before power-off, and start from about the same spot.
The brain says at start how many belong ("home room ... (resumed): 3 saved place(s) belong to it").

## Checked
- Unit tests: `src/langrobo_core/tests/test_named_places.py`, `src/langrobo_ros/test/test_home_places.py`.
- On the live model (`scripts/agents_eval.py --only <tag>`): places 9/9, places-chat 8/9, places-heard 4/4,
  places-claim 1/1. Places survived a brain restart.
- **Not yet:** the second round of fixes by voice, and a drive to a remembered thing.

## Known weak point: hearing
"Save this place" was heard as "save this playlist" (2026-12-22). Tried and dropped: place words as hints for
Apple's recogniser (no change on 9 clips); Parakeet instead of Apple (better on some of that evening's clips, but
55 % word errors against Apple's 45 % on 50 reference clips, 79 % against 75 % on 40 more). "Save this location as ..."
in one breath works better.
