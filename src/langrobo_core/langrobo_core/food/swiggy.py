"""Swiggy Food, over its MCP server -- the only file that knows Swiggy.

Docs: https://mcp.swiggy.com/builders/docs/ (read 2026-12-26). What shaped this:
  * the transport is stateless: one POST per tool call, no session to keep;
  * data is in result.structuredContent, `content` is prose for a model;
  * cart calls set the WHOLE cart, so repeating one is safe;
  * place_food_order is NOT safe to repeat: no clear answer -> the owner checks the app
    (a missing active order is not proof that nothing was placed);
  * access lasts 5 days and is renewed with the refresh token (30 days).
Swiggy's own long tool descriptions never reach the model: food/tools.py has six
short ones. Login: scripts/swiggy_login.py. Never log a token, an address or a phone.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from pathlib import Path

from .base import (Active, Address, Cart, CartLine, Dish, FoodError, Line, LoginNeeded, Option,
                   OptionGroup, OrderUncertain, Placed)

logger = logging.getLogger(__name__)

BASE = os.environ.get("LANGROBO_SWIGGY_URL", "https://mcp.swiggy.com").rstrip("/")
RENEW_BEFORE_S = 24 * 3600.0
LOGIN_HINT = "The Swiggy login is missing or has expired: the owner must run scripts/swiggy_login.py."


def token_path() -> Path:
    return Path(os.environ.get("LANGROBO_SWIGGY_TOKENS") or Path.home() / ".langrobo" / "swiggy.json")


def save_tokens(answer: dict, now: float | None = None) -> None:
    """Keep the login (owner-only file, atomic)."""
    path = token_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"access_token": answer["access_token"], "refresh_token": answer.get("refresh_token", ""),
                   "expires_at": (time.time() if now is None else now) + float(answer.get("expires_in", 0))}, f)
    os.replace(tmp, path)


class _NoAnswer(Exception):
    """The request may have arrived, but no usable answer came back."""


class Swiggy:
    name = "Swiggy"
    credit = "Powered by Swiggy"  # their agreement and brand rules: wherever their content is shown
    max_total = 1000.0            # Swiggy's own cap for this programme

    def __init__(self, client=None):
        self._client = client
        self._lock = threading.Lock()

    # ── login ────────────────────────────────────────────────────────────
    def _http(self):
        if self._client is None:
            import httpx
            self._client = httpx.Client(timeout=20.0)
        return self._client

    def _token(self, renew: bool = False) -> str:
        with self._lock:
            try:
                t = json.loads(token_path().read_text())
            except (OSError, ValueError):
                raise LoginNeeded(LOGIN_HINT) from None
            left = float(t.get("expires_at") or 0) - time.time()
            if (renew or left < RENEW_BEFORE_S) and t.get("refresh_token"):
                try:
                    r = self._http().post(f"{BASE}/auth/token", json={
                        "grant_type": "refresh_token", "refresh_token": t["refresh_token"]})
                    if r.status_code == 200:
                        answer = r.json()
                        save_tokens(answer)
                        return answer["access_token"]
                    logger.warning("swiggy: login renewal refused (%s)", r.status_code)
                except Exception as e:
                    logger.warning("swiggy: login renewal failed (%s)", type(e).__name__)
                if renew:
                    raise LoginNeeded(LOGIN_HINT)
            if left <= 0 or renew:
                raise LoginNeeded(LOGIN_HINT)
            return t["access_token"]

    # ── one tool call ────────────────────────────────────────────────────
    def _call(self, tool: str, args: dict | None = None, retry: bool = True) -> dict:
        """The tool's `data`. Reads and cart calls are tried twice; retry=False never is."""
        token, ref = self._token(), uuid.uuid4().hex[:12]
        for attempt in (1, 2):
            t0 = time.monotonic()
            try:
                r = self._http().post(f"{BASE}/food", headers={
                    "Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream"},
                    json={"jsonrpc": "2.0", "id": ref, "method": "tools/call",
                          "params": {"name": tool, "arguments": args or {}}})
                status = r.status_code
            except Exception as e:
                logger.warning("swiggy %s ref=%s: %s", tool, ref, type(e).__name__)
                if retry and attempt == 1:
                    continue
                raise _NoAnswer("Swiggy did not answer.") from None
            logger.info("swiggy %s ref=%s status=%s ms=%d", tool, ref, status, (time.monotonic() - t0) * 1000)
            if status == 401 and attempt == 1:       # refused before it ran: safe for every tool
                token = self._token(renew=True)
                continue
            if status == 403:                        # the login is fine; a new one alone does not help
                raise FoodError("Swiggy knows the login but does not let this robot in yet.")
            if status in (401, 419):
                raise LoginNeeded(LOGIN_HINT)
            if status == 429:
                raise FoodError("Swiggy is busy. Try again in a minute.")
            if status >= 500:
                if retry and attempt == 1:
                    continue
                raise _NoAnswer("Swiggy had a problem.")
            if status >= 400:
                raise FoodError(f"Swiggy refused the request ({status}).")
            try:
                return _data(r)
            except LoginNeeded:                      # said in the answer instead of the status
                if attempt == 2:
                    raise
                token = self._token(renew=True)
        raise _NoAnswer("Swiggy did not answer.")

    def _ask(self, tool: str, args: dict | None = None) -> dict:
        try:
            return self._call(tool, args)
        except _NoAnswer as e:
            raise FoodError(f"{e} Try again in a moment.") from None

    # ── FoodProvider ─────────────────────────────────────────────────────
    def addresses(self):
        d = self._ask("get_addresses")
        found = [Address(str(a["id"]), a.get("addressTag") or a.get("addressCategory") or "saved address",
                         a.get("addressLine", "")) for a in d.get("addresses") or []]
        return found, (found[0].id if len(found) == 1 else None)

    def search(self, address_id, query, veg_only=False, restaurant_id=""):
        args = {"addressId": address_id, "query": query}
        if veg_only:
            args["vegFilter"] = 1
        if restaurant_id:
            args["restaurantIdOfAddedItem"] = restaurant_id
        items = self._ask("search_menu", args).get("items") or []
        return [d for d in (_dish(i) for i in items) if d]

    def set_cart(self, address_id, lines):
        if not lines:
            self._ask("flush_food_cart")
            return
        d = self._ask("update_food_cart", {
            "restaurantId": lines[0].dish.restaurant_id, "restaurantName": lines[0].dish.restaurant,
            "addressId": address_id, "cartItems": [_cart_item(l) for l in lines]})
        issue = (d.get("data") or d).get("modifier_issue")
        if issue:
            raise FoodError(f"Swiggy could not add that choice: {issue}")

    def cart(self, address_id):
        d = self._ask("get_food_cart", {"addressId": address_id})
        c = d.get("data") or {}
        lines = tuple(CartLine(str(i["menu_item_id"]), _with_choices(i), int(i.get("quantity") or 0),
                               float(i.get("total") or 0), i.get("in_stock") is not False)
                      for i in c.get("items") or [])
        return Cart((c.get("restaurant") or {}).get("name") or "", lines,
                    float((c.get("pricing") or {}).get("to_pay") or 0),
                    tuple(d.get("availablePaymentMethods") or ()))

    def place(self, address_id, payment_method):
        try:
            d = self._call("place_food_order", {"addressId": address_id, "paymentMethod": payment_method},
                           retry=False)
        except _NoAnswer:
            raise OrderUncertain("Swiggy gave no clear answer") from None
        if d.get("status") == "PENDING_PAYMENT" or not d.get("orderId"):
            raise OrderUncertain("Swiggy did not confirm the order")
        return Placed(str(d["orderId"]), d.get("restaurantName") or "", float(d.get("totalAmount") or 0),
                      d.get("estimatedDelivery") or "")

    def active_orders(self):
        return [Active(o.get("title") or "your order", o.get("subtitle") or o.get("orderStatus") or "",
                       o.get("etaText") or "") for o in self._ask("track_food_order").get("orders") or []]


