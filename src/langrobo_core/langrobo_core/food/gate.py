"""May this order be placed? Decided by code; the model cannot talk its way past it. Pure.

A real order is placed only when ALL hold: the sender may order; the words were
said to the robot; the whole order was read out in an EARLIER turn, not long ago;
the user's words NOW confirm an order; the cart is still exactly what was read out;
the total is within the limit; cash on delivery is offered.

"Yes" alone is not enough. A misheard "Yeah" is common on this microphone
(2026-12-26: 43 % of voice turns not understood), and this one costs money.
"""
from __future__ import annotations

import hashlib
import re
import time
from dataclasses import dataclass

from .base import Cart

REVIEW_VALID_S = 600.0
SAY = "confirm order"

_WORDS = re.compile(r"[a-z']+")
_TAGS = re.compile(r"^(\s*\[[^\]]*\]\s*)+")
_NOT_YET = frozenset("no not don't dont never cancel wait stop change remove instead add but if "
                     "later before unless without".split())
_YES = frozenset("yes yeah yep ok okay please sure".split())


@dataclass(frozen=True)
class Review:
    fingerprint: str
    turn: str
    at: float


def fingerprint(cart: Cart, address_id: str) -> str:
    what = (address_id, cart.restaurant, round(cart.to_pay, 2),
            tuple(sorted((l.dish_id, l.name, l.quantity, round(l.total, 2)) for l in cart.lines)))
    return hashlib.sha256(repr(what).encode()).hexdigest()


def confirms(text: str) -> bool:
    """"confirm order", "yes, place the order". Not "yes", not "don't confirm", not a question."""
    said = _TAGS.sub("", text or "").lower().replace("\u2019", "'")
    words = _WORDS.findall(said)
    if "[system]" in (text or "").lower() or "?" in said or set(words) & _NOT_YET or len(words) > 10:
        return False
    has = set(words)
    return bool("order" in has and (has & {"confirm", "confirmed", "place"} or has & _YES))


def refusal(review: Review | None, cart: Cart, address_id: str, turn: str, said: str,
            limit: float, now: float | None = None) -> str | None:
    """Why this order must not be placed now (words for the model), or None."""
    now = time.time() if now is None else now
    if not cart.lines:
        return "NOT ordered: the cart is empty."
    if review is None or now - review.at > REVIEW_VALID_S:
        return "NOT ordered: the order was not read out just now. Call review_order and read it to the user."
    if review.turn == turn:
        return f'NOT ordered: the user has not answered yet. Read the order out and wait for them to say "{SAY}".'
    if not confirms(said):
        return f'NOT ordered: that was not a clear confirmation. Ask them to say "{SAY}", or what to change.'
    if review.fingerprint != fingerprint(cart, address_id):
        return "NOT ordered: the cart or price changed since it was read out. Call review_order again."
    if any(not l.in_stock for l in cart.lines):
        return "NOT ordered: something in the cart is out of stock. Call review_order again."
    if cart.to_pay <= 0 or cart.to_pay > limit:
        return f"NOT ordered: the total must be at most {limit:.0f} rupees. Ask what to remove."
    return None


def cash_method(methods) -> str | None:
    return next((m for m in methods if re.search(r"\b(cash|cod)\b", m.lower())), None)
