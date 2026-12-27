"""What the model sees: six short tools. Numbers, not ids, so it has nothing to invent."""
from __future__ import annotations

import logging
import os
import threading
import time
from typing import Annotated, Literal

from langchain_core.messages import HumanMessage
from langchain_core.tools import tool
from langgraph.prebuilt import InjectedState

from .. import confirm, screen
from ..services import permissions
from ..services.config import state_path
from ..utils import addressing
from ..utils.history import is_camera_frame
from . import gate
from .base import Address, Dish, FoodError, FoodProvider, Line, OrderUncertain

logger = logging.getLogger(__name__)

SHOWN = 5                       # dishes read out per search
MAX_EACH = 10
UNCERTAIN_S = 1800.0            # after an unclear order, no new one for this long
KIND = "food_order"             # its name on the confirmation desk (confirm.py)


def _swiggy() -> FoodProvider:
    from .swiggy import Swiggy
    return Swiggy()


PROVIDERS = {"swiggy": _swiggy}


class Session:
    """The one order being put together (one household, one cart)."""

    def __init__(self, provider: FoodProvider):
        self.provider = provider
        self.lock = threading.RLock()
        self.address: Address | None = None
        self.shown: list[Dish] = []
        self.lines: list[Line] = []

    @property
    def review(self) -> gate.Review | None:
        """The order read out and still waiting for an answer (it outlives a restart)."""
        q = confirm.desk().pending(KIND)
        return gate.Review(q[1]["fingerprint"], q[1]["turn"], q[1]["at"]) if q else None

    def drop_review(self):
        confirm.desk().cancel(KIND)

    def forget_order(self):
        self.lines = []
        self.drop_review()


# Written BEFORE an order is sent and removed only by a clear answer, so a power cut in
# between also counts as "unclear". On disk: a restart must not allow a second order.
def _uncertain_file() -> str:
    return state_path("food_unclear")


def _unclear() -> bool:
    try:
        return time.time() - os.path.getmtime(_uncertain_file()) < UNCERTAIN_S
    except OSError:
        return False


def _set_unclear(on: bool) -> None:
    if on:
        os.makedirs(state_path(), exist_ok=True)
        with open(_uncertain_file(), "w") as f:
            f.write("an order was sent and not answered yet")
            f.flush()
            os.fsync(f.fileno())
        return
    try:
        os.remove(_uncertain_file())
    except FileNotFoundError:
        pass


_session: Session | None = None


def session() -> Session:
    global _session
    if _session is None:
        _session = Session(PROVIDERS[os.environ.get("LANGROBO_FOOD_PROVIDER", "swiggy")]())
    return _session


def real_orders() -> bool:
    return os.environ.get("LANGROBO_FOOD_ORDERS", "0").strip() == "1"


def limit(provider: FoodProvider) -> float:
    try:
        own = float(os.environ.get("LANGROBO_FOOD_MAX_RUPEES", provider.max_total))
    except ValueError:
        own = provider.max_total
    return min(own, provider.max_total)


def _user_turn(state) -> tuple[str, str]:
    """(which user message this is, its words)."""
    for m in reversed((state or {}).get("messages") or []):
        if isinstance(m, HumanMessage) and not is_camera_frame(m):
            text = m.content if isinstance(m.content, str) else str(m.content)
            return str(m.id or text), text
    return "", ""


def _refused(state) -> str | None:
    if addressing.not_addressed(state):
        return addressing.refusal("ordered or changed")
    role = (state or {}).get("sender_role") or permissions.VOICE_ROLE
    if not permissions.has_capability(role, permissions.CAP_ORDER):
        return "Refused: only the owner may order food. Say so politely."
    return None


def _safely(fn):
    """A food problem is a sentence for the user, never a crash."""
    try:
        with session().lock:
            return fn(session())
    except FoodError as e:
        return f"It did not work: {e} Tell the user honestly."
    except Exception as e:
        logger.exception("food tool failed: %s", type(e).__name__)
        return "It did not work: something went wrong with food ordering. Tell the user honestly."


