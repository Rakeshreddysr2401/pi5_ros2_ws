"""What KINO is doing right now, in two or three words, from LangGraph's own stream.

`follow` sits around graph.stream(..., stream_mode=["values", "custom"]):
  values   after every step: a tool call in it says what comes next ("Searching the web")
  custom   what a tool reports while it runs: progress("Looking around, 2 of 4")
It passes the "values" events on unchanged, so the turn's code does not know about it.
No model call, nothing in the prompts, and a tool that reports nothing works as before.

A custom event {"type": "ui", ...} is a LangGraph UI message (screen/ui.py show): it goes to show_ui.
A question the turn waits on (tools/ask.py ask_user) ends the stream with "__interrupt__": the turn's
runner shows it; this module passes it on like any other event.
"""
from __future__ import annotations

from typing import Callable, Iterable, Iterator

DOING = {
    "tavily_search": "Searching the web", "web_search": "Searching the web",
    "look": "Looking", "look_toward": "Turning to look", "locate_object": "Looking for {description}",
    "scan_surroundings": "Looking around", "approach_described_object": "Looking for {description}",
    "last_seen": "Remembering", "ask_photos": "Going through my photos", "memory": "Remembering",
    "music": "Finding music", "send_telegram_message": "Sending a message", "send_telegram_photo": "Sending a photo",
    "find_food": "Finding {query}", "change_order": "Updating the order", "review_order": "Checking the order",
    "place_order": "Placing the order", "order_status": "Checking the order", "get_robot_status": "Checking myself",
    "household_list": "Checking the list", "reminders": "Checking the timers", "set_reminder": "Setting it",
    "list_saved_locations": "Checking my places", "save_location": "Saving this place",
}
PASSED = {"navigate": "Planning the way", "local_agent": "Looking with my camera", "food": "Opening the food menu"}


def doing(message) -> str:
    """Words for the tool this message calls, "" when there is nothing worth saying."""
    for call in getattr(message, "tool_calls", None) or []:
        if call.get("name") == "handover":              # another part of the brain takes over
            words = PASSED.get((call.get("args") or {}).get("next_agent"), "")
            if words:
                return words
            continue
        words = DOING.get(call.get("name"), "")
        if "{" in words:
            what = str(next((v for k, v in (call.get("args") or {}).items() if k in words), "") or "").strip()
            words = words.split("{")[0] + (what if 0 < len(what) <= 28 else "it")
        if words:
            return words
    return ""


def progress(text: str) -> None:
    """For a tool: say how far it is. Outside a graph (a tap, a test, a thread) it does nothing."""
    try:
        from langgraph.config import get_stream_writer
        get_stream_writer()({"step": text})
    except Exception:
        pass


def follow(stream: Iterable, show: Callable[[str], None], show_ui: Callable[[dict], None] | None = None) -> Iterator:
    """show: the step words; show_ui: a UI message (screen/ui.py) -- the screen by default, nothing for a turn
    that is not in the room (Telegram)."""
    if show_ui is None:
        from .state import SCREEN
        show_ui = SCREEN.ui
    for mode, event in stream:
        if mode == "custom":
            if isinstance(event, dict) and event.get("type") == "ui":
                show_ui(event)
            elif isinstance(event, dict) and event.get("step"):
                show(str(event["step"]))
            continue
        words = doing((event.get("messages") or [None])[-1])
        if words:
            show(words)
        yield event
