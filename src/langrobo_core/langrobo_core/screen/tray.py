"""The strip under the face: where the robot goes (with STOP), timers, music, saved places.

What it shows is read from what the robot already keeps; `Controls` carries out its buttons.
None of it needs the model, so it is instant and works while the Mac is off. Pure: no ROS.
"""
from __future__ import annotations

import json
import time
from typing import Callable

from ..services import alarms
from ..services.config import state_path

SHOWN = 3
SOON_S = 12 * 3600.0                  # an alarm for tomorrow is not news yet
STOP = "[stop]"                       # what the voice sends for a spoken "stop": wheels, speech and music


def timers(now: float | None = None, path=None) -> list[dict]:
    now = time.time() if now is None else now
    soon = sorted((i for i in alarms.peek(path) if now < i["due"] < now + SOON_S), key=lambda i: i["due"])
    return [{"id": i["id"], "kind": i["kind"], "label": i.get("label") or "", "due": i["due"],
             "total": max(1.0, i["due"] - i.get("created", now))} for i in soon[:SHOWN]]


def going(nav: dict | None, moving: bool = False) -> str:
    """Words for the current drive, "" when standing. nav: bridge.navigation_state()."""
    if nav and nav.get("active"):
        label = ((nav.get("goal") or {}).get("label") or "").replace("_", " ").strip()
        if label == "following you":
            return "Following you"
        if label:
            the = "" if label.lower().split()[0] in ("the", "my", "a", "an", "your", "you") or label[:1].isupper() else "the "
            return f"Going to {the}{label}"
        return "On my way"
    return "Moving" if moving else ""


def music(text: str) -> dict | None:
    """/audio/music_state -> what to show, None when nothing plays."""
    try:
        m = json.loads(text)
    except ValueError:
        return None
    return {"title": str(m.get("title") or "Music")[:80], "paused": bool(m.get("paused"))} \
        if m.get("playing") or m.get("paused") else None


def places() -> list[str]:
    try:
        with open(state_path("locations.json")) as f:
            found = json.load(f)
        return sorted(str(k).replace("_", " ") for k in found
                      if not str(k).startswith("_") and k != "current_location")[:9]
    except (OSError, ValueError, TypeError):
        return []


class Controls:
    """Buttons of the strip and the menu. True = it was one of ours and is done."""

    def __init__(self, stop: Callable[[str], None], music_cmd: Callable[[str], None], alarms_path=None):
        self._stop, self._music, self._alarms = stop, music_cmd, alarms_path

    def tap(self, action: str, value: str) -> bool:
        if action == "stop":
            self._stop(STOP)
        elif action == "music" and value in ("pause", "resume", "next", "stop"):
            self._music(json.dumps({"id": None, "op": value}))
        elif action == "timer" and value.isdigit() and 0 < int(value) <= 180:
            alarms.add("timer", time.time() + 60 * int(value), path=self._alarms)
        elif action == "untimer":
            alarms.remove(value, path=self._alarms)
        else:
            return action in ("music", "timer")          # ours, but nonsense: ignored
        return True