def _address(s: Session) -> Address | str:
    if s.address:
        return s.address
    found, certain = s.provider.addresses()
    if not found:
        return f"No delivery address is saved. Tell the user to add one in the {s.provider.name} app."
    s.address = next((a for a in found if a.id == certain), None)
    if s.address:
        return s.address
    return ("Ask which address to deliver to: " + ", ".join(a.label for a in found)
            + ". Then call delivery_address.")


def _show(s: Session, card: dict, **more) -> None:
    screen.show({**card, "credit": s.provider.credit}, **more)


def _rupees(x: float | None) -> str:
    return "price not shown" if x is None else f"{x:.0f} rupees"


@tool
def find_food(query: str, state: Annotated[dict, InjectedState], veg_only: bool = False) -> str:
    """Find dishes to order. query: the dish, with the restaurant if they named one
    ("chicken biryani", "margherita pizza dominos"). veg_only: they asked for vegetarian."""
    def run(s: Session):
        no = _refused(state)
        if no:
            return no
        where = _address(s)
        if isinstance(where, str):
            return where
        s.shown = s.provider.search(where.id, query, veg_only)[:SHOWN]
        if not s.shown:
            return f"Nothing found for {query!r}. Ask for another dish."
        _show(s, {"kind": "dishes", "title": "Choose a dish", "items": [
            {"number": n, "name": d.name, "price": d.price, "restaurant": d.restaurant, "rating": d.rating,
             "veg": bool(d.veg), "image": d.image} for n, d in enumerate(s.shown, 1)]})
        rows = [f"{n}. {d.name}, {_rupees(d.price)}, {d.restaurant}"
                + (f", rated {d.rating}" if d.rating else "") + (", vegetarian" if d.veg else "")
                for n, d in enumerate(s.shown, 1)]
        return "\n".join(rows) + "\nOffer the best two or three in one sentence and ask which one."
    return _safely(run)


@tool
def delivery_address(which: str, state: Annotated[dict, InjectedState]) -> str:
    """Choose where to deliver, by its saved name ("home", "work"). Clears nothing in the cart."""
    def run(s: Session):
        no = _refused(state)
        if no:
            return no
        found, _ = s.provider.addresses()
        w = which.strip().lower()
        hits = [a for a in found if w and w == a.label.lower()] or \
               [a for a in found if w and (w in a.label.lower() or w in a.line.lower())]
        if len(hits) != 1:
            return "Not clear which one. The saved addresses are: " + ", ".join(a.label for a in found) + "."
        s.address, s.shown = hits[0], []
        s.drop_review()
        return f"Delivering to {hits[0].label}. Search again: what is available depends on the address."
    return _safely(run)


def _choose(s: Session, dish: Dish, options: str, number: int) -> tuple | str:
    """The (group, option) ids the words pick, or the question to ask."""
    words, chosen = (options or "").lower(), []
    for g in dish.groups:
        if not g.options:
            return f"{dish.name} has no {g.name or 'size'} in stock."
        hits = [o for o in g.options if o.name and o.name.lower() in words]
        hits = [o for o in hits if not any(o is not p and o.name.lower() in p.name.lower() for p in hits)]
        if len(hits) != 1 and len(g.options) > 1:
            _show(s, {"kind": "choice", "title": (g.name or "size").capitalize(), "number": number,
                         "picked": options or "", "text": dish.name,
                         "items": [{"name": o.name, "price": o.price} for o in g.options]})
            return (f"Nothing added yet. Ask which {g.name or 'size'} of {dish.name}: "
                    + ", ".join(f"{o.name} ({_rupees(o.price)})" for o in g.options)
                    + ". Then call change_order again with it in options.")
        chosen.append((g.id, (hits or g.options)[0].id))
    return tuple(chosen)


