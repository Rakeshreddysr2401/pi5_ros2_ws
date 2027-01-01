"""Greeter -- KINO says hi when a family member walks up (owner, 2027-01-01).

    Jetson face_id ──/vision/face_event {"event": "arrived", "name"}──▶ agent_node ──▶ Greeter.decide()
                                                                          └─▶ "Good morning, Rakhi!" (TTS)

The Jetson only says WHO appeared (once per ARRIVE_GAP_S there). Here: WHETHER to say hi and HOW --
  - not the same person again within GREET_COOLDOWN_S (default 3 h): a hello, not a doorbell;
  - only between LANGROBO_GREET_HOURS (default 7-22): nobody is greeted at 2 am on the way to water;
  - never a guest: strangers are not greeted by a camera;
  - by nickname when there is one (people.json, set by remember_face or here).

people.json (state dir, next to memory.db): {"Rakesh": {"nickname": "Rakhi", "note": "owner and boss of KINO"}}.
Pure: no ROS. agent_node calls decide() and speaks the line when the robot is not mid-turn.
"""

from __future__ import annotations

import json
import os
import random
import threading
import time
from datetime import datetime

from .config import state_path

GREET_COOLDOWN_S = float(os.environ.get("LANGROBO_GREET_COOLDOWN_S", str(3 * 3600)))
_lock = threading.Lock()


def _path() -> str:
    return state_path("people.json")


def _load() -> dict:
    try:
        with open(_path()) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(data: dict) -> None:
    path = _path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=1, sort_keys=True)
    os.replace(tmp, path)


def _key(data: dict, name: str) -> str | None:
    low = (name or "").strip().lower()
    return next((k for k in data if k.lower() == low), None)


def person(name: str) -> dict:
    """{"nickname", "note"} for a name (any case), {} when none."""
    with _lock:
        data = _load()
        k = _key(data, name)
        return dict(data[k]) if k else {}


def nickname(name: str) -> str:
    return person(name).get("nickname") or ""


def call_name(name: str) -> str:
    """What to call them: the nickname, else the name."""
    return nickname(name) or name


def set_person(name: str, nickname: str | None = None, note: str | None = None) -> None:
    name = " ".join((name or "").split())
    if not name:
        return
    with _lock:
        data = _load()
        k = _key(data, name) or name
        entry = data.get(k, {})
        if nickname is not None:
            entry["nickname"] = " ".join(nickname.split())
        if note is not None:
            entry["note"] = " ".join(note.split())
        data[k] = {f: v for f, v in entry.items() if v}
        _save(data)


def forget_person(name: str) -> None:
    with _lock:
        data = _load()
        k = _key(data, name)
        if k:
            del data[k]
            _save(data)


def describe(name: str) -> str:
    """'Rakesh (call them Rakhi; owner and boss of KINO)' for a tool answer."""
    with _lock:
        data = _load()
        k = _key(data, name)
    p, name = (data[k], k) if k else ({}, name)
    extra = "; ".join(x for x in (f"call them {p['nickname']}" if p.get("nickname") else "",
                                  p.get("note", "")) if x)
    return f"{name} ({extra})" if extra else name


def _hours() -> tuple[int, int]:
    try:
        a, b = (int(x) for x in os.environ.get("LANGROBO_GREET_HOURS", "7-22").split("-"))
        return a, b
    except ValueError:
        return 7, 22


def line(name: str, now: datetime | None = None, rng: random.Random | None = None) -> str:
    """The greeting itself, by time of day, in the robot's own short style."""
    now = now or datetime.now()
    rng = rng or random
    who = call_name(name)
    h = now.hour
    part = "Good morning" if 5 <= h < 12 else "Good afternoon" if h < 17 else "Good evening"
    return rng.choice([f"{part}, {who}!", f"Hi {who}!", f"Hey {who}, good to see you!",
                       f"Hello {who}!"])


class Greeter:
    def __init__(self, cooldown_s: float = GREET_COOLDOWN_S):
        self.cooldown_s = cooldown_s
        self.last = {}                      # name (lower) -> time greeted

    def decide(self, event: dict, now: float | None = None,
               clock: datetime | None = None) -> str | None:
        """The line to say for this face event, or None (and why is not needed: it is silent)."""
        now = time.time() if now is None else now
        clock = clock or datetime.fromtimestamp(now)
        name = str((event or {}).get("name") or "").strip()
        if (event or {}).get("event") != "arrived" or not name or name.lower() == "guest":
            return None
        a, b = _hours()
        if not (a <= clock.hour < b):
            return None
        if now - self.last.get(name.lower(), -1e12) < self.cooldown_s:
            return None
        self.last[name.lower()] = now
        return line(name, clock)
