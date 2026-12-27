"""KINO's screen: a face, and cards (dishes, an order to confirm, a photo) when there is something to show.

  state.py    what is on the screen now. show()/face() only store it: no screen, no cost.
  server.py   the page, a live event stream, and the taps coming back
  steps.py    "Searching the web": what it is doing, from LangGraph's stream
  ui.py       what a tool shows: checked components, sent the LangGraph way (push_ui_message)
  images.py   pictures kept for the page (/img/<id>.jpg)
  tray.py     the strip under the face: STOP, destination, timers, music, places
  web/        the page: style.css (colours), face.js (eyes, feelings), cards.js, main.js
Any feature shows a card with screen.show({...}); it never needs to know who is watching.
"""
from .state import SCREEN, enabled, face, feel, photo, say, show  # noqa: F401