@tool
def change_order(action: Literal["add", "remove", "clear"], state: Annotated[dict, InjectedState],
                 number: int = 0, quantity: int = 1, options: str = "",
                 replace_cart: bool = False) -> str:
    """Change the order. add: dish `number` from the last find_food, `quantity` of it
    (this sets how many, it does not add up). remove: that dish. clear: everything.
    options: size or variant in the user's words ("half", "large, thin crust").
    replace_cart: true only after the user agreed to throw away what is in the cart."""
    def run(s: Session):
        no = _refused(state)
        if no:
            return no
        where = _address(s)
        if isinstance(where, str):
            return where
        s.drop_review()
        if action == "clear":
            s.provider.set_cart(where.id, [])
            s.forget_order()
            screen.show(None)
            return "The cart is empty now."
        if not 1 <= number <= len(s.shown):
            return "No dish has that number. Call find_food first."
        dish = s.shown[number - 1]
        others = [l for l in s.lines if l.dish.id != dish.id]
        if action == "remove":
            if len(others) == len(s.lines):
                return f"{dish.name} is not in the order."
            lines = others
        else:
            if not 1 <= quantity <= MAX_EACH:
                return f"Quantity must be 1 to {MAX_EACH}. Ask how many."
            if dish.has_options:         # the full choices come only from inside its restaurant
                full = s.provider.search(where.id, dish.name, restaurant_id=dish.restaurant_id)
                dish = next((d for d in full if d.id == dish.id), dish)
                if not dish.groups:
                    return f"The choices for {dish.name} could not be read. Offer another dish."
            if dish.needs_addon:
                return (f"{dish.name} needs extra choices I can't make by voice. Offer another dish, "
                        f"or the {s.provider.name} app.")
            chosen = _choose(s, dish, options, number)
            if isinstance(chosen, str):
                return chosen
            now = s.provider.cart(where.id)
            ours = {l.dish.id for l in s.lines}
            foreign = [l.name for l in now.lines if l.dish_id not in ours]
            other_place = bool(s.lines) and s.lines[0].dish.restaurant_id != dish.restaurant_id
            if (foreign or other_place) and not replace_cart:
                _show(s, {"kind": "replace", "title": "Start a new order?", "number": number, "picked": options or "",
                          "text": f"Your cart has {', '.join(l.name for l in now.lines)} from "
                                  f"{now.restaurant or 'another restaurant'}."})
                return (f"Nothing changed. The cart already has {', '.join(l.name for l in now.lines)} from "
                        f"{now.restaurant or 'another restaurant'}. Ask if it may be replaced; if yes, call "
                        "again with replace_cart=true.")
            lines = ([] if foreign or other_place else others) + [Line(dish, quantity, chosen)]
        s.provider.set_cart(where.id, lines)
        s.lines = lines
        _show(s, {"kind": "added", "title": "Your order", "text": lines[0].dish.restaurant, "items": [
            {"name": l.title, "quantity": l.quantity} for l in lines]} if lines else None)
        return ("Changed. Ask if they want anything else; when they are done, call review_order."
                if lines else "The cart is empty now.")
    return _safely(run)


@tool
def review_order(state: Annotated[dict, InjectedState]) -> str:
    """Read back the real cart, address and total before ordering. Always before place_order."""
    def run(s: Session):
        no = _refused(state)
        if no:
            return no
        where = _address(s)
        if isinstance(where, str):
            return where
        cart = s.provider.cart(where.id)
        s.drop_review()
        if not cart.lines:
            return "The cart is empty."
        gone = [l.name for l in cart.lines if not l.in_stock]
        if gone:
            return f"Out of stock: {', '.join(gone)}. Ask what to do."
        top = limit(s.provider)
        if cart.to_pay > top:
            return f"The total is {_rupees(cart.to_pay)}, over the limit of {top:.0f}. Ask what to remove."
        if not gate.cash_method(cart.payment_methods):
            return f"Pay on delivery is not offered for this order. They can finish it in the {s.provider.name} app."
        items = ", ".join(f"{l.quantity} {l.name}" for l in cart.lines)
        # The street address stays out of the conversation (and of LangSmith) when its name says enough.
        to = where.label if where.label.lower() in ("home", "work", "office") or not where.line else f"{where.label}, {where.line[:60]}"
        said = f"{items} from {cart.restaurant or 'the restaurant'}, to {to}"
        token = confirm.desk().open(KIND, {
            "fingerprint": gate.fingerprint(cart, where.id), "turn": _user_turn(state)[0], "at": time.time(),
            "address": [where.id, where.label], "text": f"{said}. Total {_rupees(cart.to_pay)}, pay on delivery."})
        _show(s, {"kind": "order", "title": "Confirm your order", "restaurant": cart.restaurant or "the restaurant",
                     "address": where.label, "total": cart.to_pay, "token": token,
                     "text": f"{cart.restaurant or 'The restaurant'} to {where.label}. Pay on delivery.", "items": [
                         {"name": l.name, "quantity": l.quantity, "total": l.total} for l in cart.lines]},
                    seconds=gate.REVIEW_VALID_S)
        return (f"{said}. Total "
                f"{_rupees(cart.to_pay)}, pay on delivery. Read ALL of this to the user, then ask them to say "
                f'"{gate.SAY}". Do not call place_order now.')
    return _safely(run)


