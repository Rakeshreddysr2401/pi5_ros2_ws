"""Taps on the food cards. The same tools and the same gate as speech, without the model (instant)."""
from __future__ import annotations

import json
import re
import uuid

from langchain_core.messages import HumanMessage

from .. import confirm, screen
from . import gate, tools


def _state(words: str, sender=None) -> dict:
    # a tap is its own user turn; the screen is in the room, so it acts with the voice role
    return {"messages": [HumanMessage(words, id=f"tap-{uuid.uuid4().hex}")],
            "channel": "telegram" if sender else "screen", **({"sender_role": sender.role} if sender else {})}


def _spoken(result: str) -> str:
    """The part of a tool's answer meant for the person, not the notes to the model."""
    if result.startswith("PRACTICE"):
        return "That was only practice. Nothing was ordered."
    if result.startswith("NO CLEAR"):
        return "I got no clear answer, so the order may or may not be placed. Please check the app."
    result = result.removeprefix("NOT ordered: ").replace("They can pay", "You can pay")
    result = result[:1].upper() + result[1:]
    keep = [s for s in re.split(r"(?<=[.!?])\s+", result) if not re.match(
        r"(Ask|Tell|Offer|Call|Read|Then|Do not|Say)\b|.*\b(call|change_order|find_food|review_order)\b", s)]
    return " ".join(keep).strip()


def tap(action: str, value: str = "", sender=None) -> tuple[str, str]:
    """sender: the TelegramMember who pressed a button there; None = the screen.
    Returns (what the user did, in words, for the history; what KINO says)."""
    s = tools.session()
    with s.lock:
        if action == "find":
            out = tools.find_food.func(query=value, state=_state(value))
            return f"I am looking for {value}.", "Which one would you like?" if s.shown else _spoken(out)
        if action in ("add", "choose", "replace"):
            number, options = (int(value), "") if action == "add" else json.loads(value)
            name = s.shown[number - 1].name if 0 < number <= len(s.shown) else "that"
            out = tools.change_order.func(action="add", number=number, options=options,
                                          replace_cart=action == "replace", state=_state(name))
            card = screen.SCREEN.now()["card"] or {}
            said = (f"Which {card['title'].lower()}?" if out.startswith("Nothing added yet") else
                    f"{card['text']} Shall I replace it?" if out.startswith("Nothing changed") else
                    f"Added {name}. Anything else?" if out.startswith("Changed") else _spoken(out) or "I need to ask you first.")
            return f"I tapped {name} {options}".strip() + ".", said
        if action == "review":
            out = tools.review_order.func(state=_state("review"))
            return "Show me the order.", ("Here is your order. Tap confirm, or say confirm order." if s.review else _spoken(out))
        if action == "confirm":
            waiting = confirm.desk().pending(tools.KIND)
            if not waiting or value != waiting[0]:          # an old card: not the order read out last
                return "I tapped confirm.", "That order is out of date. Please review it again."
            return "I tapped confirm order.", _spoken(tools.place_order.func(state=_state(gate.SAY, sender)))
        if action == "cancel":
            waiting = confirm.desk().pending(tools.KIND)
            if value and (not waiting or value != waiting[0]):
                return "", "That order is already closed."
            return "Cancel the order.", _spoken(tools.change_order.func(action="clear", state=_state("cancel", sender)))
        if action == "status":
            return "Where is my order?", _spoken(tools.order_status.func(state=_state("status")))
        screen.show(None)
        return "", ""
