"""What the screen shows now. Thread-safe, no network, no model."""
from __future__ import annotations

import os
import re
import threading
import time
import uuid

FACES = ("idle", "listening", "thinking", "speaking", "sleeping")
FEELINGS = ("happy", "love", "surprised", "sad", "worried", "confused")      # as in web/face.js
CARD_S = 180.0                    # a card nobody touches goes away


def enabled() -> bool:
    return os.environ.get("LANGROBO_SCREEN", "0").strip() == "1"


class Screen:
    def __init__(self):
        self._lock = threading.Lock()
        self._until = 0.0
        self._now = {"v": 0, "face": "idle", "caption": "", "card": None, "brief": False,
                     "feeling": None, "turn": 0.0, "tray": {},
                     "step": "", "talk": []}

    def _set(self, **new):
        with self._lock:
            self._now = {**self._now, **new, "v": self._now["v"] + 1}

    def face(self, name: str, caption: str = "", brief: bool = False) -> None:
        """brief: the page itself goes back to idle (when nobody reports the end of speech)."""
        if name not in FACES:
            raise ValueError(f"no such face: {name}")
        self._set(face=name, caption=caption, brief=brief, 
                  **({} if name == "thinking" == self._now["face"] else {"step": ""}))

    def feel(self, name: str, seconds: float = 4.0) -> None:
        """A feeling on top of whatever the face is doing. It passes by itself."""
        if name not in FEELINGS:
            raise ValueError(f"no such feeling: {name}")
        with self._lock:
            n = (self._now["feeling"] or {"n": 0})["n"] + 1
            self._now = {**self._now, "feeling": {"n": n, "name": name, "seconds": seconds}, "v": self._now["v"] + 1}

    def turn(self, speed: float) -> None:
        """Look where the robot turns. speed: rad/s, + = its left = the right side for somebody facing it."""
        side = round(max(-1.0, min(1.0, speed / 0.6)) * 2) / 2 if abs(speed) > 0.12 else 0.0    # few steps, few updates
        if side != self._now["turn"]:
            self._set(turn=side)

    def step(self, words: str) -> None:
        """What it is doing while it thinks ("Searching the web"). Gone with the thinking face. (steps.py)"""
        if words != self._now["step"]:
            self._set(step=words)

    def tray(self, **parts) -> None:
        """The strip under the face (tray.py): timers, going, music, places. Only a change is sent."""
        new = {**self._now["tray"], **parts}
        if new != self._now["tray"]:
            self._set(tray=new)

    # ── the conversation: what was said, and what was shown with it (web/talk.js) ──
    TALK = 12

    def _talk(self, change) -> None:
        with self._lock:
            talk = [dict(e) for e in self._now["talk"]]
            change(talk)
            self._now = {**self._now, "talk": talk[-self.TALK:], "v": self._now["v"] + 1}

    def you(self, text: str) -> None:
        """Somebody said or typed this to the robot."""
        words = re.sub(r"^\s*(\[[^\]]*\]\s*)+", "", text or "").strip()
        words = re.sub(r"^(hey\s+)?kino[,!.]?\s*", "", words, flags=re.I)
        if words:
            self._talk(lambda t: t.append({"id": uuid.uuid4().hex[:8], "who": "you", "text": words[:300], "items": []}))

    def _kino(self, t: list) -> dict:
        if not t or t[-1]["who"] != "kino":
            t.append({"id": uuid.uuid4().hex[:8], "who": "kino", "text": "", "items": []})
        return t[-1]

    def said(self, text: str) -> None:
        """The robot spoke this (sentence by sentence, as the speaker gets it)."""
        def add(t):
            e = self._kino(t)
            e["text"] = f"{e['text']} {text}".strip()[-600:]
        if text.strip():
            self._talk(add)

    def ui(self, item: dict) -> None:
        """A UI message (screen/ui.py): beside the face, and in the conversation."""
        name, props = item.get("name"), dict(item.get("props") or {})
        self.show({"kind": name, **props}, (item.get("metadata") or {}).get("seconds", CARD_S))
        self._talk(lambda t: self._kino(t)["items"].append({"name": name, "props": props}))

    def say(self, text: str) -> None:
        self.face("speaking", text, brief=True)

    def show(self, card: dict | None, seconds: float = CARD_S) -> None:
        """card: {"kind": "dishes"|"choice"|"replace"|"added"|"order"|"list"|"places"|"notice"|"photo", "title", ...}; None = just the face."""
        self._until = time.monotonic() + seconds
        self._set(card=card)

    def now(self) -> dict:
        if self._now["card"] and time.monotonic() > self._until:
            self._set(card=None)
        with self._lock:
            return dict(self._now)


class Mood:
    """Which face the robot's own signals mean. Speaking beats thinking beats listening."""

    def __init__(self, screen: Screen):
        self.screen, self.on, self.words = screen, {}, {"speaking": "", "thinking": ""}

    def signal(self, name: str, on: bool) -> None:
        self.on[name] = on
        if name == "speaking" and not on:
            self.words["speaking"] = ""
        self._draw()

    def heard(self, text: str) -> None:
        self.words["thinking"] = text[:200]
        self.screen.you(text)

    def caught(self) -> None:
        """It has the sentence and is writing it down: say so before the thinking starts."""
        if self.on.get("listening") and not (self.on.get("thinking") or self.on.get("speaking")):
            self.screen.step("Got it")

    def missed(self) -> None:
        if self.on.get("listening") and not self.on.get("thinking"):
            self.screen.step("")

    def saying(self, text: str) -> None:
        self.screen.said(text)
        self.words["speaking"] = " ".join(f"{self.words['speaking']} {text}".split()[-34:])
        if self.on.get("speaking"):
            self._draw()

    def _draw(self) -> None:
        face = next((f for f in ("speaking", "thinking", "listening") if self.on.get(f)), "idle")
        self.screen.face(face, self.words.get(face, ""))


SCREEN = Screen()
face, feel, say, show = SCREEN.face, SCREEN.feel, SCREEN.say, SCREEN.show


def photo(jpeg: bytes, title: str = "What I see", seconds: float = 25.0, box=None, text: str = "") -> None:
    """Show a picture beside the face and in the conversation, if there is a screen. box: pixels (x0, y0, x1, y1)."""
    if enabled():
        from . import images, ui
        ui.show("photo", seconds=seconds, title=title, text=text,
                picture={"src": images.put(jpeg), "box": images.box_fractions(jpeg, box)})
