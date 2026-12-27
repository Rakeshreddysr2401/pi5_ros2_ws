"""Plain food types and the provider contract. Pure: no network, no model."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


class FoodError(Exception):
    """Something the user can be told in one sentence."""


class LoginNeeded(FoodError):
    """No login, or it has expired and could not be renewed."""


class OrderUncertain(FoodError):
    """The order call gave no clear answer: it may or may not have gone through."""


@dataclass(frozen=True)
class Option:                      # one choice in a group: "Half", "Large"
    id: str
    name: str
    price: float | None = None
    default: bool = False


@dataclass(frozen=True)
class OptionGroup:
    id: str
    name: str
    options: tuple[Option, ...]


@dataclass(frozen=True)
class Dish:
    id: str
    name: str
    restaurant_id: str
    restaurant: str
    price: float | None = None
    veg: bool | None = None
    rating: str = ""
    groups: tuple[OptionGroup, ...] = ()
    has_options: bool = False
    needs_addon: bool = False      # a compulsory add-on: not supported by voice
    image: str = ""                # https picture, for the screen
    option_format: str = ""        # the provider's own marker, passed back untouched


@dataclass(frozen=True)
class Line:                        # what we ASK for
    dish: Dish
    quantity: int
    chosen: tuple[tuple[str, str], ...] = ()       # (group id, option id)

    @property
    def title(self) -> str:        # "Chicken Biryani (Full)"
        ids = set(self.chosen)
        names = [o.name for g in self.dish.groups for o in g.options if (g.id, o.id) in ids]
        return self.dish.name + (f" ({', '.join(names)})" if names else "")


@dataclass(frozen=True)
class CartLine:                    # what the provider SAYS is in the cart
    dish_id: str
    name: str
    quantity: int
    total: float
    in_stock: bool = True


@dataclass(frozen=True)
class Cart:
    restaurant: str = ""
    lines: tuple[CartLine, ...] = ()
    to_pay: float = 0.0
    payment_methods: tuple[str, ...] = ()


@dataclass(frozen=True)
class Address:
    id: str
    label: str                     # "Home"
    line: str = field(repr=False, default="")      # never in a log by accident


@dataclass(frozen=True)
class Placed:
    order_id: str
    restaurant: str
    total: float
    eta: str = ""


@dataclass(frozen=True)
class Active:
    restaurant: str
    status: str
    eta: str = ""


class FoodProvider(Protocol):
    name: str
    max_total: float
    credit: str                    # shown with its content on the screen, "" = none

    def addresses(self) -> tuple[list[Address], str | None]: ...      # all, the certain default
    def search(self, address_id: str, query: str, veg_only: bool = False,
               restaurant_id: str = "") -> list[Dish]: ...
    def set_cart(self, address_id: str, lines: list[Line]) -> None: ...   # absolute, [] = empty
    def cart(self, address_id: str) -> Cart: ...
    def place(self, address_id: str, payment_method: str) -> Placed: ...  # NEVER retried
    def active_orders(self) -> list[Active]: ...