# ── reading Swiggy's answers (pure) ──────────────────────────────────────────
def _data(response) -> dict:
    """The tool's payload from a JSON or event-stream answer; FoodError if it says it failed."""
    body = response.text
    if "text/event-stream" in response.headers.get("content-type", ""):
        chunks = [l[5:].strip() for l in body.splitlines() if l.startswith("data:")]
        body = chunks[-1] if chunks else ""
    try:
        msg = json.loads(body)
    except ValueError:
        raise _NoAnswer("Swiggy sent an unreadable answer.") from None
    if msg.get("error"):
        code = msg["error"].get("code")
        if code == -32001:
            raise LoginNeeded(LOGIN_HINT)
        if code == -32603:
            raise _NoAnswer("Swiggy had a problem.")
        raise FoodError(f"Swiggy refused: {msg['error'].get('message', 'unknown reason')}")
    result = msg.get("result") or {}
    out = result.get("structuredContent")
    if not out:
        text = next((c.get("text", "") for c in result.get("content") or [] if c.get("type") == "text"), "")
        try:
            out = json.loads(text)
        except ValueError:
            out = {"error": {"message": text}} if result.get("isError") else {}
    if result.get("isError") or out.get("success") is False:
        raise FoodError(f"Swiggy said: {(out.get('error') or {}).get('message') or 'it did not work'}")
    return out["data"] if "success" in out and isinstance(out.get("data"), dict) else out


def _with_choices(item: dict) -> str:
    """"Chicken Biryani (Full)": what is read out must say the size, too."""
    picked = [c["name"] for c in (item.get("variants") or []) + (item.get("addons") or []) if c.get("name")]
    return (item.get("name") or "") + (f" ({', '.join(picked)})" if picked else "")


def _options(raw) -> tuple[Option, ...]:
    return tuple(Option(str(v["id"]), v.get("name") or "", v.get("price"), bool(v.get("default")))
                 for v in raw or [] if v.get("id") is not None and v.get("inStock") != 0)


def _dish(i: dict) -> Dish | None:
    if not i.get("menu_item_id") or not i.get("restaurant_id") or i.get("inStock") == 0:
        return None
    groups, fmt = (), ""
    if i.get("variantsV2"):
        fmt = "variantsV2"
        groups = tuple(OptionGroup(str(g["groupId"]), g.get("name") or "", _options(g.get("variations")))
                       for g in i["variantsV2"])
    elif i.get("variations"):
        fmt = "variants"
        by_group: dict[str, list] = {}
        for v in i["variations"]:
            by_group.setdefault(str(v.get("groupId") or ""), []).append(v)
        groups = tuple(OptionGroup(g, "", _options(vs)) for g, vs in by_group.items())
    return Dish(str(i["menu_item_id"]), i.get("name") or "", str(i["restaurant_id"]),
                i.get("restaurant_name") or "", i.get("price"), i.get("isVeg"), str(i.get("rating") or ""),
                groups, bool(i.get("hasVariants") or groups),
                any((a.get("minAddons") or 0) > 0 for a in i.get("addons") or []),
                str(i.get("imageUrl") or ""), fmt)


def _cart_item(line: Line) -> dict:
    item = {"menu_item_id": line.dish.id, "quantity": line.quantity}
    if line.chosen:
        item[line.dish.option_format or "variants"] = [
            {"group_id": g, "variation_id": v} for g, v in line.chosen]
    return item
