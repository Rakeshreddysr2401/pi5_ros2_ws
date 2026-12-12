"""Robot introspection — the clock and the hardware state. Pure zone."""

import math
import time
from datetime import datetime, timedelta

from ..utils.clock_stamp import spoken_time

from langchain_core.tools import tool

from . import _bridge


# A tool rather than a line in the system prompt, on purpose: a clock baked
# into a prompt changes every minute, which changes the cached prefix, which
# re-prefills ~2k tokens on every minute tick (~20s on the 12B model). See
# prompts.py's header. Since 2026-10-04 the time also rides on every user turn
# (utils/clock_stamp.py), so this is the fallback for unstamped turns. That reasoning lives HERE, in a comment — a tool's
# docstring is prompt text, shipped to the model on every single turn, so it
# gets the instruction and nothing else.
@tool
def get_current_time(minutes_from_now: float = 0) -> str:
    """The date and time. The time NOW is already stamped on the user's message
    ([Time now: ...]): call this only without a stamp, OR for a time in the
    future/past ("what time will it be in 20 minutes / after five minutes / in two
    hours?") with
    minutes_from_now=20 / 120 (negative = ago). Never add up clock times yourself."""
    now = datetime.now() + timedelta(minutes=float(minutes_from_now or 0))
    when = now.strftime("%A, %B %d, %Y at %I:%M %p").replace(" 0", " ")
    if minutes_from_now:
        # live 2026-12-13: asked "the time after five minutes" at 4:30, Gemma
        # answered "half past four"; 1 in 3 such sums came out wrong.
        m = float(minutes_from_now)
        if m < 0:
            return f"{-m:g} minutes ago it was {when} (say: {spoken_time(now)})."
        return f"In {m:g} minutes it will be {when} (say: {spoken_time(now)})."
    return when


# Reports only what this machine can actually observe. There is no battery
# reading: nothing on the rover publishes one (the ESP32 firmware has three
# subscriptions and none of them are power). The old version called a
# /robot/get_status service that no node provides, so it timed out on every
# call and answered "operational" regardless — which is worse than silence.
#
# Where the robot is and whether it is still driving come from the bridge, not
# from the conversation: on 2026-10-04 "where are you now?" got "1.5 m from the
# door" -- the drive's opening line -- after it had arrived, and "check your
# location again" got a STOP, because nothing could answer the question.
@tool
def get_robot_status() -> str:
    """Where the robot is right now, whether it is still driving (and to where,
    how far to go) or how its last drive ended, and whether the camera works.
    Use for "where are you?", "did you get there?", "are you still going?",
    "how are you doing?". It is the only true answer to those -- never answer
    them from earlier messages."""
    bridge = _bridge.get()
    parts = []

    pose = bridge.get_current_pose()
    if pose:
        # The distance in words: given only x/y, the model read "x=0.42,
        # y=0.10" plus "no drive asked" as "I'm where I started" (live test
        # 2026-10-04) -- the rover had been moved by other means.
        parts.append(f"I'm at x={pose[0]:.2f} m, y={pose[1]:.2f} m, facing "
                     f"{pose[2]:.0f} deg -- {math.hypot(pose[0], pose[1]):.2f} m from "
                     f"where I started this session")
    else:
        parts.append("I don't know where I am right now (no pose)")
    from .approach import search_status   # approach imports this module's siblings
    searching = search_status()
    if searching:
        parts.append(f"I'm {searching}")
    parts.append(_drive_status(bridge.navigation_state(), pose))

    age = bridge.frame_age()
    if age is None:
        parts.append("my camera hasn't sent a frame at all")
    elif age > 10.0:
        parts.append(f"my camera feed is stale ({age:.0f} seconds old)")
    else:
        parts.append("my camera feed is live")

    return "Status: " + "; ".join(parts) + "."


def _drive_status(nav: dict, pose: tuple | None) -> str:
    goal, last = nav.get("goal") or {}, nav.get("last")
    if nav.get("active"):
        where = f"'{goal['label']}'" if goal.get("label") else "a goal"
        togo = ""
        if pose and goal.get("x") is not None:   # a follow has no fixed goal
            togo = f", {math.hypot(goal['x'] - pose[0], goal['y'] - pose[1]):.1f} m to go"
        mins = (time.time() - goal.get("since", time.time())) / 60.0
        return f"I'm still driving to {where} ({mins:.0f} min so far{togo})"
    if not last:
        return "nobody has sent me on a drive this session"
    where = f" to '{last['label']}'" if last.get("label") else ""
    ago = _ago(time.time() - last["at"])
    if last["success"]:
        return f"I'm not driving; my last drive{where} ARRIVED {ago}"
    return f"I'm not driving; my last drive{where} FAILED {ago}: {last['message']}"


def _ago(secs: float) -> str:
    return f"{secs:.0f} s ago" if secs < 90 else f"{secs / 60:.0f} min ago"