@tool
def place_order(state: Annotated[dict, InjectedState]) -> str:
    """Place the order, ONLY after review_order was read out and the user then said "confirm order"."""
    def run(s: Session):
        no = _refused(state)
        if no:
            return no
        if _unclear():
            return (f"NOT ordered: the last order had no clear answer. Ask the user to check the "
                    f"{s.provider.name} app first.")
        waiting = confirm.desk().pending(KIND)
        if waiting:                          # exactly the address that was read out
            s.address = s.address or Address(waiting[1]["address"][0], waiting[1]["address"][1], "")
        where = _address(s)
        if isinstance(where, str):
            return where
        turn, said = _user_turn(state)
        cart = s.provider.cart(where.id)
        no = gate.refusal(s.review, cart, where.id, turn, said, limit(s.provider))
        if no:
            return no
        method = gate.cash_method(cart.payment_methods)
        if not method:
            return "NOT ordered: pay on delivery is not offered any more. Tell the user."
        screen.show(None)
        done = confirm.desk().answer(waiting[0], True, (state or {}).get("channel") or "voice",
                                     method=method, items=len(cart.lines), total=cart.to_pay)
        return done or "NOT ordered: that order was already answered."
    return _safely(run)


def _unclear_words(s: Session) -> str:
    screen.feel("worried")
    return (f"NO CLEAR ANSWER: the order may or may not be placed. Do not try again. Ask the user to "
            f"check the {s.provider.name} app.")


def _order_now(request: dict, answer: dict) -> str:
    """Runs once per confirmation (confirm.py), after gate.py agreed."""
    s = session()
    if not real_orders():
        return "PRACTICE ONLY: nothing was ordered, real orders are switched off. Tell the user exactly that."
    logger.info("AUDIT food order attempt by=%s items=%s total=%.0f", answer["by"], answer["items"], answer["total"])
    _set_unclear(True)
    try:
        placed = s.provider.place(request["address"][0], answer["method"])
    except OrderUncertain:
        logger.warning("AUDIT food order outcome=uncertain")
        return _unclear_words(s)
    except FoodError:
        _set_unclear(False)                  # refused in so many words: nothing was placed
        raise
    except Exception as e:                   # an answer we could not read may still be a placed order
        logger.exception("AUDIT food order outcome=uncertain (%s)", type(e).__name__)
        return _unclear_words(s)
    _set_unclear(False)
    s.lines = []
    logger.info("AUDIT food order outcome=placed")
    screen.feel("happy", 6)
    _show(s, {"kind": "notice", "title": "Order placed", "text": ". ".join(
        x for x in (placed.restaurant, placed.eta and f"Arriving in {placed.eta}") if x)})
    return (f"{s.provider.name} order placed successfully"
            + (f", {placed.restaurant}" if placed.restaurant else "")
            + (f", arriving in {placed.eta}" if placed.eta else "")
            + ". They can pay in the app or on delivery.")


confirm.HANDLERS[KIND] = _order_now


@tool
def order_status(state: Annotated[dict, InjectedState]) -> str:
    """Where the food ordered earlier is now, and when it arrives."""
    def run(s: Session):
        no = _refused(state)
        if no:
            return no
        orders = s.provider.active_orders()
        if not orders:
            return "No order is on the way right now."
        return " ".join(f"{o.restaurant}: {o.status}" + (f", {o.eta}" if o.eta else "") + "." for o in orders)
    return _safely(run)


FOOD_TOOLS = [find_food, delivery_address, change_order, review_order, place_order, order_status]
