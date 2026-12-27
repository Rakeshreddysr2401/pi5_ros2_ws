# Screen Phase 3: place and restaurant cards (planned, not started)

Written 2026-12-27 after Phase 1 (`d7a150f`: photos, web pictures, the conversation) and
Phase 2 (`cdc83c5`: `ask_user`, a LangGraph interrupt) went live. See docs/SCREEN.md for both.

## Before starting
- The owner tests Phase 1 and Phase 2 on the Realme 6 (questions by tap, voice and Telegram;
  a memory photo; web pictures; the conversation view). Fix what they find first.
- Owner decisions (ask, do not assume):
  1. Google Places (photos, ratings, open now) needs an API key with billing: yes or no?
     Without it: free sources only (below).
  2. The home area for "near me" (an area or city is enough; never the street address in
     logs, prompts or LangSmith).
  3. Swiggy: still 403; restaurant pictures from Swiggy only once access is back.

## What the person gets
"Kino, find a good biryani place near me" / "tell me about Charminar":
- A **place card**: picture, name, rating, open now or closed, distance, a short line about it.
- A **places list** for several results; tap one to open its card.
- If it needs a choice: `ask_user("Which one?", [names])`, so the buttons come for free (Phase 2).
- Card buttons: **Directions** (opens the maps link on the phone), **Send to my phone**
  (Telegram message with the link).
- In the conversation view the card shows small, like photos and lists.

## How (same pattern as Phase 1)
- `screen/ui.py`: new components `place` (name, picture, rating, open_now, distance_m, about,
  map_url) and `place_list` (places: [place]); pydantic-checked like the others.
- `web/cards.js` KINDS `place`, `place_list`; `web/talk.js` SMALL lines for both.
- New tool `find_places(query, near="home")` in `tools/places.py`, for chat only.
  It shows the card itself (`ui.show`) and tells the model in words, with no extra model call.
- Providers behind one small interface (like food/base.py), so a source can be swapped:
  - free: OpenStreetMap Nominatim / Overpass (names, place, opening hours; 1 request/s, own
    User-Agent, no personal data in requests), Wikipedia / Wikimedia for landmark pictures and a
    summary; Tavily (already used) for pictures and reviews text.
  - Google Places (New) only with the owner's OK and key (`LANGROBO_PLACES=google`).
  - Swiggy restaurant data when it works again.
- Map: a link only (Google Maps / OSM URL), no map tiles on the screen at first.
- Pictures from outside: https only, shown with `referrerPolicy=no-referrer`; nothing is stored.

## Tests
- Provider calls mocked; the tool shows the right card; no address leaks into the prompt.
- `scripts/screen_demo.py` actions `placecard`, `placelist`; `scripts/screen_layout_check.py`
  states for both at all 6 sizes (800x360, 761x209, 800x480, 360x649, 915x412, 1280x720).
- One real-model turn on the test copy, then live.
