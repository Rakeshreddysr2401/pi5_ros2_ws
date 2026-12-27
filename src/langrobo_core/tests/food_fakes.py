"""A pretend delivery company for the tests and scripts/food_eval.py. No network, no money."""
from langrobo_core.food.base import (Active, Address, Cart, CartLine, Dish, Option, OptionGroup, Placed)

SIZES = (OptionGroup("g1", "size", (Option("v1", "Half", 189), Option("v2", "Full", 289))),)
MENU = [
    Dish("d1", "Chicken Biryani", "r1", "Paradise", 289, False, "4.4", SIZES, True, option_format="variantsV2"),
    Dish("d2", "Veg Biryani", "r1", "Paradise", 229, True, "4.2"),
    Dish("d3", "Margherita Pizza", "r2", "Dominos", 199, True, "4.1"),
    Dish("d4", "Party Pack Biryani", "r1", "Paradise", 1500, False, "4.0"),
]


class FakeFood:
    name, max_total, credit = "Swiggy", 1000.0, "Powered by Swiggy"

    def __init__(self, homes=1):
        self.homes = [Address("a1", "Home", "12 Lake Road"), Address("a2", "Work", "Tower 3")][:homes]
        self.lines, self.placed, self.fail, self.extra = [], [], None, 0
        self.methods = ("Cash", "UPI")

    def addresses(self):
        return self.homes, (self.homes[0].id if len(self.homes) == 1 else None)

    def search(self, address_id, query, veg_only=False, restaurant_id=""):
        q = query.lower()
        return [d for d in MENU if any(w in d.name.lower() for w in q.split()) and (d.veg or not veg_only)
                and (not restaurant_id or d.restaurant_id == restaurant_id)]

    def set_cart(self, address_id, lines):
        self.lines = list(lines)

    def cart(self, address_id):
        rows = tuple(CartLine(l.dish.id, l.dish.name + self._size(l), l.quantity, l.quantity * self._price(l)) for l in self.lines)
        total = sum(r.total for r in rows)
        return Cart(self.lines[0].dish.restaurant if rows else "", rows,
                    total + 40 + self.extra if rows else 0, self.methods)

    @staticmethod
    def _size(line):
        ids = {o for _, o in line.chosen}
        names = [o.name for g in line.dish.groups for o in g.options if o.id in ids]
        return f" ({', '.join(names)})" if names else ""

    @staticmethod
    def _price(line):
        ids = {o for _, o in line.chosen}
        return next((o.price for g in line.dish.groups for o in g.options if o.id in ids), line.dish.price)

    def place(self, address_id, payment_method):
        self.placed.append(payment_method)
        if self.fail:
            raise self.fail
        return Placed("o1", self.lines[0].dish.restaurant, self.cart(address_id).to_pay, "30 minutes")

    def active_orders(self):
        return [Active("Paradise", "on the way", "12 minutes")] if self.placed else []
